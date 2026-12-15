"""Allowlisted system D-Bus access for BlueZ and BlueALSA 4.3.1."""

import asyncio
from collections.abc import Callable, Coroutine
from contextlib import suppress
from hashlib import sha256
import hmac
import os
from pathlib import Path
import re
import secrets
import stat
from time import monotonic
import unicodedata

from dbus_next import BusType, Message, MessageType, Variant
from dbus_next.aio import MessageBus
from dbus_next.errors import DBusError

from .errors import AgentError
from .pairing import PairingRejected


BLUEZ = "org.bluez"
SYSTEMD = "org.freedesktop.systemd1"
DBUS = "org.freedesktop.DBus"
PROPERTIES = "org.freedesktop.DBus.Properties"
OBJECTS = "org.freedesktop.DBus.ObjectManager"
ADAPTER = "org.bluez.Adapter1"
DEVICE = "org.bluez.Device1"
MEDIA_CONTROL = "org.bluez.MediaControl1"
MEDIA_PLAYER = "org.bluez.MediaPlayer1"
AGENT_MANAGER = "org.bluez.AgentManager1"
AGENT = "org.bluez.Agent1"
AGENT_PATH = "/org/hifi/BluetoothAgent"
PCM = "org.bluealsa.PCM1"
A2DP_AUDIO_ROLES = {
    "0000110a-0000-1000-8000-00805f9b34fb",  # Audio Source
    "0000110b-0000-1000-8000-00805f9b34fb",  # Audio Sink
    "0000110d-0000-1000-8000-00805f9b34fb",  # AVDTP incoming channel authorization
    "0000110e-0000-1000-8000-00805f9b34fb",  # AVCTP incoming channel authorization
}
SERVICE_NAMES = ("bluetooth.service", "bluealsa.service")
AGENT_SIGNATURES = {
    "RequestConfirmation": "ou", "RequestAuthorization": "o",
    "AuthorizeService": "os", "Cancel": "", "Release": "",
}
RELEVANT_PROPERTIES = {
    ADAPTER: {"Alias", "Powered", "Pairable", "Discoverable"},
    DEVICE: {"Alias", "Name", "Paired", "Bonded", "Trusted", "Connected"},
    MEDIA_CONTROL: {"Connected", "Player"},
    MEDIA_PLAYER: {"Status"},
    PCM: {"Transport", "Mode", "Device", "Running", "Codec", "Sampling",
          "Channels", "Format", "Delay", "Volume", "SoftVolume"},
}
FORMATS = {0x0108: "U8", 0x8210: "S16_LE", 0x8318: "S24_3LE", 0x8418: "S24_LE", 0x8420: "S32_LE"}
MAC = re.compile(r"(?i)(?<![0-9a-f])(?:[0-9a-f]{2}[:-_]){5}[0-9a-f]{2}(?![0-9a-f])")
URI = re.compile(r"[a-zA-Z][a-zA-Z0-9.+-]*://")
DBUS_TICKS = 5


class BusFailure(RuntimeError):
    """The D-Bus call failed. Raw peer text is intentionally discarded."""


def load_identity_key(path: Path) -> bytes:
    flags = os.O_CLOEXEC | os.O_NOFOLLOW
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK | flags)
    except FileNotFoundError:
        try:
            fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | flags, 0o600)
        except FileExistsError:
            fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK | flags)
        else:
            with os.fdopen(fd, "wb") as file:
                key = secrets.token_bytes(32)
                file.write(key)
                file.flush()
                os.fsync(file.fileno())
            return key
    with os.fdopen(fd, "rb") as file:
        metadata = os.fstat(file.fileno())
        if (
            not stat.S_ISREG(metadata.st_mode) or metadata.st_uid != os.geteuid()
            or metadata.st_mode & 0o077
        ):
            raise ValueError("device ID key requires a private regular file owned by the service")
        key = file.read(33)
        if len(key) != 32:
            raise ValueError("invalid device ID key")
        return key


def safe_label(value: object, fallback: str) -> str:
    if not isinstance(value, str) or URI.search(value):
        return fallback
    label = MAC.sub("", value)
    label = " ".join("".join(
        char if unicodedata.category(char)[0] != "C" else " " for char in label
    ).split())[:80]
    return label or fallback


def unsigned(value: object, maximum: int, minimum: int = 0) -> int | None:
    return value if type(value) is int and minimum <= value <= maximum else None


def volume_values(raw: object, channels: int | None) -> tuple[int | None, bool | None]:
    value = unsigned(raw, 0xffff)
    if value is None or channels not in (1, 2):
        return None, None
    samples = [value >> 8] if channels == 1 else [value >> 8, value & 0xff]
    return round(max(sample & 0x7f for sample in samples) * 100 / 127), all(sample & 0x80 for sample in samples)


def update_volume(raw: int, channels: int, *, level: int | None = None, muted: bool | None = None) -> int:
    left, right = raw >> 8, raw & 0xff

    def update(sample: int) -> int:
        gain = sample & 0x7f if level is None else round(level * 127 / 100)
        mute = sample & 0x80 if muted is None else (0x80 if muted else 0)
        return gain | mute

    return (update(left) << 8) | (update(right) if channels == 2 else right)


def property_values(values: dict) -> dict:
    return {key: value.value for key, value in values.items() if isinstance(value, Variant)}


class BluetoothBus:
    def __init__(
        self, *, adapter: str = "hci0", bluealsa_service: str = "org.bluealsa",
        bridge_unit: str = "hifi-bluetooth.service", writable: bool = False,
        pcm_controls: bool = False, key_path: Path = Path("/var/lib/hifi-agent/device-id.key"),
        call_timeout: float = 2.0,
    ) -> None:
        if not re.fullmatch(r"hci[0-9]{1,6}", adapter):
            raise ValueError("expected an HCI adapter name such as hci0")
        if not re.fullmatch(r"org\.bluealsa(?:\.[A-Za-z_][A-Za-z_0-9-]*)?", bluealsa_service):
            raise ValueError("invalid BlueALSA bus service name")
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.@:-]{0,170}\.service", bridge_unit):
            raise ValueError("expected a systemd service name")
        if not 0 < call_timeout <= 5:
            raise ValueError("D-Bus call timeout must be positive and at most five seconds")
        self.adapter_path = f"/org/bluez/{adapter}"
        self.device_path = re.compile(
            rf"{re.escape(self.adapter_path)}/dev_(?:[A-Fa-f0-9]{{2}}_){{5}}[A-Fa-f0-9]{{2}}"
        )
        self.bluealsa = bluealsa_service
        self.bridge_unit = bridge_unit
        self.writable = writable
        self.pcm_controls = pcm_controls
        self.key_path = Path(key_path)
        self.call_timeout = call_timeout
        self._bus: MessageBus | None = None
        self._owners: dict[str, str] = {}
        self._objects: dict[str, dict[str, dict]] = {BLUEZ: {}, self.bluealsa: {}}
        self._tasks: set[asyncio.Task] = set()
        self._reloads: dict[str, asyncio.Task] = {}
        self._dirty: set[str] = set()
        self._writing = asyncio.Lock()
        self._registered_owner: str | None = None
        self._release_task: asyncio.Task | None = None
        self._guard_task: asyncio.Task | None = None
        self._pairing_enabled = False
        self._closing = False
        self._bridge_status = "unavailable"
        self._bridge_read = float("-inf")
        self._key = b""
        self._on_change: Callable[[], None] = lambda: None
        self._pairing = None

    async def start(self, on_change: Callable[[], None], pairing) -> None:
        self._key = load_identity_key(self.key_path)
        self._on_change = on_change
        self._pairing = pairing
        await self._connect()
        self._schedule(self._watch_bus())

    async def _connect(self) -> None:
        bus = await asyncio.wait_for(MessageBus(bus_type=BusType.SYSTEM).connect(), self.call_timeout)
        self._bus = bus
        bus.add_message_handler(self._on_message)
        matches = [
            f"type='signal',sender='{DBUS}',interface='{DBUS}',member='NameOwnerChanged',arg0='{name}'"
            for name in (BLUEZ, self.bluealsa)
        ]
        for name in (BLUEZ, self.bluealsa):
            matches.extend((f"type='signal',sender='{name}',interface='{PROPERTIES}'",
                            f"type='signal',sender='{name}',interface='{OBJECTS}'"))
        try:
            for rule in matches:
                await self._call(DBUS, "/org/freedesktop/DBus", DBUS, "AddMatch", "s", [rule])
        except BaseException:
            bus.disconnect()
            self._bus = None
            raise
        await asyncio.gather(*(self._sync_service(name, resolve_owner=True) for name in (BLUEZ, self.bluealsa)))

    def _schedule(self, coro: Coroutine) -> asyncio.Task:
        task = asyncio.create_task(coro)
        self._tasks.add(task)

        def completed(done: asyncio.Task) -> None:
            self._tasks.discard(done)
            if not done.cancelled():
                done.exception()

        task.add_done_callback(completed)
        return task

    async def _watch_bus(self) -> None:
        while not self._closing:
            if self._bus is not None:
                with suppress(Exception):
                    await self._bus.wait_for_disconnect()
                if self._closing:
                    return
                self._bus = None
                for service in self._objects:
                    self._objects[service] = {}
                self._owners.clear()
                self._registered_owner = None
                self._pairing_enabled = False
                self._bridge_status = "unavailable"
                self._bridge_read = float("-inf")
                self._on_change()
                await self._pairing.cancel_request()
            await asyncio.sleep(DBUS_TICKS)
            with suppress(BusFailure, DBusError, OSError, TimeoutError, EOFError):
                await self._connect()
                self._enforce_safe_idle()
                self._on_change()

    async def _call(
        self, destination: str, path: str, interface: str, member: str,
        signature: str = "", data: list | None = None,
    ) -> list:
        if self._bus is None:
            raise BusFailure
        try:
            reply = await asyncio.wait_for(self._bus.call(Message(
                destination=destination, path=path, interface=interface, member=member,
                signature=signature, body=data if data is not None else [],
            )), self.call_timeout)
        except (OSError, DBusError, TimeoutError, EOFError) as error:
            raise BusFailure from error
        if reply is None or reply.message_type != MessageType.METHOD_RETURN:
            raise BusFailure
        return reply.body

    def _target(self, service: str) -> str:
        name = self._owners.get(service)
        if not name:
            raise BusFailure
        return name

    async def _sync_service(self, service: str, *, resolve_owner: bool = False) -> None:
        try:
            if resolve_owner:
                body = await self._call(DBUS, "/org/freedesktop/DBus", DBUS, "GetNameOwner", "s", [service])
                if isinstance(body[0], str) and body[0].startswith(":"):
                    self._owners[service] = body[0]
            owner = self._target(service)
            path = "/" if service == BLUEZ else "/org/bluealsa"
            result = await self._call(owner, path, OBJECTS, "GetManagedObjects")
            if self._owners.get(service) != owner:
                return
            self._objects[service] = {
                object_path: {
                    interface: property_values(data) for interface, data in interfaces.items()
                    if interface in RELEVANT_PROPERTIES
                }
                for object_path, interfaces in result[0].items()
                if self._relevant_path(service, object_path)
            }
        except (BusFailure, IndexError, AttributeError):
            self._objects[service] = {}

    def _relevant_path(self, service: str, path: str) -> bool:
        if service == BLUEZ:
            return path == self.adapter_path or path.startswith(f"{self.adapter_path}/")
        return path.startswith("/org/bluealsa/")

    def _invalidate(self, service: str) -> None:
        self._dirty.add(service)
        prior = self._reloads.get(service)
        if prior is None or prior.done():
            self._reloads[service] = self._schedule(self._reload(service))

    async def _reload(self, service: str) -> None:
        while service in self._dirty:
            self._dirty.discard(service)
            await asyncio.sleep(0.1)
            await self._sync_service(service)
            if service == BLUEZ:
                self._enforce_safe_idle()
            self._on_change()

    def _enforce_safe_idle(self) -> None:
        if self.writable and not self._closing and (self._guard_task is None or self._guard_task.done()):
            self._guard_task = self._schedule(self._close_idle_flags())

    async def _close_idle_flags(self) -> None:
        async with self._writing:
            flags = self._objects[BLUEZ].get(self.adapter_path, {}).get(ADAPTER, {})
            if not self._pairing_enabled and flags.get("Powered") is True and (
                flags.get("Pairable") is True or flags.get("Discoverable") is True
            ):
                with suppress(BusFailure):
                    await self._disable()

    def _on_message(self, message: Message):
        if message.message_type == MessageType.METHOD_CALL and message.path == AGENT_PATH and message.interface == AGENT:
            if not message.sender or message.sender != self._registered_owner or message.sender != self._owners.get(BLUEZ):
                return Message.new_error(message, "org.bluez.Error.Rejected", "Pairing request rejected")
            if AGENT_SIGNATURES.get(message.member) != message.signature:
                return Message.new_error(message, "org.bluez.Error.Rejected", "Pairing request rejected")
            self._schedule(self._answer(message))
            return True

        if message.message_type != MessageType.SIGNAL:
            return None
        if (
            message.sender == DBUS and message.interface == DBUS and message.member == "NameOwnerChanged"
            and message.signature == "sss" and message.body[0] in self._objects
        ):
            service, _, owner = message.body
            self._objects[service] = {}
            if owner:
                self._owners[service] = owner
                self._invalidate(service)
            else:
                self._owners.pop(service, None)
            if service == BLUEZ:
                self._registered_owner = None
                self._pairing_enabled = False
                self._schedule(self._pairing.cancel_request())
            self._bridge_read = float("-inf")
            self._on_change()
            return None
        for service, owner in self._owners.items():
            if message.sender == owner:
                self._object_changed(service, message)
                break
        return None

    def _object_changed(self, service: str, message: Message) -> None:
        if (
            message.interface == OBJECTS and message.member == "InterfacesRemoved"
            and message.signature == "oas" and self._relevant_path(service, message.body[0])
        ):
            path, interfaces = message.body
            known = self._objects[service].get(path, {})
            for name in interfaces:
                known.pop(name, None)
            if not known:
                self._objects[service].pop(path, None)
            if service == BLUEZ and path == self.adapter_path and ADAPTER in interfaces:
                self._pairing_enabled = False
                self._schedule(self._pairing.cancel_request())
            self._on_change()
            return
        if (
            message.interface == OBJECTS and message.member == "InterfacesAdded"
            and message.signature == "oa{sa{sv}}" and self._relevant_path(service, message.body[0])
        ):
            self._invalidate(service)
            return
        if (
            message.interface != PROPERTIES or message.member != "PropertiesChanged"
            or message.signature != "sa{sv}as" or not self._relevant_path(service, message.path)
        ):
            return
        interface, changed, invalidated = message.body
        allowed = RELEVANT_PROPERTIES.get(interface)
        if not allowed or not allowed.intersection(set(changed) | set(invalidated)):
            return
        objects = self._objects[service]
        properties = objects.get(message.path, {}).get(interface)
        values = {key: value for key, value in property_values(changed).items() if key in allowed}
        was_paired = self._paired(properties or {}) if interface == DEVICE else False
        if properties is None:
            self._invalidate(service)
        else:
            properties.update(values)
            for key in invalidated:
                properties.pop(key, None)
            if allowed.intersection(invalidated):
                self._invalidate(service)

        if (
            service == BLUEZ and interface == DEVICE and self.device_path.fullmatch(message.path)
            and not was_paired and values.get("Paired") is True
        ):
            self._schedule(self._pairing.enrolled(self._opaque("device", message.path)))
        if service == BLUEZ and interface == ADAPTER and message.path == self.adapter_path:
            if values.get("Powered") is False:
                self._pairing_enabled = False
                self._schedule(self._pairing.cancel_request())
            self._enforce_safe_idle()
        self._on_change()

    def _opaque(self, kind: str, path: str) -> str:
        return hmac.digest(self._key, f"{kind}:{path}".encode(), sha256).hex()[:32]

    async def _answer(self, message: Message) -> None:
        bus = self._bus
        if bus is None:
            return
        try:
            method = message.member
            if method in {"Cancel", "Release"}:
                if method == "Release":
                    self._registered_owner = None
                self._schedule(self._pairing.cancel_request())
            else:
                path = message.body[0]
                if not self.device_path.fullmatch(path):
                    raise PairingRejected
                device_id = self._opaque("device", path)
                device = self._objects[BLUEZ].get(path, {}).get(DEVICE, {})
                if method == "AuthorizeService":
                    uuid = message.body[1].lower()
                    if uuid not in A2DP_AUDIO_ROLES or not (
                        self._pairing.may_authorize(device_id) or self._paired(device) and device.get("Trusted") is True
                    ):
                        raise PairingRejected
                else:
                    value = message.body[1] if method == "RequestConfirmation" else None
                    if value is not None and value > 999999:
                        raise PairingRejected
                    name = safe_label(device.get("Alias") or device.get("Name"), "Bluetooth")
                    await self._pairing.request_confirmation(device_id, name, value)
            reply = Message.new_method_return(message)
        except (PairingRejected, AgentError, BusFailure):
            reply = Message.new_error(message, "org.bluez.Error.Rejected", "Pairing request rejected")
        with suppress(Exception):
            await bus.send(reply)

    async def _set(
        self, service: str, path: str, interface: str, key: str, signature: str, value, *, owner: str | None = None,
    ) -> None:
        target = self._target(service)
        if owner is not None and target != owner:
            raise BusFailure
        await self._call(target, path, PROPERTIES, "Set", "ssv", [interface, key, Variant(signature, value)])

    async def _register(self, owner: str) -> None:
        if self._target(BLUEZ) != owner:
            raise BusFailure
        if self._registered_owner == owner:
            return
        await self._call(owner, "/org/bluez", AGENT_MANAGER, "RegisterAgent", "os", [AGENT_PATH, "DisplayYesNo"])
        if self._owners.get(BLUEZ) != owner:
            raise BusFailure
        self._registered_owner = owner
        try:
            await self._call(owner, "/org/bluez", AGENT_MANAGER, "RequestDefaultAgent", "o", [AGENT_PATH])
        except BaseException:
            with suppress(BusFailure):
                await self._unregister()
            raise

    async def _unregister(self) -> None:
        owner, self._registered_owner = self._registered_owner, None
        if owner is None:
            return
        await self._call(owner, "/org/bluez", AGENT_MANAGER, "UnregisterAgent", "o", [AGENT_PATH])

    async def _unregister_when_idle(self) -> None:
        # Allow BlueZ to finish authorization for the selected A2DP device.
        await asyncio.sleep(16)
        async with self._writing:
            if not self._pairing_enabled:
                with suppress(BusFailure):
                    await self._unregister()

    async def _disable(self, owner: str | None = None) -> None:
        owner = owner or self._target(BLUEZ)
        failure = False
        for prop in ("Pairable", "Discoverable"):
            try:
                await self._set(BLUEZ, self.adapter_path, ADAPTER, prop, "b", False, owner=owner)
            except BusFailure:
                failure = True
        if failure:
            raise BusFailure

    async def set_pairing(self, enabled: bool, timeout: int = 120) -> None:
        if not self.writable and enabled:
            raise AgentError("read_only")
        if not self.writable:
            return
        async with self._writing:
            if self._release_task is not None:
                self._release_task.cancel()
                self._release_task = None
            adapter = self._objects[BLUEZ].get(self.adapter_path, {}).get(ADAPTER)
            if not enabled:
                self._pairing_enabled = False
                if self._registered_owner:
                    self._release_task = self._schedule(self._unregister_when_idle())
            if adapter is None or adapter.get("Powered") is not True:
                if enabled:
                    raise AgentError("controller_unavailable")
                return
            try:
                if enabled:
                    if type(timeout) is not int or not 1 <= timeout <= 120:
                        raise AgentError("invalid_timeout")
                    owner = self._target(BLUEZ)
                    # Set both finite timeouts before either mode is opened.
                    await self._disable(owner)
                    await self._register(owner)
                    for prop in ("PairableTimeout", "DiscoverableTimeout"):
                        await self._set(BLUEZ, self.adapter_path, ADAPTER, prop, "u", timeout, owner=owner)
                    await self._set(BLUEZ, self.adapter_path, ADAPTER, "Pairable", "b", True, owner=owner)
                    await self._set(BLUEZ, self.adapter_path, ADAPTER, "Discoverable", "b", True, owner=owner)
                    if self._target(BLUEZ) != owner:
                        raise BusFailure
                    self._pairing_enabled = True
                else:
                    await self._disable()
            except (BusFailure, asyncio.CancelledError) as error:
                if enabled:
                    with suppress(BusFailure):
                        await self._disable()
                    with suppress(BusFailure):
                        await self._unregister()
                if isinstance(error, asyncio.CancelledError):
                    raise
                raise AgentError("controller_write_failed") from None

    @staticmethod
    def _paired(properties: dict) -> bool:
        return properties.get("Paired") is True or properties.get("Bonded") is True

    def _player_path(self, device: str) -> str | None:
        objects = self._objects[BLUEZ]
        control = objects.get(device, {}).get(MEDIA_CONTROL, {})
        player = control.get("Player")
        if (
            control.get("Connected") is True and isinstance(player, str)
            and re.fullmatch(rf"{re.escape(device)}/player[0-9]+", player)
            and objects.get(player, {}).get(MEDIA_PLAYER, {}).get("Status") == "playing"
        ):
            return player
        return None

    @staticmethod
    def _input_pcm(properties: dict, device: str) -> bool:
        return (
            properties.get("Device") == device and properties.get("Transport") == "A2DP-sink"
            and properties.get("Mode") == "source"
        )

    def _device_pcms(self, device: str) -> list[tuple[str, dict]]:
        return [
            (path, settings)
            for path, interfaces in self._objects[self.bluealsa].items()
            if self._input_pcm(settings := interfaces.get(PCM, {}), device)
        ]

    def _volume_available(self, properties: dict, unique: bool) -> bool:
        return (
            self.writable and self.pcm_controls and unique and properties.get("SoftVolume") is True
            and unsigned(properties.get("Volume"), 0xffff) is not None
            and unsigned(properties.get("Channels"), 2, 1) is not None
        )

    async def _bridge_health(self) -> str:
        if monotonic() - self._bridge_read < 30:
            return self._bridge_status
        self._bridge_read = monotonic()
        try:
            path, = await self._call(
                SYSTEMD, "/org/freedesktop/systemd1", f"{SYSTEMD}.Manager", "GetUnit", "s", [self.bridge_unit]
            )
            state, = await self._call(SYSTEMD, path, PROPERTIES, "Get", "ss", [f"{SYSTEMD}.Unit", "ActiveState"])
            status = state.value
        except (BusFailure, AttributeError, ValueError):
            status = "unknown"
        self._bridge_status = (
            "active" if status in {"active", "reloading"} else
            "inactive" if status in {"inactive", "failed", "activating", "deactivating", "maintenance"} else
            "unavailable"
        )
        return self._bridge_status

    async def snapshot(self) -> dict:
        bridge = await self._bridge_health()
        adapter = self._objects[BLUEZ].get(self.adapter_path, {}).get(ADAPTER)
        properties = adapter or {}
        devices, streams = [], []
        for path, interfaces in self._objects[BLUEZ].items():
            device = interfaces.get(DEVICE)
            if device is None or not self.device_path.fullmatch(path):
                continue
            paired = self._paired(device)
            connected = device.get("Connected") is True
            trusted = device.get("Trusted") is True
            if not (paired or connected or trusted):
                continue
            device_id = self._opaque("device", path)
            devices.append({
                "id": device_id, "name": safe_label(device.get("Alias") or device.get("Name"), "Bluetooth"),
                "paired": paired, "connected": connected, "trusted": trusted,
                "can_pause": self.writable and paired and connected and self._player_path(path) is not None,
            })
            if not connected:
                continue
            pcms = self._device_pcms(path)
            for pcm_path, pcm in pcms:
                channels = unsigned(pcm.get("Channels"), 32, 1)
                level, muted = volume_values(pcm.get("Volume"), channels)
                controls = paired and self._volume_available(pcm, len(pcms) == 1)
                delay = unsigned(pcm.get("Delay"), 0xffff)
                codec = pcm.get("Codec")
                streams.append({
                    "id": self._opaque("pcm", pcm_path), "device_id": device_id,
                    "transport_active": pcm.get("Running") is True, "audio_flowing": None,
                    "codec": codec if isinstance(codec, str) and re.fullmatch(r"[A-Za-z0-9.+_-]{1,24}", codec) else None,
                    "sample_rate_hz": unsigned(pcm.get("Sampling"), 768000, 1), "channels": channels,
                    "format": FORMATS.get(unsigned(pcm.get("Format"), 0xffff)),
                    "delay_ms": delay / 10 if delay is not None else None, "level": level, "muted": muted,
                    "volume_controllable": controls, "mute_controllable": controls,
                })
        devices.sort(key=lambda device: (device["name"].casefold(), device["id"]))
        streams.sort(key=lambda stream: (stream["device_id"], stream["id"]))
        return {
            "available": adapter is not None,
            "controller": {
                "available": adapter is not None, "powered": properties.get("Powered") is True,
                "discoverable": properties.get("Discoverable") is True, "pairable": properties.get("Pairable") is True,
                "alias": safe_label(properties.get("Alias"), "Bluetooth") if adapter is not None else None,
            },
            "devices": devices, "streams": streams,
            "services": [
                {"name": SERVICE_NAMES[0], "status": "active" if BLUEZ in self._owners else "unavailable"},
                {"name": SERVICE_NAMES[1], "status": "active" if self.bluealsa in self._owners else "unavailable"},
                {"name": self.bridge_unit, "status": bridge},
            ],
        }

    async def _volume(self, device: str, action: str, level: int | None, muted: bool | None) -> None:
        if not self.pcm_controls:
            raise AgentError("unsupported")
        pcms = self._device_pcms(device)
        if len(pcms) != 1:
            raise AgentError("unsupported")
        path, _ = pcms[0]
        owner = self._target(self.bluealsa)
        body = await self._call(owner, path, PROPERTIES, "GetAll", "s", [PCM])
        fresh = property_values(body[0])
        if not self._input_pcm(fresh, device) or not self._volume_available(fresh, True):
            raise AgentError("unsupported")
        if (
            action == "volume" and (unsigned(level, 100) is None or muted is not None)
            or action == "mute" and (type(muted) is not bool or level is not None)
        ):
            raise AgentError("invalid_arguments")
        value = update_volume(fresh["Volume"], fresh["Channels"], level=level, muted=muted)
        if value != fresh["Volume"]:
            await self._set(self.bluealsa, path, PCM, "Volume", "q", value, owner=owner)

    async def device_action(
        self, device_id: str, action: str, *, level: int | None = None, muted: bool | None = None,
    ) -> None:
        if not self.writable:
            raise AgentError("read_only")
        async with self._writing:
            device = next((
                path for path, interfaces in self._objects[BLUEZ].items()
                if DEVICE in interfaces and self.device_path.fullmatch(path)
                and self._opaque("device", path) == device_id
            ), None)
            if device is None:
                raise AgentError("device_not_found")
            properties = self._objects[BLUEZ][device][DEVICE]
            paired = self._paired(properties)
            connected = properties.get("Connected") is True
            trusted = properties.get("Trusted") is True
            if not (paired or connected or trusted):
                raise AgentError("device_not_found")
            try:
                if action == "connect" and paired:
                    if not connected:
                        await self._call(self._target(BLUEZ), device, DEVICE, "Connect")
                elif action == "disconnect":
                    if connected:
                        await self._call(self._target(BLUEZ), device, DEVICE, "Disconnect")
                elif action in {"trust", "untrust"} and (paired or action == "untrust" and trusted):
                    await self._set(BLUEZ, device, DEVICE, "Trusted", "b", action == "trust")
                elif action == "forget":
                    await self._call(self._target(BLUEZ), self.adapter_path, ADAPTER, "RemoveDevice", "o", [device])
                elif action == "pause" and connected and paired and (player := self._player_path(device)):
                    await self._call(self._target(BLUEZ), player, MEDIA_PLAYER, "Pause")
                elif action in {"volume", "mute"} and connected and paired:
                    await self._volume(device, action, level, muted)
                else:
                    raise AgentError("unsupported")
            except (BusFailure, IndexError, AttributeError):
                raise AgentError("device_action_failed") from None

    async def close(self) -> None:
        self._closing = True
        if self._release_task is not None:
            self._release_task.cancel()
        with suppress(BusFailure):
            await self._unregister()
        tasks = list(self._tasks)
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        if self._bus is not None:
            self._bus.disconnect()
            self._bus = None
