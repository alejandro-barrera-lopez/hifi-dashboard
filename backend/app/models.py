from datetime import datetime
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

SourceId = Literal["spotify", "navidrome", "bluetooth", "youtube"]
SourceStatus = Literal["unavailable", "idle", "playing", "paused"]
PlayerActionName = Literal["play", "pause", "previous", "next", "seek", "volume", "mute", "select", "shuffle", "repeat"]
RepeatMode = Literal["off", "context", "track"]
PlaybackPolicy = Literal["exclusive", "bluetooth_mix", "mix_all"]
Percent = Annotated[int, Field(ge=0, le=100)]
OpaqueId = Annotated[str, Field(pattern=r"^[a-z0-9][a-z0-9_-]{0,95}$")]
SOURCE_ORDER: tuple[SourceId, ...] = ("spotify", "navidrome", "bluetooth", "youtube")


class Track(BaseModel):
    title: str
    artists: list[str] = Field(default_factory=list)
    album: str | None = None
    artwork: str | None = None
    duration_ms: int | None = None


class AudioFormat(BaseModel):
    codec: str | None = None
    sample_rate_hz: int | None = None
    bit_depth: int | None = None
    channels: int | None = None
    bitrate_kbps: int | None = None


class Source(BaseModel):
    id: SourceId
    status: SourceStatus = "unavailable"
    active: bool = False
    track: Track | None = None
    position_ms: int | None = None
    volume: Percent | None = None
    muted: bool | None = None
    capabilities: list[PlayerActionName] = Field(default_factory=list)
    shuffle: bool | None = None
    repeat: RepeatMode | None = None
    audio: AudioFormat = Field(default_factory=AudioFormat)


class DAC(BaseModel):
    name: str = "Behringer UMC202HD"
    status: Literal["running", "idle", "unavailable"] = "unavailable"
    format: str | None = None
    sample_rate_hz: int | None = None
    channels: int | None = None
    transport_bits: int | None = None
    physical_bits: int | None = None


class Volume(BaseModel):
    level: Percent | None = None
    muted: bool | None = None
    controllable: bool = False


class ServiceHealth(BaseModel):
    name: str
    status: Literal["active", "inactive", "unavailable"]
    detail: str | None = None


class Resources(BaseModel):
    scope: Literal["container", "filesystem", "unavailable", "simulated"] = "container"
    cpu_percent: float | None = None
    memory_percent: float | None = None
    disk_percent: float | None = None


class Health(BaseModel):
    services: list[ServiceHealth] = Field(default_factory=list)
    resources: Resources = Field(default_factory=lambda: Resources(scope="unavailable"))


class BluetoothDevice(BaseModel):
    id: OpaqueId
    name: str = Field(max_length=128)
    connected: bool = False
    trusted: bool = False
    paired: bool = True
    can_pause: bool = False


class BluetoothController(BaseModel):
    available: bool
    powered: bool | None = None
    discoverable: bool | None = None
    pairable: bool | None = None
    alias: str | None = Field(default=None, max_length=128)


class BluetoothStream(BaseModel):
    id: OpaqueId
    device_id: OpaqueId
    transport_active: bool = False
    audio_flowing: bool | None = None
    codec: str | None = Field(default=None, max_length=48)
    sample_rate_hz: int | None = Field(default=None, gt=0, le=1000000)
    channels: int | None = Field(default=None, gt=0, le=64)
    format: str | None = Field(default=None, max_length=32)
    delay_ms: float | None = Field(default=None, ge=0, allow_inf_nan=False)
    level: Percent | None = None
    muted: bool | None = None
    volume_controllable: bool = False
    mute_controllable: bool = False
    suppressed: bool = False


class BluetoothConfirmation(BaseModel):
    id: OpaqueId
    device_id: OpaqueId
    name: str = Field(max_length=128)
    passkey: int | None = Field(default=None, ge=0, le=999999)


class Bluetooth(BaseModel):
    available: bool = False
    writable: bool = False
    stale: bool = False
    controller: BluetoothController | None = None
    devices: list[BluetoothDevice] = Field(default_factory=list)
    streams: list[BluetoothStream] = Field(default_factory=list)
    services: list[ServiceHealth] = Field(default_factory=list)
    pairing_expires_at: datetime | None = None
    confirmation: BluetoothConfirmation | None = None


class ArbitrationStatus(BaseModel):
    policy: PlaybackPolicy = "exclusive"
    available_policies: list[PlaybackPolicy] = Field(default_factory=list)
    managed: bool = False
    status: Literal["disabled", "standby", "active", "degraded"] = "disabled"
    suppressed: list[str] = Field(default_factory=list)
    detail: str | None = None
    version: str | None = None


class Observation(BaseModel):
    sources: list[Source] = Field(default_factory=list)
    dac: DAC = Field(default_factory=DAC)
    master_volume: Volume = Field(default_factory=Volume)
    health: Health = Field(default_factory=Health)
    mixing: bool | None = None
    bluetooth: Bluetooth = Field(default_factory=Bluetooth)


class State(Observation):
    mode: Literal["demo", "live"]
    device_name: str
    device_id: str
    version: str
    build_commit: str | None = None
    observed_at: datetime
    active_source: SourceId | None = None
    selected_source: SourceId | None = None
    overlapping_sources: list[SourceId] = Field(default_factory=list)
    arbitration: ArbitrationStatus = Field(default_factory=ArbitrationStatus)


class Mutation(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class PlayerAction(Mutation):
    action: PlayerActionName
    value: int | bool | RepeatMode | None = None

    @model_validator(mode="after")
    def validate_value(self) -> "PlayerAction":
        value = self.value
        if self.action == "seek" and type(value) is int and 0 <= value <= 86400000:
            return self
        if self.action == "volume" and type(value) is int and 0 <= value <= 100:
            return self
        if self.action in {"shuffle", "mute"} and type(value) is bool:
            return self
        if self.action == "repeat" and value in ("off", "context", "track"):
            return self
        if self.action in {"seek", "volume", "mute", "shuffle", "repeat"} or value is not None:
            raise ValueError("invalid action value")
        return self


class VolumeAction(Mutation):
    level: Percent | None = None
    muted: bool | None = None

    @model_validator(mode="after")
    def validate_volume(self) -> "VolumeAction":
        if self.level is None and self.muted is None:
            raise ValueError("provide level or muted")
        return self


class PairingAction(Mutation):
    action: Literal["start", "cancel", "confirm", "simulate", "simulate_request"]
    confirmation_id: OpaqueId | None = None
    accept: bool | None = None

    @model_validator(mode="after")
    def validate_confirmation(self) -> "PairingAction":
        if self.action == "confirm":
            if self.confirmation_id is None or self.accept is None:
                raise ValueError("confirmation requires identity and a decision")
        elif self.confirmation_id is not None or self.accept is not None:
            raise ValueError("unexpected confirmation fields")
        return self


class DeviceAction(Mutation):
    action: Literal[
        "connect", "disconnect", "forget", "trust", "untrust", "volume", "mute", "pause",
        "simulate_play", "simulate_stop",
    ]
    level: Percent | None = None
    muted: bool | None = None

    @model_validator(mode="after")
    def validate_value(self) -> "DeviceAction":
        if (self.action == "volume") != (self.level is not None):
            raise ValueError("volume requires a level")
        if (self.action == "mute") != (self.muted is not None):
            raise ValueError("mute requires a decision")
        return self


class PolicyAction(Mutation):
    policy: PlaybackPolicy
