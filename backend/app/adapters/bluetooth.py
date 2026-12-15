"""Client for the narrow host Bluetooth protocol over a configured Unix socket."""

import asyncio
import json
from contextlib import asynccontextmanager
from pathlib import Path
from typing import AsyncIterator

from app.errors import ActionError
from app.models import Bluetooth, DeviceAction, PairingAction

_MAX_RESPONSE_BYTES = 512 * 1024
_WATCH_TIMEOUT_SECONDS = 40
_AGENT_ERRORS = {
    "read_only": ("bluetooth_read_only", 403),
    "controller_unavailable": ("bluetooth_unavailable", 503),
    "device_not_found": ("device_not_found", 404),
    "pairing_active": ("pairing_active", 409),
    "pairing_closed": ("pairing_closed", 409),
    "confirmation_not_found": ("confirmation_not_found", 409),
    "unsupported": ("bluetooth_action_unavailable", 409),
}


class ProtocolError(Exception):
    """The host did not return a valid protocol response."""


class BluetoothAdapter:
    def __init__(self, path: Path, timeout: float):
        self.path = path
        self.timeout = timeout
        self.state = Bluetooth()
        self._epoch: str | None = None
        self._revision = -1

    @asynccontextmanager
    async def _connection(self, op: str, **parameters) -> AsyncIterator[asyncio.StreamReader]:
        writer = None
        try:
            async with asyncio.timeout(self.timeout):
                reader, writer = await asyncio.open_unix_connection(
                    str(self.path), limit=_MAX_RESPONSE_BYTES,
                )
                frame = json.dumps({"version": 1, "op": op, **parameters}, separators=(",", ":"))
                writer.write(frame.encode() + b"\n")
                await writer.drain()
            yield reader
        finally:
            if writer is not None:
                # The local transport needs no response or shutdown handshake.
                writer.close()

    async def _receive(self, reader: asyncio.StreamReader, timeout: float) -> dict:
        async with asyncio.timeout(timeout):
            frame = await reader.readuntil(b"\n")
        if len(frame) > _MAX_RESPONSE_BYTES:
            raise ProtocolError
        envelope = json.loads(frame)
        if not isinstance(envelope, dict) or type(envelope.get("version")) is not int or envelope["version"] != 1:
            raise ProtocolError
        if envelope.get("ok") is False:
            raw = envelope.get("error")
            code, status = _AGENT_ERRORS.get(raw if isinstance(raw, str) else "", ("bluetooth_action_failed", 503))
            raise ActionError(code, status)
        result = envelope.get("result")
        if envelope.get("ok") is not True or not isinstance(result, dict):
            raise ProtocolError
        return result

    def _accept(self, result: dict, *, from_watch: bool) -> None:
        epoch, revision = result.get("epoch"), result.get("revision")
        if not isinstance(epoch, str) or not epoch or len(epoch) > 64 or type(revision) is not int or revision < 0:
            raise ProtocolError
        if epoch == self._epoch and revision < self._revision:
            return
        if not from_watch and self._epoch is not None and epoch != self._epoch:
            # Await the watch's new handshake before accepting another epoch.
            return
        state = Bluetooth.model_validate(result)
        # Both endpoints are internal, but a legacy agent may attach unsupported
        # service details. Keep host paths or command output out of API snapshots.
        state.services = [service.model_copy(update={"detail": None}) for service in state.services]
        state.stale = False
        self.state = state
        self._epoch, self._revision = epoch, revision

    async def watch(self, wake: asyncio.Event) -> None:
        backoff = 1.0
        while True:
            try:
                async with self._connection("watch") as reader:
                    self._accept(await self._receive(reader, self.timeout), from_watch=True)
                    wake.set()
                    backoff = 1.0
                    while True:
                        previous = self.state
                        self._accept(await self._receive(reader, _WATCH_TIMEOUT_SECONDS), from_watch=True)
                        if self.state != previous:
                            wake.set()
            except (OSError, EOFError, ValueError, RecursionError, asyncio.LimitOverrunError, ProtocolError, ActionError):
                if self.state != Bluetooth(stale=self._epoch is not None):
                    self.state = Bluetooth(stale=self._epoch is not None)
                    wake.set()
                await asyncio.sleep(backoff)
                backoff = min(backoff * 2, 15.0)

    async def _write(self, op: str, **parameters) -> None:
        try:
            async with asyncio.timeout(self.timeout):
                async with self._connection(op, **parameters) as reader:
                    self._accept(await self._receive(reader, self.timeout), from_watch=False)
        except (OSError, EOFError, ValueError, RecursionError, asyncio.LimitOverrunError, ProtocolError):
            raise ActionError("bluetooth_unavailable", 503) from None

    async def pairing_action(self, request: PairingAction) -> None:
        if request.action in ("simulate", "simulate_request"):
            raise ActionError("demo_only_action")
        fields = request.model_dump(exclude={"action"}, exclude_none=True)
        await self._write(f"pair_{request.action}", **fields)

    async def device_action(self, device_id: str, request: DeviceAction) -> None:
        if request.action in ("simulate_play", "simulate_stop"):
            raise ActionError("demo_only_action")
        fields = request.model_dump(exclude_none=True)
        await self._write("device_action", device_id=device_id, **fields)
