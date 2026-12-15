import asyncio
from contextlib import asynccontextmanager
import json
from pathlib import Path
import shutil

from dbus_next import Message, MessageType, Variant
from dbus_next.aio import MessageBus
import pytest

from bluetooth_agent.dbus_adapter import (
    ADAPTER, AGENT, AGENT_MANAGER, AGENT_PATH, BLUEZ, DEVICE, MEDIA_CONTROL, MEDIA_PLAYER,
    OBJECTS, PCM, PROPERTIES, BluetoothBus, load_identity_key, safe_label, update_volume,
    volume_values,
)
from bluetooth_agent.errors import AgentError
from bluetooth_agent.pairing import PairingSession


ADAPTER_PATH = "/org/bluez/hci0"
PHONE = f"{ADAPTER_PATH}/dev_12_34_56_78_9A_BC"
LAPTOP = f"{ADAPTER_PATH}/dev_AA_BB_CC_DD_EE_FF"
GUEST = f"{ADAPTER_PATH}/dev_90_12_34_56_78_9A"
PLAYER = f"{PHONE}/player0"
P_PHONE = "/org/bluealsa/hci0/dev_12_34_56_78_9A_BC/a2dpsnk/source"
P_LAPTOP = "/org/bluealsa/hci0/dev_AA_BB_CC_DD_EE_FF/a2dpsnk/source"
AUDIO = "0000110d-0000-1000-8000-00805f9b34fb"
HID = "00001124-0000-1000-8000-00805f9b34fb"


def device(alias: str, *, paired=True, connected=True, trusted=False):
    return {DEVICE: {
        "Alias": Variant("s", alias), "Paired": Variant("b", paired),
        "Connected": Variant("b", connected), "Trusted": Variant("b", trusted),
    }}


def controller(*, powered=True, discoverable=False, pairable=False):
    return {ADAPTER: {
        "Alias": Variant("s", "HiFi Audio"), "Powered": Variant("b", powered),
        "Discoverable": Variant("b", discoverable), "Pairable": Variant("b", pairable),
    }}


def pcm(sender: str, *, running: bool, volume: int, codec="SBC", soft=True):
    return {PCM: {
        "Device": Variant("o", sender), "Transport": Variant("s", "A2DP-sink"),
        "Mode": Variant("s", "source"), "Running": Variant("b", running),
        "Codec": Variant("s", codec), "Sampling": Variant("u", 48000),
        "Format": Variant("q", 0x8210), "Channels": Variant("y", 2),
        "Delay": Variant("q", 371), "SoftVolume": Variant("b", soft),
        "Volume": Variant("q", volume),
    }}


class FakeService:
    def __init__(self, bus, objects):
        self.bus = bus
        self.objects = objects
        self.calls = []
        self.fail_true = None
        self.agent_path = None
        self.bus.add_message_handler(self.message)

    def message(self, message):
        if message.message_type != MessageType.METHOD_CALL:
            return None
        self.calls.append((message.path, message.interface, message.member, message.body))
        if message.interface == OBJECTS and message.member == "GetManagedObjects":
            return Message.new_method_return(message, "a{oa{sa{sv}}}", [self.objects])
        if message.interface == PROPERTIES:
            if message.member == "GetAll":
                if message.path not in self.objects:
                    return Message.new_error(message, "org.freedesktop.DBus.Error.UnknownObject", "test")
                return Message.new_method_return(message, "a{sv}", [self.objects[message.path][message.body[0]]])
            if message.member == "Set":
                interface, prop, value = message.body
                if prop == self.fail_true and value.value is True:
                    return Message.new_error(message, "org.bluez.Error.Failed", "test")
                self.changed(message.path, interface, prop, value)
                return Message.new_method_return(message)
        if message.interface == AGENT_MANAGER:
            if message.member == "RegisterAgent":
                self.agent_path = message.body[0]
            return Message.new_method_return(message)
        if message.interface in {DEVICE, ADAPTER, MEDIA_PLAYER}:
            return Message.new_method_return(message)
        return None

    def changed(self, path, interface, prop, value):
        self.objects[path][interface][prop] = value
        self.bus.send(Message.new_signal(
            path, PROPERTIES, "PropertiesChanged", "sa{sv}as", [interface, {prop: value}, []],
        ))


@asynccontextmanager
async def private_bus(monkeypatch):
    daemon = shutil.which("dbus-daemon")
    if daemon is None:
        pytest.skip("dbus-daemon required for private fake-service integration")
    process = await asyncio.create_subprocess_exec(
        daemon, "--session", "--nofork", "--print-address=1", stdout=asyncio.subprocess.PIPE,
    )
    address = (await asyncio.wait_for(process.stdout.readline(), 3)).decode().strip()
    monkeypatch.setenv("DBUS_SYSTEM_BUS_ADDRESS", address)
    buses = []

    async def open_bus(name=None):
        bus = await MessageBus(bus_address=address).connect()
        buses.append(bus)
        if name:
            await bus.request_name(name)
        return bus

    try:
        yield open_bus
    finally:
        for bus in buses:
            bus.disconnect()
        process.terminate()
        await asyncio.wait_for(process.wait(), 3)


async def eventually(predicate, timeout=3):
    async with asyncio.timeout(timeout):
        while not predicate():
            await asyncio.sleep(.01)


def test_persistent_key_and_label_redaction(tmp_path):
    key_path = tmp_path / "device.key"
    first = load_identity_key(key_path)
    assert len(first) == 32
    assert first == load_identity_key(key_path)
    assert key_path.stat().st_mode & 0o777 == 0o600
    key_path.chmod(0o644)
    with pytest.raises(ValueError):
        load_identity_key(key_path)
    assert safe_label("AA:BB:CC:DD:EE:FF", "Bluetooth") == "Bluetooth"
    assert safe_label("Phone  AA_BB_CC_DD_EE_FF", "Bluetooth") == "Phone"
    assert safe_label("Noise\u202e Blue", "Bluetooth") == "Noise Blue"
    assert safe_label("https://test.invalid?private=value", "Bluetooth") == "Bluetooth"


def test_pcm_channel_volume_updates_preserve_other_bits():
    assert volume_values(0x9a37, 2) == (43, False)
    assert volume_values(0x9a37, 1) == (20, True)
    assert volume_values(0x9a37, 3) == (None, None)
    assert update_volume(0x9a37, 2, muted=True) == 0x9ab7
    assert update_volume(0x9a37, 2, muted=False) == 0x1a37
    assert update_volume(0x9a37, 2, level=100) == 0xff7f
    assert update_volume(0x9a00, 1, level=50) == 0xc000


def test_private_bus_multidevice_state_volume_and_signal(monkeypatch, tmp_path):
    async def run():
        async with private_bus(monkeypatch) as open_bus:
            bluez = FakeService(await open_bus(BLUEZ), {
                ADAPTER_PATH: controller(),
                PHONE: device("Phone 12:34:56:78:9A:BC", trusted=True) | {
                    MEDIA_CONTROL: {"Connected": Variant("b", True), "Player": Variant("o", PLAYER)},
                },
                PLAYER: {MEDIA_PLAYER: {"Status": Variant("s", "playing")}},
                LAPTOP: device("Laptop"),
                GUEST: device("Discovered neighbor", paired=False, connected=False),
            })
            bluealsa = FakeService(await open_bus("org.bluealsa"), {
                P_PHONE: pcm(PHONE, running=True, volume=0x9a37),
                P_LAPTOP: pcm(LAPTOP, running=False, volume=0x5a5a, codec="SBC"),
            })
            changes = asyncio.Event()
            bus = BluetoothBus(key_path=tmp_path / "id", writable=True, pcm_controls=True)
            pairing = PairingSession(bus, changes.set, writable=True)
            await bus.start(changes.set, pairing)
            try:
                initial = await bus.snapshot()
                assert initial["available"]
                assert [device["name"] for device in initial["devices"]] == ["Laptop", "Phone"]
                assert all(segment not in json.dumps(initial) for segment in ("12:34", "AA_BB", "/org/bluez"))
                by_name = {row["name"]: row for row in initial["devices"]}
                phone, laptop = by_name["Phone"], by_name["Laptop"]
                streams = {stream["device_id"]: stream for stream in initial["streams"]}
                assert phone["can_pause"] and not laptop["can_pause"]
                assert len(streams) == 2 and streams[phone["id"]]["transport_active"]
                assert not streams[laptop["id"]]["transport_active"]
                assert streams[phone["id"]]["audio_flowing"] is None
                assert streams[phone["id"]]["format"] == "S16_LE"
                assert streams[phone["id"]]["delay_ms"] == 37.1
                assert streams[phone["id"]]["codec"] == "SBC"
                assert streams[phone["id"]]["level"] == 43
                assert streams[phone["id"]]["volume_controllable"]

                changes.clear()
                bluealsa.changed(P_LAPTOP, PCM, "Running", Variant("b", True))
                await asyncio.wait_for(changes.wait(), 2)
                active = await bus.snapshot()
                assert all(stream["transport_active"] for stream in active["streams"])
                assert {stream["id"] for stream in initial["streams"]} == {stream["id"] for stream in active["streams"]}

                await bus.device_action(phone["id"], "mute", muted=True)
                assert bluealsa.objects[P_PHONE][PCM]["Volume"].value == 0x9ab7
                await bus.device_action(phone["id"], "volume", level=100)
                assert bluealsa.objects[P_PHONE][PCM]["Volume"].value == 0xffff
                assert bluealsa.objects[P_LAPTOP][PCM]["Volume"].value == 0x5a5a
                await bus.device_action(phone["id"], "pause")
                assert bluez.calls[-1][:3] == (PLAYER, MEDIA_PLAYER, "Pause")
                with pytest.raises(AgentError, match="unsupported"):
                    await bus.device_action(laptop["id"], "pause")
                with pytest.raises(AgentError, match="device_not_found"):
                    await bus.device_action(bus._opaque("device", GUEST), "connect")

                await bluealsa.bus.release_name("org.bluealsa")
                await eventually(lambda: "org.bluealsa" not in bus._owners)
                partial = await bus.snapshot()
                assert partial["available"] and len(partial["devices"]) == 2 and partial["streams"] == []
            finally:
                await bus.close()

    asyncio.run(run())


def test_private_bus_pairing_checks_caller_confirmation_and_blue_z_timeouts(monkeypatch, tmp_path):
    async def run():
        async with private_bus(monkeypatch) as open_bus:
            bluez = FakeService(await open_bus(BLUEZ), {
                ADAPTER_PATH: controller(),
                GUEST: device("Guest", paired=False, connected=True),
                LAPTOP: device("Laptop", paired=False, connected=True),
            })
            outsider = await open_bus()
            bus = BluetoothBus(key_path=tmp_path / "id", writable=True)
            pairing = PairingSession(bus, lambda: None, writable=True)
            await bus.start(lambda: None, pairing)
            destination = bus._bus.unique_name

            async def agent_call(peer, member, signature, body):
                return await peer.call(Message(
                    destination=destination, path=AGENT_PATH, interface=AGENT, member=member,
                    signature=signature, body=body,
                ))

            try:
                await pairing.reset()
                await pairing.start()
                assert bluez.agent_path == AGENT_PATH
                assert ("/org/bluez", AGENT_MANAGER, "RegisterAgent", [AGENT_PATH, "DisplayYesNo"]) in bluez.calls
                changes = [(body[1], body[2].value) for _, interface, method, body in bluez.calls
                           if interface == PROPERTIES and method == "Set"]
                assert changes[-4:] == [("PairableTimeout", 120), ("DiscoverableTimeout", 120),
                                         ("Pairable", True), ("Discoverable", True)]
                malicious = await agent_call(outsider, "RequestConfirmation", "ou", [GUEST, 42])
                assert malicious.message_type == MessageType.ERROR
                forged_service = await agent_call(outsider, "AuthorizeService", "os", [GUEST, AUDIO])
                assert forged_service.message_type == MessageType.ERROR
                assert pairing.snapshot()["confirmation"] is None

                request = asyncio.create_task(agent_call(bluez.bus, "RequestConfirmation", "ou", [GUEST, 42]))
                await eventually(lambda: pairing.snapshot()["confirmation"] is not None)
                pending = pairing.snapshot()["confirmation"]
                assert pending["name"] == "Guest" and pending["passkey"] == 42
                rejected_second = await agent_call(bluez.bus, "RequestAuthorization", "o", [LAPTOP])
                assert rejected_second.message_type == MessageType.ERROR
                await pairing.confirm(pending["id"], True)
                assert (await asyncio.wait_for(request, 2)).message_type == MessageType.METHOD_RETURN
                assert (await agent_call(bluez.bus, "AuthorizeService", "os", [GUEST, HID])).message_type == MessageType.ERROR

                bluez.changed(GUEST, DEVICE, "Paired", Variant("b", True))
                await eventually(lambda: not bluez.objects[ADAPTER_PATH][ADAPTER]["Discoverable"].value)
                assert not bluez.objects[ADAPTER_PATH][ADAPTER]["Pairable"].value
                assert pairing.snapshot() == {"confirmation": None, "pairing_expires_at": None}
                audio = await agent_call(bluez.bus, "AuthorizeService", "os", [GUEST, AUDIO])
                assert audio.message_type == MessageType.METHOD_RETURN
                assert not bluez.objects[GUEST][DEVICE]["Trusted"].value
                after_completion = await agent_call(bluez.bus, "RequestAuthorization", "o", [LAPTOP])
                assert after_completion.message_type == MessageType.ERROR
            finally:
                await pairing.reset()
                await bus.close()

    asyncio.run(run())


def test_private_bus_failure_clears_pairable_and_replacement_controller(monkeypatch, tmp_path):
    async def run():
        async with private_bus(monkeypatch) as open_bus:
            old = FakeService(await open_bus(BLUEZ), {ADAPTER_PATH: controller()})
            old.fail_true = "Discoverable"
            bus = BluetoothBus(key_path=tmp_path / "id", writable=True)
            pairing = PairingSession(bus, lambda: None, writable=True)
            await bus.start(lambda: None, pairing)
            try:
                with pytest.raises(AgentError, match="controller_write_failed"):
                    await pairing.start()
                assert old.objects[ADAPTER_PATH][ADAPTER]["Pairable"].value is False
                assert old.objects[ADAPTER_PATH][ADAPTER]["Discoverable"].value is False
                assert pairing.snapshot()["pairing_expires_at"] is None
                assert bus._registered_owner is None

                await old.bus.release_name(BLUEZ)
                new = FakeService(await open_bus(BLUEZ), {
                    ADAPTER_PATH: controller(pairable=True, discoverable=True),
                })
                await eventually(lambda: new.objects[ADAPTER_PATH][ADAPTER]["Pairable"].value is False)
                await eventually(lambda: new.objects[ADAPTER_PATH][ADAPTER]["Discoverable"].value is False)
                assert bus._owners[BLUEZ] == new.bus.unique_name
                assert not any(call[2] == "RegisterAgent" for call in new.calls)
            finally:
                await pairing.reset()
                await bus.close()

    asyncio.run(run())


def test_private_bus_missing_controller_and_read_only_mode(monkeypatch, tmp_path):
    async def run():
        async with private_bus(monkeypatch) as open_bus:
            bus = BluetoothBus(key_path=tmp_path / "id")
            pairing = PairingSession(bus, lambda: None, writable=False)
            await bus.start(lambda: None, pairing)
            try:
                initial = await bus.snapshot()
                assert not initial["available"]
                assert initial["devices"] == initial["streams"] == []
                bluez = FakeService(await open_bus(BLUEZ), {ADAPTER_PATH: controller(pairable=True)})
                await eventually(lambda: bool(bus._objects[BLUEZ].get(ADAPTER_PATH)))
                await bus.set_pairing(False)
                with pytest.raises(AgentError, match="read_only"):
                    await bus.set_pairing(True)
                assert not any(call[2] in {"Set", "RegisterAgent"} for call in bluez.calls)
                assert (await bus.snapshot())["controller"]["pairable"]
            finally:
                await bus.close()

    asyncio.run(run())
