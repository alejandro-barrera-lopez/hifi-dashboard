from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from time import monotonic

from .config import Settings
from .errors import ActionError
from .models import (
    AudioFormat,
    Bluetooth,
    BluetoothConfirmation,
    BluetoothController,
    BluetoothDevice,
    BluetoothStream,
    DAC,
    DeviceAction,
    Health,
    Observation,
    PairingAction,
    PlayerAction,
    PlayerActionName,
    RepeatMode,
    Resources,
    ServiceHealth,
    Source,
    SourceId,
    Track,
    Volume,
    VolumeAction,
)

GUEST_WINDOW_SECONDS = 120


@dataclass(frozen=True)
class Recording:
    track: Track
    audio: AudioFormat


def recording(
    title: str,
    artist: str,
    album: str,
    image: str,
    duration: int,
    audio: AudioFormat,
) -> Recording:
    return Recording(
        Track(
            title=title,
            artists=[artist],
            album=album,
            artwork=f"/artwork/{image}.webp",
            duration_ms=duration * 1000,
        ),
        audio,
    )


FLAC_44 = AudioFormat(codec="FLAC", sample_rate_hz=44100, bit_depth=16, channels=2, bitrate_kbps=940)
FLAC_48 = AudioFormat(codec="FLAC", sample_rate_hz=48000, bit_depth=24, channels=2, bitrate_kbps=1869)
AAC_48 = AudioFormat(codec="AAC", sample_rate_hz=48000, bit_depth=24, channels=2, bitrate_kbps=256)
SBC_48 = AudioFormat(codec="SBC", sample_rate_hz=48000, channels=2)

RECORDINGS = {
    "spotify": (
        recording("Nightfall", "The Quiet Hours", "After the Light", "nightfall", 276, FLAC_44),
        recording("Blue Hour", "The Quiet Hours", "After the Light", "blue-hour", 248, FLAC_44),
        recording("Low Tide", "Soft Current", "Soundings", "low-tide", 224, FLAC_44),
    ),
    "navidrome": (
        recording("Low Tide", "Soft Current", "Soundings", "low-tide", 224, FLAC_48),
        recording("Blue Hour", "The Quiet Hours", "After the Light", "blue-hour", 248, AAC_48),
    ),
    "bluetooth": (
        recording("Blue Hour", "The Quiet Hours", "After the Light", "blue-hour", 248, SBC_48),
        recording("Low Tide", "Soft Current", "Soundings", "low-tide", 224, SBC_48),
    ),
}
DEMO_HEALTH = Health(
    services=[
        ServiceHealth(name=name, status="active")
        for name in ("pipewire", "pipewire-pulse", "wireplumber", "soloist", "mpd", "hifi-arbiter", "upmpdcli")
    ] + [ServiceHealth(name="mpd-youtube", status="inactive")],
    resources=Resources(scope="simulated", cpu_percent=12, memory_percent=38, disk_percent=24),
)


@dataclass
class Deck:
    index: int = 0
    offset_ms: int = 0
    started_at: float | None = None
    volume: int = 75
    shuffle: bool = False
    repeat: RepeatMode = "off"
    muted: bool = False

    def position(self, now: float) -> int:
        return self.offset_ms + (
            round((now - self.started_at) * 1000) if self.started_at is not None else 0
        )

    def pause(self, now: float) -> None:
        self.offset_ms = self.position(now)
        self.started_at = None

    def change_track(self, increment: int, track_count: int, now: float) -> None:
        direction = -increment if self.shuffle else increment
        self.index = (self.index + direction) % track_count
        self.seek(0, now)

    def seek(self, position: int, now: float) -> None:
        self.offset_ms = position
        if self.started_at is not None:
            self.started_at = now


class DemoAdapter:
    def __init__(self, settings: Settings):
        self.settings = settings
        self.selected_source: SourceId = "spotify"
        self._decks = {
            "spotify": Deck(offset_ms=84000, started_at=monotonic()),
            "navidrome": Deck(),
            "bluetooth": Deck(),
        }
        self._volume = Volume(level=42, muted=False, controllable=True)
        self._devices = {
            "demo-phone": BluetoothDevice(
                id="demo-phone", name="Nothing Phone (2a) Plus", connected=True, trusted=True, can_pause=True,
            ),
            "demo-laptop": BluetoothDevice(id="demo-laptop", name="Portátil de casa", trusted=True),
        }
        self._streams: dict[str, BluetoothStream] = {"demo-phone": self._make_stream("demo-phone")}
        self._preferred_device = "demo-phone"
        self._pairing_deadline: float | None = None
        self._pairing_expires_at: datetime | None = None
        self._confirmation: BluetoothConfirmation | None = None
        self._guest_sequence = 0

    @staticmethod
    def _make_stream(device_id: str) -> BluetoothStream:
        laptop = device_id == "demo-laptop"
        return BluetoothStream(
            id=f"pcm-{device_id}", device_id=device_id, audio_flowing=False,
            codec="AAC" if laptop else "SBC", sample_rate_hz=44100 if laptop else 48000,
            channels=2, format="S16_LE", level=54 if laptop else 68, muted=False,
            volume_controllable=True, mute_controllable=True,
        )

    def _pairing_remaining(self, now: float) -> float:
        return max(0, self._pairing_deadline - now) if self._pairing_deadline is not None else 0

    def _source(self, source: SourceId, now: float) -> Source:
        if source == "youtube":
            return Source(id=source)
        target = self._bluetooth_target() if source == "bluetooth" else None
        if source == "bluetooth" and target is None:
            return Source(id=source, status="idle", capabilities=["select"])
        deck = self._decks[source]
        recordings = RECORDINGS[source]
        current = recordings[deck.index]
        duration = current.track.duration_ms or 0
        position = deck.position(now)
        playing = deck.started_at is not None
        last_index = 1 % len(recordings) if deck.shuffle else len(recordings) - 1
        if playing and position >= duration:
            if deck.repeat == "track":
                deck.seek(0, now)
                position = 0
            elif source == "spotify" and deck.repeat == "off" and deck.index == last_index:
                deck.pause(now)
                deck.seek(duration, now)
                position, playing = duration, False
            else:
                deck.change_track(1, len(recordings), now)
                current = recordings[deck.index]
                position = 0
        capabilities: list[PlayerActionName] = ["select", "previous", "next", "seek", "volume"]
        capabilities.append("pause" if playing else "play")
        if source != "bluetooth":
            capabilities.append("mute")
        if source == "spotify":
            capabilities.extend(("shuffle", "repeat"))
        return Source(
            id=source,
            status="playing" if playing else "paused" if position else "idle",
            active=playing,
            track=current.track,
            position_ms=position,
            volume=self._streams[target].level if target else deck.volume,
            muted=deck.muted if source != "bluetooth" else None,
            capabilities=capabilities,
            shuffle=deck.shuffle if source == "spotify" else None,
            repeat=deck.repeat if source == "spotify" else None,
            audio=current.audio,
        )

    async def read(self) -> Observation:
        now = monotonic()
        sources = [self._source(source, now) for source in ("spotify", "navidrome", "bluetooth", "youtube")]
        current = next((source for source in sources if source.active), None)
        remaining = self._pairing_remaining(now)
        dac = DAC(name=self.settings.dac_name, status="idle", physical_bits=self.settings.dac_physical_bits)
        if current:
            dac = dac.model_copy(update={
                "status": "running",
                "format": "S32_LE",
                "sample_rate_hz": current.audio.sample_rate_hz,
                "channels": 2,
                "transport_bits": 32,
            })
        return Observation(
            sources=sources,
            dac=dac,
            master_volume=self._volume,
            health=DEMO_HEALTH.model_copy(update={
                "services": [*DEMO_HEALTH.services, ServiceHealth(
                    name=self.settings.dashboard_service.removesuffix(".service"), status="active"
                )],
            }),
            mixing=(
                sum(source.active and not source.muted for source in sources if source.id != "bluetooth")
                + sum(stream.transport_active and not stream.muted and not stream.suppressed
                      for stream in self._streams.values())
            ) > 1,
            bluetooth=Bluetooth(
                available=True,
                writable=True,
                controller=BluetoothController(
                    available=True, powered=True, discoverable=bool(remaining),
                    pairable=bool(remaining), alias=self.settings.device_name,
                ),
                devices=list(self._devices.values()),
                streams=[stream for key, stream in self._streams.items() if self._devices[key].connected],
                services=[ServiceHealth(name=name, status="active") for name in (
                    "hifi-bluetooth-agent", "bluetooth", "bluealsa", "hifi-bluetooth",
                )],
                pairing_expires_at=self._pairing_expires_at if remaining else None,
                confirmation=self._confirmation if remaining else None,
            ),
        )

    def player_action(self, source: SourceId, request: PlayerAction) -> None:
        now = monotonic()
        current = self._source(source, now)
        if request.action not in current.capabilities:
            raise ActionError("source_action_unavailable")
        if request.action == "seek" and type(request.value) is int:
            if current.track is None or request.value > (current.track.duration_ms or 0):
                raise ActionError("seek_out_of_range", 422)
        self.selected_source = source
        if request.action == "select":
            return
        deck = self._decks[source]
        if request.action == "play":
            if current.track and deck.offset_ms >= (current.track.duration_ms or 0):
                deck.seek(0, now)
            if source == "bluetooth":
                target = self._bluetooth_target()
                if target is not None:
                    self._set_stream_state(target, True)
            else:
                deck.started_at = now
        elif request.action == "pause":
            if source == "bluetooth":
                for device_id in self._streams:
                    self._set_stream_state(device_id, False)
            else:
                deck.pause(now)
        elif request.action in {"previous", "next"}:
            offset = 1 if request.action == "next" else -1
            deck.change_track(offset, len(RECORDINGS[source]), now)
        elif request.action == "seek" and type(request.value) is int:
            deck.seek(request.value, now)
        elif request.action == "volume" and type(request.value) is int:
            if source == "bluetooth" and (target := self._bluetooth_target()) is not None:
                self._streams[target] = self._streams[target].model_copy(update={"level": request.value})
            else:
                deck.volume = request.value
        elif request.action == "mute" and type(request.value) is bool:
            deck.muted = request.value
        elif request.action == "shuffle" and type(request.value) is bool:
            deck.shuffle = request.value
        elif request.action == "repeat" and request.value in ("off", "context", "track"):
            deck.repeat = request.value

    def volume_action(self, request: VolumeAction) -> None:
        self._volume = self._volume.model_copy(update=request.model_dump(exclude_none=True))

    def pairing_action(self, request: PairingAction) -> None:
        now = monotonic()
        if request.action == "cancel":
            self._close_pairing()
        elif request.action == "start":
            if not self._pairing_remaining(now):
                self._confirmation = None
                self._pairing_deadline = now + GUEST_WINDOW_SECONDS
                self._pairing_expires_at = datetime.now(timezone.utc) + timedelta(seconds=GUEST_WINDOW_SECONDS)
        else:
            if not self._pairing_remaining(now):
                raise ActionError("pairing_closed")
            if request.action == "confirm":
                pending = self._confirmation
                if pending is None or request.confirmation_id != pending.id:
                    raise ActionError("confirmation_not_found")
                if request.accept:
                    self._enroll_guest(pending.device_id, pending.name)
                self._close_pairing()
            else:
                if self._confirmation is not None:
                    raise ActionError("confirmation_pending")
                self._guest_sequence += 1
                guest_id = f"demo-guest-{self._guest_sequence}"
                guest_name = f"Invitado {self._guest_sequence}"
                if request.action == "simulate_request":
                    self._confirmation = BluetoothConfirmation(
                        id=f"pairing-{self._guest_sequence}", device_id=guest_id,
                        name=guest_name, passkey=548298,
                    )
                else:
                    self._enroll_guest(guest_id, guest_name)
                    self._close_pairing()

    def _close_pairing(self) -> None:
        self._pairing_deadline = None
        self._pairing_expires_at = None
        self._confirmation = None

    def _enroll_guest(self, device_id: str, name: str) -> None:
        self._devices[device_id] = BluetoothDevice(id=device_id, name=name, can_pause=True)
        self._connect(device_id)

    def _connect(self, device_id: str) -> None:
        device = self._devices[device_id]
        self._devices[device_id] = device.model_copy(update={"connected": True})
        if device_id not in self._streams:
            self._streams[device_id] = self._make_stream(device_id)
        self._preferred_device = device_id

    def _bluetooth_target(self) -> str | None:
        connected = [item.id for item in self._devices.values() if item.connected]
        if self._preferred_device in connected:
            return self._preferred_device
        return next(iter(connected), None)

    def _set_stream_state(self, device_id: str, playing: bool) -> None:
        stream = self._streams.get(device_id)
        if stream is None:
            return
        self._streams[device_id] = stream.model_copy(update={
            "transport_active": playing, "audio_flowing": playing,
            # A redundant start cannot release an arbitration hold.
            "suppressed": stream.suppressed,
        })
        self._sync_bluetooth_deck()

    def _sync_bluetooth_deck(self) -> None:
        deck = self._decks["bluetooth"]
        if any(stream.transport_active and not stream.suppressed for stream in self._streams.values()):
            if deck.started_at is None:
                deck.started_at = monotonic()
        else:
            deck.pause(monotonic())

    async def pause_source(self, source: SourceId) -> None:
        self._decks[source].pause(monotonic())

    async def pause_bluetooth(self, device_id: str) -> None:
        device = self._devices.get(device_id)
        if device is None or not device.can_pause:
            raise ActionError("bluetooth_action_unavailable")
        self._set_stream_state(device_id, False)

    async def suppress_bluetooth(self, stream_id: str, suppressed: bool) -> None:
        stream = next((item for item in self._streams.values() if item.id == stream_id), None)
        if stream is None:
            raise ActionError("stream_not_found", 404)
        self._streams[stream.device_id] = stream.model_copy(update={"suppressed": suppressed})
        self._sync_bluetooth_deck()

    def device_action(self, device_id: str, request: DeviceAction) -> None:
        device = self._devices.get(device_id)
        if device is None:
            raise ActionError("device_not_found", 404)
        if request.action == "connect":
            self._connect(device_id)
        elif request.action == "disconnect":
            self._devices[device_id] = device.model_copy(update={"connected": False})
            self._set_stream_state(device_id, False)
        elif request.action == "forget":
            del self._devices[device_id]
            self._streams.pop(device_id, None)
            self._sync_bluetooth_deck()
        elif request.action in ("trust", "untrust"):
            self._devices[device_id] = device.model_copy(update={"trusted": request.action == "trust"})
        elif not device.connected:
            raise ActionError("bluetooth_device_disconnected")
        elif request.action == "volume":
            self._streams[device_id] = self._streams[device_id].model_copy(update={"level": request.level})
        elif request.action == "mute":
            self._streams[device_id] = self._streams[device_id].model_copy(update={"muted": request.muted})
        elif request.action == "pause" and not device.can_pause:
            raise ActionError("bluetooth_action_unavailable")
        else:
            self._preferred_device = device_id
            self._set_stream_state(device_id, request.action == "simulate_play")
