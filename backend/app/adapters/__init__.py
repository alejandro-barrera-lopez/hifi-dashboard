import asyncio

from app.config import Settings
from app.errors import ActionError
from app.models import AudioFormat, Bluetooth, DeviceAction, Observation, PairingAction, PlayerAction, Source, SourceId, VolumeAction

from .audio import control_pipewire, read_dac, read_pipewire
from .bluetooth import BluetoothAdapter
from .health import ResourceSampler, read_health
from .mpd import control_mpd, read_mpd, watch_mpd
from .soloist import control_soloist, read_soloist, watch_soloist


class RealAdapters:
    def __init__(self, settings: Settings):
        self.settings = settings
        self.resources = ResourceSampler()
        self.bluetooth = BluetoothAdapter(
            settings.bluetooth_socket, settings.bluetooth_agent_timeout_seconds,
        ) if settings.bluetooth_socket else None

    async def read(self) -> Observation:
        spotify, navidrome, dac, pipewire, health = await asyncio.gather(
            read_soloist(self.settings),
            read_mpd(self.settings),
            read_dac(self.settings),
            read_pipewire(self.settings),
            read_health(self.settings, self.resources),
        )
        volume, mixing = pipewire
        bluetooth = self.bluetooth.state if self.bluetooth else Bluetooth()
        if bluetooth.writable and not self.settings.live_controls:
            bluetooth = bluetooth.model_copy(update={"writable": False})
        flowing = [
            stream for stream in bluetooth.streams
            if stream.transport_active and stream.audio_flowing is True and not stream.suppressed
        ]
        bluetooth_source = Source(
            id="bluetooth",
            active=bool(flowing),
            status="playing" if flowing else "idle" if bluetooth.available else "unavailable",
        )
        if len(flowing) == 1:
            stream = flowing[0]
            bluetooth_source.audio = AudioFormat(
                codec=stream.codec, sample_rate_hz=stream.sample_rate_hz, channels=stream.channels,
            )
        return Observation(
            sources=[spotify, navidrome, bluetooth_source, Source(id="youtube")],
            dac=dac,
            master_volume=volume,
            health=health,
            mixing=mixing,
            bluetooth=bluetooth,
        )

    async def watch(self, wake: asyncio.Event) -> None:
        async with asyncio.TaskGroup() as tasks:
            tasks.create_task(watch_soloist(self.settings, wake))
            tasks.create_task(watch_mpd(self.settings, wake))
            if self.bluetooth is not None:
                tasks.create_task(self.bluetooth.watch(wake))

    def _bluetooth_controls(self) -> BluetoothAdapter:
        if not self.settings.live_controls or self.bluetooth is None:
            raise ActionError("bluetooth_read_only", 403)
        return self.bluetooth

    async def pairing_action(self, request: PairingAction) -> None:
        await self._bluetooth_controls().pairing_action(request)

    async def device_action(self, device_id: str, request: DeviceAction) -> None:
        await self._bluetooth_controls().device_action(device_id, request)

    async def pause_source(self, source: SourceId) -> None:
        await self.player_action(source, PlayerAction(action="pause"))

    async def pause_bluetooth(self, device_id: str) -> None:
        await self.device_action(device_id, DeviceAction(action="pause"))

    async def suppress_bluetooth(self, _stream_id: str, _suppressed: bool) -> None:
        raise ActionError("bluetooth_suppression_unverified")

    async def player_action(self, source: SourceId, action: PlayerAction) -> None:
        if not self.settings.live_controls:
            raise ActionError("live_read_only", 403)
        if source == "spotify":
            await control_soloist(self.settings, action)
        elif source == "navidrome":
            await control_mpd(self.settings, action)
        else:
            raise ActionError("source_action_unavailable")

    async def volume_action(self, action: VolumeAction) -> None:
        if not self.settings.live_controls:
            raise ActionError("live_read_only", 403)
        await control_pipewire(self.settings, action)
