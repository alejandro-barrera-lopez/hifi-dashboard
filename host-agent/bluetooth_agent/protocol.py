import json
import re
from dataclasses import dataclass

from .errors import AgentError

VERSION = 1
MAX_REQUEST = 4096
MAX_RESPONSE = 524288
_DEVICE_ID = re.compile(r"[A-Za-z0-9_-]{1,80}\Z")
_CONFIRMATION_ID = re.compile(r"[0-9a-f]{32}\Z")
_SIMPLE_OPS = frozenset({"state", "watch", "pair_start", "pair_cancel"})
_DEVICE_ACTIONS = frozenset({"connect", "disconnect", "trust", "untrust", "forget", "pause", "volume", "mute"})


@dataclass(frozen=True)
class Request:
    op: str
    device_id: str | None = None
    action: str | None = None
    level: int | None = None
    muted: bool | None = None
    confirmation_id: str | None = None
    accept: bool | None = None


def _unique_pairs(pairs: list[tuple]) -> dict:
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError
    return result


def _invalid_constant(_: str) -> None:
    raise ValueError


def parse_request(raw: bytes) -> Request:
    if len(raw) > MAX_REQUEST:
        raise AgentError("request_too_large")
    if not raw.endswith(b"\n"):
        raise AgentError("invalid_request")
    try:
        request = json.loads(raw.decode("utf-8"), object_pairs_hook=_unique_pairs, parse_constant=_invalid_constant)
    except (UnicodeError, ValueError, RecursionError):
        raise AgentError("invalid_request") from None
    if not isinstance(request, dict):
        raise AgentError("invalid_request")
    version = request.get("version")
    if type(version) is not int or version != VERSION:
        raise AgentError("unsupported_version")
    op = request.get("op")
    if not isinstance(op, str):
        raise AgentError("invalid_request")
    fields = request.keys() - {"version", "op"}
    if op in _SIMPLE_OPS and not fields:
        return Request(op)
    if op == "pair_confirm" and fields == {"confirmation_id", "accept"}:
        confirmation, accept = request["confirmation_id"], request["accept"]
        if isinstance(confirmation, str) and _CONFIRMATION_ID.fullmatch(confirmation) and type(accept) is bool:
            return Request(op, confirmation_id=confirmation, accept=accept)
    if op == "device_action":
        action, device_id = request.get("action"), request.get("device_id")
        if not isinstance(device_id, str) or not _DEVICE_ID.fullmatch(device_id):
            raise AgentError("invalid_request")
        if not isinstance(action, str) or action not in _DEVICE_ACTIONS:
            raise AgentError("invalid_request")
        common = {"action", "device_id"}
        if action == "volume" and fields == common | {"level"}:
            level = request["level"]
            if type(level) is int and 0 <= level <= 100:
                return Request(op, device_id, action, level=level)
        elif action == "mute" and fields == common | {"muted"}:
            muted = request["muted"]
            if type(muted) is bool:
                return Request(op, device_id, action, muted=muted)
        elif action not in {"volume", "mute"} and fields == common:
            return Request(op, device_id, action)
    raise AgentError("invalid_request")


def response(*, result: dict | None = None, error: str | None = None) -> bytes:
    body = {"version": VERSION, "ok": error is None}
    if error is None:
        body["result"] = result
    else:
        body["error"] = error
    data = json.dumps(body, separators=(",", ":"), ensure_ascii=True, allow_nan=False).encode("ascii") + b"\n"
    if len(data) > MAX_RESPONSE:
        raise AgentError("response_too_large")
    return data
