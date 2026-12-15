from __future__ import annotations

import asyncio
import fcntl
import logging
import os
import socket
import stat
import struct
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager, suppress
from pathlib import Path
from typing import Protocol
from uuid import uuid4

from .errors import AgentError
from .pairing import PairingBus, PairingSession
from .protocol import MAX_REQUEST, Request, parse_request, response

logger = logging.getLogger(__name__)
_CREDENTIALS = struct.Struct("3i")
_WATCH_LIMIT = 8
_CONNECTION_LIMIT = 24
_WATCH_HEARTBEAT = 30
_IO_TIMEOUT = 4


class Bus(PairingBus, Protocol):
    async def start(self, on_change: Callable[[], None], pairing: PairingSession) -> None: ...

    async def snapshot(self) -> dict: ...

    async def device_action(
        self, device_id: str, action: str, *, level: int | None = None, muted: bool | None = None,
    ) -> None: ...

    async def close(self) -> None: ...


def _empty_snapshot() -> dict:
    return {
        "available": False,
        "controller": {"available": False, "powered": False, "discoverable": False, "pairable": False},
        "devices": [],
        "streams": [],
        "services": [],
    }


class Agent:
    def __init__(self, bus: Bus, *, writable: bool, peer_uid: int):
        self.bus = bus
        self.writable = writable
        self.peer_uid = peer_uid
        self.watchers: set[asyncio.Event] = set()
        self.connections: set[asyncio.Task] = set()
        self.pairing = PairingSession(bus, self.changed, writable=writable)
        self._snapshot_lock = asyncio.Lock()
        self._device_lock = asyncio.Lock()
        self._epoch = uuid4().hex
        self._revision = 0
        self._started = False
        self._ready = False

    async def start(self) -> None:
        await self.bus.start(self.changed, self.pairing)
        self._started = True
        try:
            await self.pairing.reset()
        except AgentError:
            logger.warning("Initial Bluetooth pairability could not be reset")
        self._ready = True

    async def close(self) -> None:
        self._ready = False
        for connection in tuple(self.connections):
            connection.cancel()
        await asyncio.gather(*self.connections, return_exceptions=True)
        try:
            if self._started:
                await self.pairing.reset()
        except AgentError:
            logger.warning("Bluetooth pairability could not be reset during shutdown")
        finally:
            await self.bus.close()

    def changed(self) -> None:
        for watcher in self.watchers:
            watcher.set()

    async def snapshot(self) -> dict:
        async with self._snapshot_lock:
            try:
                async with asyncio.timeout(_IO_TIMEOUT):
                    state = await self.bus.snapshot()
            except (AgentError, TimeoutError):
                state = _empty_snapshot()
            self._revision += 1
            controller = state.get("controller", {})
            return {
                **state,
                **self.pairing.snapshot(),
                "writable": self.writable and bool(controller.get("powered"))
                and bool(state.get("writable", state.get("available", False))),
                "epoch": self._epoch,
                "revision": self._revision,
            }

    async def _dispatch(self, message: Request) -> dict:
        if message.op == "state":
            return await self.snapshot()
        if not self.writable:
            raise AgentError("read_only")
        if message.op == "pair_start":
            await self.pairing.start()
        elif message.op == "pair_cancel":
            await self.pairing.cancel()
        elif message.op == "pair_confirm":
            assert message.confirmation_id is not None and message.accept is not None
            await self.pairing.confirm(message.confirmation_id, message.accept)
        elif message.op == "device_action":
            assert message.device_id is not None and message.action is not None
            try:
                async with asyncio.timeout(_IO_TIMEOUT):
                    async with self._device_lock:
                        await self.bus.device_action(
                            message.device_id, message.action, level=message.level, muted=message.muted,
                        )
            except TimeoutError:
                raise AgentError("device_timeout") from None
        else:
            raise AgentError("invalid_request")
        self.changed()
        return await self.snapshot()

    def accept(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        if not self._ready or len(self.connections) >= _CONNECTION_LIMIT:
            writer.close()
            return
        task = asyncio.create_task(self._connection(reader, writer))
        self.connections.add(task)
        task.add_done_callback(self.connections.discard)

    def authorized(self, writer: asyncio.StreamWriter) -> bool:
        transport = writer.get_extra_info("socket")
        if transport is None:
            return False
        try:
            raw = transport.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, _CREDENTIALS.size)
            pid, uid, _gid = _CREDENTIALS.unpack(raw)
        except (OSError, struct.error):
            return False
        return pid > 0 and uid == self.peer_uid

    async def _connection(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        try:
            if not self.authorized(writer):
                raise AgentError("unauthorized_peer")
            try:
                async with asyncio.timeout(_IO_TIMEOUT):
                    raw = await reader.readuntil(b"\n")
            except asyncio.LimitOverrunError:
                raise AgentError("request_too_large") from None
            except asyncio.IncompleteReadError:
                raise AgentError("invalid_request") from None
            except TimeoutError:
                raise AgentError("request_timeout") from None
            message = parse_request(raw)
            if message.op == "watch":
                await self._watch(reader, writer)
            else:
                await _send(writer, response(result=await self._dispatch(message)))
        except AgentError as error:
            with suppress(ConnectionError, TimeoutError):
                await _send(writer, response(error=error.code))
        except (ConnectionError, TimeoutError):
            pass
        except Exception:
            # Raw BlueZ/BlueALSA errors may contain private device identifiers.
            with suppress(ConnectionError, TimeoutError):
                await _send(writer, response(error="internal_error"))
        finally:
            writer.close()
            with suppress(ConnectionError, TimeoutError):
                async with asyncio.timeout(_IO_TIMEOUT):
                    await writer.wait_closed()

    async def _watch(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        if len(self.watchers) >= _WATCH_LIMIT:
            raise AgentError("watch_limit")
        changed = asyncio.Event()
        self.watchers.add(changed)
        disconnected = asyncio.create_task(reader.read(1))
        try:
            while not disconnected.done():
                changed.clear()
                await _send(writer, response(result=await self.snapshot()))
                update = asyncio.create_task(changed.wait())
                try:
                    done, _ = await asyncio.wait(
                        (update, disconnected), timeout=_WATCH_HEARTBEAT,
                        return_when=asyncio.FIRST_COMPLETED,
                    )
                finally:
                    update.cancel()
                    await asyncio.gather(update, return_exceptions=True)
                if disconnected in done:
                    break
                if update in done:
                    await asyncio.sleep(0.2)
        finally:
            self.watchers.discard(changed)
            disconnected.cancel()
            await asyncio.gather(disconnected, return_exceptions=True)


async def _send(writer: asyncio.StreamWriter, message: bytes) -> None:
    writer.write(message)
    async with asyncio.timeout(_IO_TIMEOUT):
        await writer.drain()


def _remove_stale_socket(path: Path) -> None:
    try:
        info = path.lstat()
    except FileNotFoundError:
        return
    if not stat.S_ISSOCK(info.st_mode) or info.st_uid != os.geteuid():
        raise OSError("the socket path is not a socket owned by the service user")
    with socket.socket(socket.AF_UNIX) as probe:
        probe.settimeout(0.2)
        try:
            probe.connect(os.fspath(path))
        except ConnectionRefusedError:
            path.unlink()
        else:
            raise OSError("the socket already has an active listener")


@asynccontextmanager
async def listen(path: Path, agent: Agent) -> AsyncIterator[asyncio.Server]:
    # The backend's mapped GID gets traversal but cannot replace the endpoint.
    info = path.parent.lstat()
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.geteuid() or info.st_mode & 0o027:
        raise OSError("the socket parent must be an agent-owned directory with mode 0750 or stricter")
    lock_path = path.with_name(f".{path.name}.lock")
    lock = os.open(lock_path, os.O_CREAT | os.O_CLOEXEC | os.O_NOFOLLOW | os.O_RDWR, 0o600)
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        _remove_stale_socket(path)
        listener = socket.socket(socket.AF_UNIX)
        try:
            listener.bind(os.fspath(path))
            created = path.lstat()
            try:
                os.chmod(path, 0o660)
                server = await asyncio.start_unix_server(
                    agent.accept, sock=listener, limit=MAX_REQUEST, start_serving=False,
                )
                try:
                    yield server
                finally:
                    server.close()
                    await server.wait_closed()
            finally:
                with suppress(FileNotFoundError):
                    current = path.lstat()
                    if (current.st_dev, current.st_ino) == (created.st_dev, created.st_ino):
                        path.unlink()
        finally:
            listener.close()
    finally:
        os.close(lock)
