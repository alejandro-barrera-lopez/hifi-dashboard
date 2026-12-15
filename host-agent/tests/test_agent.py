import asyncio
import json
import os
import socket
import stat
from contextlib import asynccontextmanager

import pytest

from bluetooth_agent.errors import AgentError
from bluetooth_agent.pairing import PairingRejected
from bluetooth_agent.protocol import MAX_REQUEST
from bluetooth_agent.server import Agent, listen


def request(op, **fields):
    return json.dumps({"version": 1, "op": op, **fields}).encode() + b"\n"


class FakeBus:
    def __init__(self):
        self.open = False
        self.available = True
        self.calls = []
        self.devices = [
            {"id": "test-phone", "name": "Teléfono", "connected": True, "trusted": True, "paired": True},
            {"id": "test-laptop", "name": "Portátil", "connected": True, "trusted": False, "paired": True},
        ]
        self.streams = [
            {"id": "pcm-phone", "device_id": "test-phone", "transport_active": True, "audio_flowing": None,
             "codec": "SBC", "sample_rate_hz": 48000, "channels": 2, "format": "S16_LE", "level": 45, "muted": False},
            {"id": "pcm-laptop", "device_id": "test-laptop", "transport_active": False, "audio_flowing": None,
             "codec": "AAC", "sample_rate_hz": 44100, "channels": 2, "format": "S16_LE", "level": 62, "muted": False},
        ]

    async def start(self, on_change, pairing):
        self.notify = on_change

    async def set_pairing(self, enabled, timeout):
        self.calls.append(("pairing", enabled, timeout))
        if not self.available:
            raise AgentError("controller_unavailable")
        self.open = enabled
        self.notify()

    async def snapshot(self):
        return {
            "available": self.available,
            "controller": {"available": self.available, "powered": self.available,
                           "pairable": self.open, "discoverable": self.open},
            "devices": self.devices if self.available else [],
            "streams": self.streams if self.available else [],
            "services": [{"name": "bluetooth.service", "status": "active" if self.available else "inactive"}],
        }

    async def device_action(self, device_id, action, *, level=None, muted=None):
        stream = next((item for item in self.streams if item["device_id"] == device_id), None)
        if stream is None:
            raise AgentError("device_unavailable")
        self.calls.append((device_id, action, level, muted))
        if action == "volume":
            stream["level"] = level
        if action == "mute":
            stream["muted"] = muted
        self.notify()

    async def close(self):
        pass


@asynccontextmanager
async def running(path, bus, *, writable=True, peer_uid=None):
    agent = Agent(bus, writable=writable, peer_uid=os.geteuid() if peer_uid is None else peer_uid)
    async with listen(path, agent) as server:
        await agent.start()
        await server.start_serving()
        try:
            yield agent
        finally:
            server.close()
            await agent.close()


async def rpc(path, body):
    async with asyncio.timeout(1):
        reader, writer = await asyncio.open_unix_connection(path)
        try:
            writer.write(body)
            await writer.drain()
            return json.loads(await reader.readline())
        finally:
            writer.close()
            await writer.wait_closed()


def test_version_and_size_validation(tmp_path):
    async def exercise():
        path = tmp_path / "test.sock"
        bus = FakeBus()
        async with running(path, bus):
            invalid = {
                b"[]\n": "invalid_request",
                b"{\n": "invalid_request",
                b"\xff\n": "invalid_request",
                b'{"version":true,"op":"state"}\n': "unsupported_version",
                b'{"version":2,"op":"state"}\n': "unsupported_version",
                b'{"version":1,"op":"state","op":"pair_start"}\n': "invalid_request",
                b'{"version":1,"op":"state","uid":101000}\n': "invalid_request",
                b'{"version":1,"op":"state","x":NaN}\n': "invalid_request",
                b"x" * MAX_REQUEST + b"\n": "request_too_large",
                request("pair_confirm", confirmation_id="../../other", accept=True): "invalid_request",
                request("device_action", device_id="test-phone", action="volume", level=True): "invalid_request",
                request("device_action", device_id="test-phone", action="volume", level=101): "invalid_request",
                request("device_action", device_id="test-phone", action="delete"): "invalid_request",
                request("device_action", device_id="test-phone", action="pause", muted=True): "invalid_request",
                request("device_action", device_id="/org/bluez/hci0", action="forget"): "invalid_request",
            }
            for body, error in invalid.items():
                answer = await rpc(path, body)
                assert answer == {"version": 1, "ok": False, "error": error}
            assert bus.calls == [("pairing", False, 120)]
    asyncio.run(exercise())


def test_kernel_identity_and_read_only_mode(tmp_path):
    async def exercise():
        path = tmp_path / "control.sock"
        bus = FakeBus()
        async with running(path, bus, writable=False, peer_uid=os.geteuid() + 1):
            result = await rpc(path, request("state"))
            assert result["error"] == "unauthorized_peer"
        assert not path.exists()
        async with running(path, bus, writable=False):
            assert stat.S_IMODE(path.stat().st_mode) == 0o660
            assert (await rpc(path, request("state")))["result"]["writable"] is False
            assert (await rpc(path, request("pair_start")))["error"] == "read_only"
        assert not bus.calls
    asyncio.run(exercise())


def test_socket_refuses_replacement(tmp_path):
    async def exercise():
        path = tmp_path / "control.sock"
        agent = Agent(FakeBus(), writable=False, peer_uid=os.geteuid())
        path.write_text("existing")
        with pytest.raises(OSError):
            async with listen(path, agent):
                pytest.fail("overwrote a regular file")
        assert path.read_text() == "existing"
        path.unlink()
        with socket.socket(socket.AF_UNIX) as orphan:
            orphan.bind(os.fspath(path))
        async with running(path, FakeBus(), writable=False):
            with pytest.raises(OSError):
                async with listen(path, agent):
                    pytest.fail("overwrote a listening socket")
            assert (await rpc(path, request("state")))["ok"]
        assert not path.exists()
    asyncio.run(exercise())


def test_controller_unavailable_keeps_read_only_telemetry(tmp_path):
    async def exercise():
        path = tmp_path / "control.sock"
        bus = FakeBus()
        bus.available = False
        async with running(path, bus):
            state = (await rpc(path, request("state")))["result"]
            assert state["available"] is state["writable"] is False
            assert not state["devices"]
            assert (await rpc(path, request("pair_start")))["error"] == "controller_unavailable"
    asyncio.run(exercise())


def test_pairing_confirmation_enrollment_and_concurrency(tmp_path):
    async def exercise():
        path = tmp_path / "control.sock"
        bus = FakeBus()
        async with running(path, bus) as agent:
            with pytest.raises(PairingRejected):
                await agent.pairing.request_confirmation("unexpected", "Nearby")
            results = await asyncio.gather(rpc(path, request("pair_start")), rpc(path, request("pair_start")))
            assert {result.get("error") for result in results} == {None, "pairing_active"}
            request_auth = asyncio.create_task(agent.pairing.request_confirmation("new-phone", "Invitado", 123456))
            await asyncio.sleep(0)
            state = (await rpc(path, request("state")))["result"]
            confirmation = state["confirmation"]
            assert state["controller"]["pairable"] and state["pairing_expires_at"]
            assert confirmation["device_id"] == "new-phone" and confirmation["passkey"] == 123456
            with pytest.raises(PairingRejected):
                await agent.pairing.request_confirmation("unexpected", "Nearby")
            assert (await rpc(path, request("pair_confirm", confirmation_id="a" * 32, accept=True)))["error"] == "confirmation_expired"
            approved = await rpc(path, request("pair_confirm", confirmation_id=confirmation["id"], accept=True))
            assert approved["ok"] and approved["result"]["confirmation"] is None
            await asyncio.wait_for(request_auth, timeout=1)
            assert agent.pairing.may_authorize("new-phone")
            assert not agent.pairing.may_authorize("unexpected")
            with pytest.raises(PairingRejected):
                await agent.pairing.request_confirmation("new-phone", "Invitado", 123457)

            set_pairing = bus.set_pairing

            async def close_during_authorization(enabled, timeout):
                if not enabled:
                    assert agent.pairing.snapshot()["pairing_expires_at"] is None
                    assert agent.pairing.may_authorize("new-phone")
                    assert not agent.pairing.may_authorize("unexpected")
                await set_pairing(enabled, timeout)

            bus.set_pairing = close_during_authorization
            await agent.pairing.enrolled("new-phone")
            bus.set_pairing = set_pairing
            enrolled = (await rpc(path, request("state")))["result"]
            assert not enrolled["controller"]["pairable"] and enrolled["pairing_expires_at"] is None
            assert agent.pairing.may_authorize("new-phone")
            with pytest.raises(PairingRejected):
                await agent.pairing.request_confirmation("unexpected", "Nearby")
            assert bus.calls[:3] == [("pairing", False, 120), ("pairing", True, 120), ("pairing", False, 120)]
    asyncio.run(exercise())


def test_cancel_expiry_and_restart_close_pairing(tmp_path):
    async def exercise():
        path = tmp_path / "control.sock"
        bus = FakeBus()
        async with running(path, bus) as agent:
            assert (await rpc(path, request("pair_start")))["ok"]
            pending = asyncio.create_task(agent.pairing.request_confirmation("guest", "Invitado"))
            await asyncio.sleep(0)
            result = await rpc(path, request("pair_cancel"))
            assert result["ok"] and not result["result"]["controller"]["pairable"]
            with pytest.raises(PairingRejected):
                await asyncio.wait_for(pending, timeout=1)

            agent.pairing.seconds = 0.02
            assert (await rpc(path, request("pair_start")))["ok"]
            await asyncio.sleep(0.06)
            assert not bus.open
            assert agent.pairing.snapshot()["pairing_expires_at"] is None

            agent.pairing.seconds = 120
            state = (await rpc(path, request("pair_start")))["result"]
            assert bus.open
        assert not bus.open

        # A previous process may have died before issuing its disable call.
        bus.open = True
        async with running(path, bus):
            restarted = (await rpc(path, request("state")))["result"]
            assert restarted["epoch"] != state["epoch"]
            assert restarted["pairing_expires_at"] is None and not restarted["controller"]["pairable"]
    asyncio.run(exercise())


def test_watch_updates_and_isolates_device_controls(tmp_path):
    async def exercise():
        path = tmp_path / "control.sock"
        bus = FakeBus()
        async with running(path, bus):
            reader, writer = await asyncio.open_unix_connection(path)
            try:
                writer.write(request("watch"))
                await writer.drain()
                initial = json.loads(await asyncio.wait_for(reader.readline(), timeout=1))["result"]
                assert all(device["connected"] for device in initial["devices"])
                assert initial["streams"][0]["audio_flowing"] is None
                assert not initial["streams"][1]["transport_active"]

                bus.streams[1]["transport_active"] = True
                bus.notify()
                both = json.loads(await asyncio.wait_for(reader.readline(), timeout=1))["result"]
                assert all(stream["transport_active"] for stream in both["streams"])

                volume = await rpc(path, request("device_action", device_id="test-phone", action="volume", level=80))
                mute = await rpc(path, request("device_action", device_id="test-laptop", action="mute", muted=True))
                assert volume["ok"] and mute["ok"]
                latest = json.loads(await asyncio.wait_for(reader.readline(), timeout=1))["result"]
                assert latest["epoch"] == initial["epoch"]
                assert latest["revision"] > both["revision"]
                assert [(stream["level"], stream["muted"]) for stream in latest["streams"]] == [(80, False), (62, True)]
                assert (await rpc(path, request("device_action", device_id="missing", action="connect")))["error"] == "device_unavailable"
            finally:
                writer.close()
                await writer.wait_closed()
    asyncio.run(exercise())
