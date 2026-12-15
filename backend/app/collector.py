import asyncio
from collections.abc import Awaitable, Callable
from datetime import datetime, timezone
import logging
from typing import Protocol

from .config import VERSION, Settings
from .arbitration import Arbitration
from .models import DAC, Observation, SOURCE_ORDER, Source, SourceId, State

logger = logging.getLogger(__name__)


class Reader(Protocol):
    async def read(self) -> Observation: ...
    async def pause_source(self, source: SourceId) -> None: ...
    async def pause_bluetooth(self, device_id: str) -> None: ...
    async def suppress_bluetooth(self, stream_id: str, suppressed: bool) -> None: ...


class ActiveSources:
    """Remember observed start order without controlling any source."""

    def __init__(self) -> None:
        self._priority: list[SourceId] = []

    def update(self, sources: list[Source]) -> tuple[SourceId | None, list[SourceId]]:
        playing = {source.id for source in sources if source.active and source.status == "playing"}
        known = [source for source in self._priority if source in playing]
        # Observations taken at startup or in the same interval cannot establish start order.
        new = [source for source in SOURCE_ORDER if source in playing and source not in known]
        self._priority = new + known
        primary = self._priority[0] if self._priority else None
        overlapping = self._priority.copy() if len(self._priority) > 1 else []
        return primary, overlapping


class StateCollector:
    def __init__(
        self,
        settings: Settings,
        reader: Reader,
        selected_source: Callable[[], SourceId] | None = None,
        *,
        serve_listener: bool = False,
    ) -> None:
        self.settings = settings
        self.build_commit = settings.resolved_commit()
        self.reader = reader
        self.selected_source = selected_source
        self.sources = ActiveSources()
        self.arbitration = Arbitration(
            mode=settings.mode,
            enabled=settings.arbitration_enabled and settings.live_controls and serve_listener,
            policy_file=settings.arbitration_policy_file,
        )
        self.wake = asyncio.Event()
        self._interval = 1 if settings.mode == "demo" else 5
        self._lock = asyncio.Lock()
        self._updated = asyncio.Condition()
        self.sequence = 0
        self.state = self._to_state(self._unavailable())

    def _unavailable(self) -> Observation:
        return Observation(dac=DAC(name=self.settings.dac_name, physical_bits=self.settings.dac_physical_bits))

    def _to_state(self, observation: Observation) -> State:
        by_id = {source.id: source for source in observation.sources}
        sources = [by_id.get(source, Source(id=source)) for source in SOURCE_ORDER]
        active, overlaps = self.sources.update(sources)
        if self.selected_source:
            selected = self.selected_source()
        else:
            selected = active or next((source.id for source in sources if source.track is not None), None)
        return State(
            **observation.model_dump(exclude={"sources"}),
            sources=sources,
            mode=self.settings.mode,
            device_id=self.settings.device_id,
            device_name=self.settings.device_name,
            version=VERSION,
            build_commit=self.build_commit,
            observed_at=datetime.now(timezone.utc),
            active_source=active,
            selected_source=selected,
            overlapping_sources=overlaps,
            arbitration=self.arbitration.status(),
        )

    async def _read_and_reconcile(self) -> Observation:
        observation = await self.reader.read()
        if self.arbitration.enabled:
            legacy_inactive = any(
                service.name == "hifi-arbiter" and service.status == "inactive"
                and service.detail in ("inactive", "failed")
                for service in observation.health.services
            )
            _, changed = await self.arbitration.reconcile(
                observation, sequence=self.sequence + 1,
                pause_source=self.reader.pause_source,
                pause_bluetooth=self.reader.pause_bluetooth,
                suppress_bluetooth=self.reader.suppress_bluetooth,
                legacy_inactive=legacy_inactive,
            )
            if changed:
                observation = await self.reader.read()
        return observation

    async def refresh(self, mutation: Callable[[], Awaitable[None] | None] | None = None) -> State:
        async with self._lock:
            if mutation is not None:
                pending = mutation()
                if pending is not None:
                    await pending
            try:
                observation = await self._read_and_reconcile()
            except Exception:
                # Adapter exceptions may carry private protocol data. Keep it out of logs and responses.
                logger.warning("State collection failed")
                self.arbitration.legacy_inactive = False
                observation = self._unavailable()
            async with self._updated:
                self.state = self._to_state(observation)
                self.sequence += 1
                self._updated.notify_all()
            return self.state

    async def run(self) -> None:
        while True:
            try:
                await asyncio.wait_for(self.wake.wait(), timeout=self._interval)
            except TimeoutError:
                pass
            self.wake.clear()
            await self.refresh()
            if self.settings.mode == "live":
                await asyncio.sleep(0.25)

    async def next_snapshot(self, previous: int) -> tuple[int, State] | None:
        async with self._updated:
            try:
                await asyncio.wait_for(self._updated.wait_for(lambda: self.sequence != previous), timeout=15)
            except TimeoutError:
                return None
            return self.sequence, self.state
