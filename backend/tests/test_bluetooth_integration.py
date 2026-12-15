import asyncio
import json
from contextlib import suppress

import httpx2
import pytest
from starlette.requests import Request

import app.adapters
from app.adapters.bluetooth import BluetoothAdapter
from app.config import Settings
from app.errors import ActionError
from app.main import create_app
from app.models import DAC, DeviceAction, Health, PairingAction, Source, Volume

ORIGIN = "https://player.example.invalid"
IDENTITY = "operator@example.invalid"
HEADERS = {"Origin": ORIGIN, "X-HiFi-Action": "1", "Tailscale-User-Login": IDENTITY}


def agent_snapshot(revision=1, **overrides):
    return {
        "epoch": "epoch1",
        "revision": revision,
        "available": True,
        "writable": True,
        "controller": {"available": True, "powered": True, "discoverable": True, "pairable": True},
        "devices": [
            {"id": "test-phone", "name": "Teléfono", "connected": True},
            {"id": "test-pc", "name": "Portátil", "connected": True},
        ],
        "streams": [
            {"id": "pcm-phone", "device_id": "test-phone", "transport_active": True, "audio_flowing": None,
             "codec": "SBC", "sample_rate_hz": 48000, "channels": 2, "format": "S16_LE", "level": 52},
            {"id": "pcm-pc", "device_id": "test-pc", "transport_active": True, "audio_flowing": None,
             "codec": "AAC", "sample_rate_hz": 44100, "channels": 2, "format": "S16_LE", "level": 46},
        ],
        "services": [{"name": "bluetooth", "status": "active", "detail": "/private/host/path"}],
        "pairing_expires_at": "2027-01-01T10:01:00Z",
        "confirmation": {"id": "request1", "device_id": "guest1", "name": "Invitado", "passkey": 456789},
        **overrides,
    }


def success(snapshot):
    return json.dumps({"version": 1, "ok": True, "result": snapshot}).encode() + b"\n"


async def next_event(wake):
    async with asyncio.timeout(2):
        await wake.wait()
    wake.clear()


def test_single_watch_ignores_outdated_states_and_clears_on_disconnect(tmp_path):
    async def scenario():
        wake = asyncio.Event()
        frames = asyncio.Queue()
        connections = set()

        async def handler(reader, writer):
            connection = asyncio.current_task()
            connections.add(connection)
            try:
                assert json.loads(await reader.readline()) == {"version": 1, "op": "watch"}
                while (frame := await frames.get()) is not None:
                    writer.write(frame)
                    await writer.drain()
            finally:
                writer.close()
                await writer.wait_closed()
                connections.remove(connection)

        socket = tmp_path / "host.sock"
        async with await asyncio.start_unix_server(handler, socket):
            adapter = BluetoothAdapter(socket, .2)
            watcher = asyncio.create_task(adapter.watch(wake))
            try:
                await frames.put(success(agent_snapshot(1)))
                await next_event(wake)
                assert [item.sample_rate_hz for item in adapter.state.streams] == [48000, 44100]
                assert all(item.audio_flowing is None for item in adapter.state.streams)
                assert adapter.state.services[0].detail is None
                revised = agent_snapshot(3, pairing_expires_at=None, confirmation=None)
                await frames.put(success(agent_snapshot(2)))
                await frames.put(success(revised))
                await frames.put(success(agent_snapshot(1)))
                await next_event(wake)
                await asyncio.sleep(.01)
                assert adapter.state.confirmation is None
                await frames.put(None)
                await next_event(wake)
                assert adapter.state.stale and not adapter.state.available and not adapter.state.streams
                await frames.put(success(agent_snapshot(1, epoch="epoch2")))
                await next_event(wake)
                assert adapter.state.available and not adapter.state.stale
            finally:
                watcher.cancel()
                await asyncio.gather(watcher, return_exceptions=True)
                for connection in tuple(connections):
                    connection.cancel()
                await asyncio.gather(*connections, return_exceptions=True)

    asyncio.run(scenario())


@pytest.mark.parametrize("reply", [
    b"invalid json\n",
    b'{"version":2,"ok":true,"result":{}}\n',
    b"x" * (512 * 1024 + 8) + b"\n",
    None,  # Simulate a command whose outcome is unknown after a timeout.
])
def test_bad_unix_mutation_response_is_bounded_and_not_retried(tmp_path, reply):
    async def scenario():
        calls = []
        client_left = asyncio.Event()

        async def handler(reader, writer):
            try:
                calls.append(json.loads(await reader.readline()))
                if reply is not None:
                    writer.write(reply)
                    with suppress(ConnectionError):
                        await writer.drain()
                await reader.read()
            finally:
                writer.close()
                with suppress(ConnectionError):
                    await writer.wait_closed()
                client_left.set()

        socket = tmp_path / "host.sock"
        async with await asyncio.start_unix_server(handler, socket):
            adapter = BluetoothAdapter(socket, .05)
            with pytest.raises(ActionError, match="bluetooth_unavailable"):
                await adapter.device_action("test-phone", DeviceAction(action="volume", level=44))
            async with asyncio.timeout(2):
                await client_left.wait()
            assert calls == [{"version": 1, "op": "device_action", "device_id": "test-phone",
                              "action": "volume", "level": 44}]

    asyncio.run(scenario())


@pytest.fixture
def live_players(monkeypatch):
    async def read_spotify(_settings):
        return Source(id="spotify", status="playing", active=True)

    async def read_mpd(_settings):
        return Source(id="navidrome", status="idle")

    async def read_dac(_settings):
        return DAC(name="test sink", status="running")

    async def read_pipewire(_settings):
        return Volume(level=40, muted=False, controllable=True), False

    async def read_health(*_args):
        return Health()

    async def watch(*_args):
        pass

    for operation in (read_spotify, read_mpd, read_dac, read_pipewire, read_health):
        name = "read_soloist" if operation is read_spotify else operation.__name__
        monkeypatch.setattr(app.adapters, name, operation)
    monkeypatch.setattr(app.adapters, "watch_mpd", watch)
    monkeypatch.setattr(app.adapters, "watch_soloist", watch)


def settings_for(socket, **overrides):
    return Settings(**({
        "mode": "live", "live_controls": True, "allowed_origin": ORIGIN, "operators": (IDENTITY,),
        "bluetooth_socket": socket, "bluetooth_agent_timeout_seconds": .2,
    } | overrides))


def test_live_bluetooth_route_uses_operator_guard_and_private_confirmations(tmp_path, live_players):
    async def scenario():
        calls = []
        listening = asyncio.Event()
        watch_ended = asyncio.Event()

        async def handler(reader, writer):
            try:
                command = json.loads(await reader.readline())
                if command["op"] == "watch":
                    writer.write(success(agent_snapshot()))
                    await writer.drain()
                    listening.set()
                    await reader.read()
                    watch_ended.set()
                else:
                    calls.append(command)
                    writer.write(success(agent_snapshot(2, pairing_expires_at=None, confirmation=None)))
                    await writer.drain()
            finally:
                writer.close()
                await writer.wait_closed()

        socket = tmp_path / "host.sock"
        async with await asyncio.start_unix_server(handler, socket):
            app = create_app(settings_for(socket), serve_listener=True)
            async with app.router.lifespan_context(app):
                async with asyncio.timeout(2):
                    await listening.wait()
                    while not app.state.collector.state.bluetooth.available:
                        await asyncio.sleep(.01)
                transport = httpx2.ASGITransport(app=app, client=("127.0.0.1", 50000))
                async with httpx2.AsyncClient(transport=transport, base_url="http://testserver") as client:
                    assert (await client.get("/api/v1/state")).json()["bluetooth"]["confirmation"] is None
                    operator_state = (await client.get("/api/v1/state", headers=HEADERS)).json()
                    assert operator_state["bluetooth"]["confirmation"]["passkey"] == 456789
                    assert operator_state["sources"][2]["status"] == "idle"
                    assert len(operator_state["bluetooth"]["streams"]) == 2

                    endpoint = next(route.endpoint for route in app.routes if getattr(route, "path", "") == "/api/v1/events")
                    for headers, expected in (({}, None), (HEADERS, 456789)):
                        request = Request({
                            "type": "http", "app": app, "client": ("127.0.0.1", 50000),
                            "headers": [(key.lower().encode(), value.encode()) for key, value in headers.items()],
                        })
                        stream = (await endpoint(request)).body_iterator
                        frame = json.loads((await anext(stream)).removeprefix("data: "))
                        await stream.aclose()
                        pending = frame["bluetooth"]["confirmation"]
                        assert (pending["passkey"] if pending else None) == expected

                    route = "/api/v1/bluetooth/pairing"
                    invalids = (
                        {"Origin": ORIGIN, "X-HiFi-Action": "1"},
                        {"Origin": ORIGIN, "Tailscale-User-Login": IDENTITY},
                        HEADERS | {"Origin": "https://cross-origin.example.invalid"},
                        HEADERS | {"Tailscale-User-Login": "guest@example.invalid"},
                    )
                    for invalid in invalids:
                        result = await client.post(route, json={"action": "start"}, headers=invalid)
                        assert result.status_code == 403
                    assert not calls
                    for invalid in ({"action": "confirm", "accept": True},
                                    {"action": "confirm", "confirmation_id": "request1", "accept": 1}):
                        assert (await client.post(route, json=invalid, headers=HEADERS)).status_code == 422
                    assert (await client.post(route, json={"action": "simulate"}, headers=HEADERS)).status_code == 409
                    result = await client.post(
                        route, json={"action": "confirm", "confirmation_id": "request1", "accept": True},
                        headers=HEADERS,
                    )
                    assert result.status_code == 200 and result.json()["bluetooth"]["confirmation"] is None
                    assert calls == [{"version": 1, "op": "pair_confirm", "confirmation_id": "request1", "accept": True}]
                    assert (await client.post(
                        "/api/v1/bluetooth/devices/test-phone", headers=HEADERS,
                        json={"action": "volume", "level": 101},
                    )).status_code == 422
                    assert (await client.post(
                        "/api/v1/playback/policy", headers={"Origin": ORIGIN}, json={"policy": "mix_all"},
                    )).status_code == 403
            async with asyncio.timeout(2):
                await watch_ended.wait()

    asyncio.run(scenario())


def test_missing_host_keeps_spotify_and_other_controls_available(tmp_path, live_players, monkeypatch):
    calls = []

    async def control_spotify(_settings, request):
        calls.append(request.action)

    monkeypatch.setattr(app.adapters, "control_soloist", control_spotify)

    async def scenario():
        app = create_app(settings_for(tmp_path / "missing.sock"), serve_listener=True)
        async with app.router.lifespan_context(app):
            transport = httpx2.ASGITransport(app=app, client=("127.0.0.1", 50000))
            async with httpx2.AsyncClient(transport=transport, base_url="http://testserver") as client:
                state = (await client.get("/api/v1/state", headers=HEADERS)).json()
                assert state["active_source"] == "spotify"
                assert not state["bluetooth"]["available"]
                assert not state["bluetooth"]["devices"]
                agent = await client.post("/api/v1/bluetooth/pairing", headers=HEADERS, json={"action": "start"})
                assert agent.status_code == 503
                player = await client.post("/api/v1/player/spotify/action", headers=HEADERS, json={"action": "pause"})
                assert player.status_code == 200 and calls == ["pause"]

    asyncio.run(scenario())
