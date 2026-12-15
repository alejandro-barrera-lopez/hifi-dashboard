import asyncio
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from functools import partial

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles

from .collector import StateCollector
from .config import VERSION, Settings
from .demo import DemoAdapter
from .errors import ActionError
from .models import DeviceAction, Health, OpaqueId, PairingAction, PlayerAction, PolicyAction, SourceId, State, VolumeAction


def create_app(settings: Settings | None = None, *, serve_listener: bool = False) -> FastAPI:
    settings = settings or Settings.from_env()

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        watcher = None
        if settings.mode == "demo":
            demo = DemoAdapter(settings)
            collector = StateCollector(settings, demo, lambda: demo.selected_source)
            app.state.demo = demo
        else:
            from .adapters import RealAdapters

            live = RealAdapters(settings)
            app.state.live = live
            collector = StateCollector(settings, live, serve_listener=serve_listener)
            watcher = asyncio.create_task(live.watch(collector.wake))
        app.state.collector = collector
        tasks = [watcher] if watcher is not None else []
        try:
            await collector.refresh()
            tasks.append(asyncio.create_task(collector.run()))
            yield
        finally:
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)

    app = FastAPI(title="HiFi Streamer", version=VERSION, lifespan=lifespan)

    @app.exception_handler(RequestValidationError)
    async def validation_error(_request: Request, _error: RequestValidationError) -> JSONResponse:
        return JSONResponse({"detail": "invalid_request"}, 422)

    @app.exception_handler(ActionError)
    async def action_error(_request: Request, error: ActionError) -> JSONResponse:
        return JSONResponse({"detail": str(error)}, error.status)

    @app.middleware("http")
    async def prevent_state_cache(request: Request, call_next):
        if settings.mode == "live" and "tailscale-funnel-request" in request.headers:
            return JSONResponse({"detail": "private_serve_required"}, 403, headers={"Cache-Control": "no-store"})
        response = await call_next(request)
        if request.url.path.startswith("/api/"):
            response.headers["Cache-Control"] = "no-store"
            response.headers["X-Content-Type-Options"] = "nosniff"
        return response

    def check_origin(request: Request) -> None:
        allowed = settings.allowed_origin or f"{request.url.scheme}://{request.url.netloc}"
        if request.headers.getlist("origin") != [allowed] or request.headers.get("sec-fetch-site") == "cross-site":
            raise HTTPException(403, "invalid_origin")

    def is_operator(request: Request) -> bool:
        if not (settings.live_controls and serve_listener and request.client and request.client.host == "127.0.0.1"):
            return False
        identities = request.headers.getlist("tailscale-user-login")
        return (
            len(identities) == 1
            and identities[0] in settings.operators
            and "tailscale-funnel-request" not in request.headers
        )

    def require_controls(request: Request) -> None:
        if settings.mode == "live":
            if not (settings.live_controls and serve_listener):
                raise HTTPException(403, "live_read_only")
            if not is_operator(request):
                raise HTTPException(403, "operator_required")
        check_origin(request)
        if settings.mode == "live" and request.headers.getlist("x-hifi-action") != ["1"]:
            raise HTTPException(403, "csrf_required")

    async def mutate(request: Request, action: Callable[[], Awaitable[None] | None]) -> State:
        collector = request.app.state.collector
        try:
            return await collector.refresh(action)
        except ActionError:
            collector.wake.set()
            raise

    def public_state(request: Request, state: State) -> State:
        if settings.mode == "demo" or state.bluetooth.confirmation is None or is_operator(request):
            return state
        bluetooth = state.bluetooth.model_copy(update={"confirmation": None})
        return state.model_copy(update={"bluetooth": bluetooth})

    def bluetooth_adapter(request: Request):
        if settings.mode == "demo":
            return request.app.state.demo
        if settings.bluetooth_socket is None:
            raise HTTPException(403, "bluetooth_read_only")
        return request.app.state.live

    async def mutate_bluetooth(request: Request, action: Callable[[], Awaitable[None] | None]) -> State:
        if settings.mode == "demo":
            return await mutate(request, action)
        # The host serializes device writes. Do not hold the collector lock
        # while waiting on BlueZ, which may take seconds to answer.
        collector = request.app.state.collector
        try:
            pending = action()
            if pending is not None:
                await pending
        except ActionError:
            collector.wake.set()
            raise
        return await collector.refresh()

    @app.get("/api/v1/session")
    async def get_session(request: Request) -> dict[str, bool]:
        return {"can_control": settings.mode == "demo" or is_operator(request)}

    @app.get("/api/v1/state", response_model=State)
    async def get_state(request: Request) -> State:
        return public_state(request, request.app.state.collector.state)

    @app.get("/api/v1/health", response_model=Health)
    async def get_health(request: Request) -> Health:
        return request.app.state.collector.state.health

    @app.get("/api/v1/events")
    async def events(request: Request) -> StreamingResponse:
        collector: StateCollector = request.app.state.collector

        async def stream() -> AsyncIterator[str]:
            sequence = -1
            while True:
                snapshot = await collector.next_snapshot(sequence)
                if snapshot is None:
                    yield ": keep-alive\n\n"
                    continue
                sequence, state = snapshot
                yield f"data: {public_state(request, state).model_dump_json()}\n\n"

        return StreamingResponse(stream(), media_type="text/event-stream", headers={"X-Accel-Buffering": "no"})

    @app.post("/api/v1/player/{source}/action", response_model=State, dependencies=[Depends(require_controls)])
    async def player_action(
        request: Request, source: SourceId, action: PlayerAction,
    ) -> State:
        adapter = request.app.state.demo if settings.mode == "demo" else request.app.state.live
        return await mutate(request, partial(adapter.player_action, source, action))

    @app.post("/api/v1/audio/volume", response_model=State, dependencies=[Depends(require_controls)])
    async def volume_action(
        request: Request, action: VolumeAction,
    ) -> State:
        adapter = request.app.state.demo if settings.mode == "demo" else request.app.state.live
        return await mutate(request, partial(adapter.volume_action, action))

    @app.post("/api/v1/bluetooth/pairing", response_model=State, dependencies=[Depends(require_controls)])
    async def pairing_action(request: Request, action: PairingAction) -> State:
        return await mutate_bluetooth(request, partial(bluetooth_adapter(request).pairing_action, action))

    @app.post("/api/v1/bluetooth/devices/{device_id}", response_model=State, dependencies=[Depends(require_controls)])
    async def device_action(request: Request, device_id: OpaqueId, action: DeviceAction) -> State:
        return await mutate_bluetooth(request, partial(bluetooth_adapter(request).device_action, device_id, action))

    @app.post("/api/v1/playback/policy", response_model=State, dependencies=[Depends(require_controls)])
    async def policy_action(request: Request, action: PolicyAction) -> State:
        arbitration = request.app.state.collector.arbitration
        return await mutate(request, partial(arbitration.set_policy, action.policy))

    if (settings.frontend_dist / "index.html").is_file():
        app.mount("/", StaticFiles(directory=settings.frontend_dist, html=True), name="frontend")

    return app


app = create_app()
