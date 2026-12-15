from __future__ import annotations

import asyncio
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Protocol
from uuid import uuid4

from .errors import AgentError


class PairingRejected(Exception):
    """The BlueZ request did not match operator authorization."""


class PairingBus(Protocol):
    async def set_pairing(self, enabled: bool, timeout: int = 120) -> None: ...


@dataclass
class Confirmation:
    id: str
    device_id: str
    name: str
    passkey: int | None
    outcome: asyncio.Future[bool]

    def snapshot(self) -> dict:
        return {"id": self.id, "device_id": self.device_id, "name": self.name, "passkey": self.passkey}


class PairingSession:
    """One bounded enrollment session with an explicit, single-device decision."""

    def __init__(
        self,
        bus: PairingBus,
        changed: Callable[[], None],
        *,
        writable: bool,
        seconds: int = 120,
        operation_timeout: float = 4,
    ):
        self.bus = bus
        self.changed = changed
        self.writable = writable
        self.seconds = seconds
        self.operation_timeout = operation_timeout
        self._lock = asyncio.Lock()
        self._deadline: float | None = None
        self._expires_at: datetime | None = None
        self._expiry_task: asyncio.Task | None = None
        self._pending: Confirmation | None = None
        self._accepted: tuple[str, int | None] | None = None
        self._recent_enrollment: tuple[str, float] | None = None

    def _active(self) -> bool:
        return self._deadline is not None and asyncio.get_running_loop().time() < self._deadline

    def snapshot(self) -> dict:
        expiry = self._expires_at if self._active() else None
        return {
            "pairing_expires_at": expiry.isoformat() if expiry else None,
            "confirmation": self._pending.snapshot() if expiry and self._pending is not None else None,
        }

    async def reset(self) -> None:
        if self.writable:
            async with self._lock:
                await self._close()

    async def _set_pairing(self, enabled: bool) -> None:
        try:
            async with asyncio.timeout(self.operation_timeout):
                await self.bus.set_pairing(enabled, self.seconds)
        except TimeoutError:
            raise AgentError("controller_timeout") from None

    async def start(self) -> None:
        if not self.writable:
            raise AgentError("read_only")
        async with self._lock:
            if self._active():
                raise AgentError("pairing_active")
            if self._deadline is not None:
                await self._close()
            self._recent_enrollment = None
            now = asyncio.get_running_loop().time()
            self._deadline = now + self.seconds
            self._expires_at = datetime.now(timezone.utc) + timedelta(seconds=self.seconds)
            self._expiry_task = asyncio.create_task(self._expire(self._deadline))
            try:
                await self._set_pairing(True)
            except (AgentError, asyncio.CancelledError):
                try:
                    await self._close()
                except AgentError:
                    # BlueZ's independent finite timeouts remain active.
                    pass
                raise
            self.changed()

    async def cancel(self) -> None:
        if not self.writable:
            raise AgentError("read_only")
        async with self._lock:
            await self._close()

    async def _expire(self, deadline: float) -> None:
        await asyncio.sleep(max(0, deadline - asyncio.get_running_loop().time()))
        async with self._lock:
            if self._deadline == deadline:
                try:
                    await self._close()
                except AgentError:
                    # BlueZ independently expires discoverable and pairable.
                    pass

    async def _close(self, enrolled_device: str | None = None) -> None:
        task, self._expiry_task = self._expiry_task, None
        if task is not None and task is not asyncio.current_task():
            task.cancel()
        self._deadline = None
        self._expires_at = None
        self._accepted = None
        # BlueZ can ask for profile authorization while the controller flags
        # are closing. Preserve the approved identity without granting trust.
        self._recent_enrollment = (
            (enrolled_device, asyncio.get_running_loop().time() + 15) if enrolled_device is not None else None
        )
        self._resolve_pending(False)
        self.changed()
        try:
            await self._set_pairing(False)
        except (AgentError, asyncio.CancelledError):
            self._recent_enrollment = None
            raise

    def _resolve_pending(self, accepted: bool) -> None:
        pending, self._pending = self._pending, None
        if pending and not pending.outcome.done():
            pending.outcome.set_result(accepted)

    async def request_confirmation(self, device_id: str, name: str, passkey: int | None = None) -> None:
        async with self._lock:
            if not self._active() or self._pending is not None:
                raise PairingRejected
            if self._accepted is not None:
                accepted_device, accepted_passkey = self._accepted
                if device_id == accepted_device and passkey in (None, accepted_passkey):
                    return
                raise PairingRejected
            outcome = asyncio.get_running_loop().create_future()
            self._pending = Confirmation(uuid4().hex, device_id, name, passkey, outcome)
            self.changed()
        if not await outcome:
            raise PairingRejected

    async def confirm(self, confirmation_id: str, accept: bool) -> None:
        if not self.writable:
            raise AgentError("read_only")
        async with self._lock:
            pending = self._pending
            if not self._active() or pending is None or pending.id != confirmation_id:
                raise AgentError("confirmation_expired")
            if accept:
                self._accepted = (pending.device_id, pending.passkey)
                self._resolve_pending(True)
                self.changed()
            else:
                await self._close()

    async def enrolled(self, device_id: str) -> None:
        async with self._lock:
            if self._deadline is None:
                return
            authorized = self._active() and self._accepted is not None and self._accepted[0] == device_id
            try:
                await self._close(device_id if authorized else None)
            except AgentError:
                return

    def may_authorize(self, device_id: str) -> bool:
        if self._active() and self._accepted is not None and device_id == self._accepted[0]:
            return True
        recent = self._recent_enrollment
        return bool(recent and recent[0] == device_id and asyncio.get_running_loop().time() < recent[1])

    async def cancel_request(self) -> None:
        """Handle BlueZ cancel/release without closing an unrelated idle agent."""
        async with self._lock:
            if self._deadline is not None:
                try:
                    await self._close()
                except AgentError:
                    pass
