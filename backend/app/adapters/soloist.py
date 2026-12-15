import asyncio
import json
import re
from collections.abc import Mapping
from time import time

from websockets.asyncio.client import connect
from websockets.exceptions import WebSocketException

from app.config import Settings
from app.errors import ActionError
from app.models import PlayerAction, PlayerActionName, Source, Track

from .commands import AdapterUnavailable, run_command
from .metadata import finite_number, nonnegative_int, safe_tag, volume_percent


_EVENT_TYPES = frozenset({
    "auth_state", "playback_state", "playback_changed", "track_changed", "device_changed",
    "volume_changed", "options_changed",
})
_ARTWORK_URL = re.compile(r"https://i\.scdn\.co/image/[a-f0-9]{40,64}")
_COVER_SIZES = {
    "small": 64, "medium": 300, "default": 300, "large": 640, "xlarge": 1280, "extra_large": 1280,
}


def _mapping(value: object) -> Mapping:
    return value if isinstance(value, dict) else {}


def _name(entity: object) -> str | None:
    decorations = _mapping(_mapping(entity).get("decorations"))
    return safe_tag(_mapping(decorations.get("identity")).get("name"))


def _artwork(decorations: Mapping) -> str | None:
    covers = _mapping(decorations.get("visual_identity")).get("cover")
    candidates = []
    for candidate in covers if isinstance(covers, list) else ():
        cover = _mapping(candidate)
        url = cover.get("url")
        if not isinstance(url, str) or not _ARTWORK_URL.fullmatch(url):
            continue
        width, height = nonnegative_int(cover.get("width")), nonnegative_int(cover.get("height"))
        size = cover.get("size")
        rank = min(width, height) if width and height else _COVER_SIZES.get(size.lower(), 0) if isinstance(size, str) else 0
        candidates.append((rank, url))
    return max(candidates, key=lambda candidate: candidate[0])[1] if candidates else None


def _track(item: Mapping) -> Track | None:
    title = _name(item)
    if title is None:
        return None
    decorations = _mapping(item.get("decorations"))
    creators = decorations.get("creators")
    artists = (
        [name for creator in creators if (name := _name(_mapping(creator).get("entity")))]
        if isinstance(creators, list)
        else []
    )
    return Track(
        title=title,
        artists=artists,
        album=_name(_mapping(decorations.get("parent")).get("entity")),
        artwork=_artwork(decorations),
        duration_ms=nonnegative_int(_mapping(decorations.get("playback")).get("duration_ms")),
    )


def _position(position: Mapping, playing: bool, duration_ms: int | None, now_ms: int) -> int | None:
    result = nonnegative_int(position.get("position_ms"))
    if result is None:
        return None
    timestamp = nonnegative_int(position.get("timestamp_ms"))
    speed = finite_number(position.get("speed"))
    if playing and timestamp and speed is not None and 0 < speed <= 4:
        result += int(max(now_ms - timestamp, 0) * speed)
    return min(result, duration_ms) if duration_ms is not None else result


def parse_soloist(value: object, *, now_ms: int | None = None, controls: bool = False) -> Source:
    raw = _mapping(value)
    status = raw.get("status")
    active = raw.get("is_active") is True
    playing = active and status == "playing"
    track = _track(_mapping(raw.get("item")))
    options = _mapping(raw.get("options"))
    offered = _mapping(raw.get("available_actions"))
    shuffle = options.get("shuffle")
    repeat = options.get("repeat")
    volume = volume_percent(raw.get("volume"))
    actions: list[PlayerActionName] = []
    if controls:
        if status == "paused" and track is not None and "play" in offered:
            actions.append("play")
        if playing:
            for name, capability in (("pause", "pause"), ("next", "skip_next"), ("previous", "skip_prev")):
                if capability in offered:
                    actions.append(name)
            if track and track.duration_ms and "seek" in offered:
                actions.append("seek")
        if active and volume is not None:
            # set_volume is a device control; available_actions describes playback restrictions.
            actions.append("volume")
        if active and type(shuffle) is bool and "shuffle" in offered:
            actions.append("shuffle")
        if active and repeat in ("off", "context", "track") and "set_repeat" in offered:
            actions.append("repeat")
    return Source(
        id="spotify",
        status="playing" if playing else "paused" if status == "paused" else "idle",
        active=active and status in ("playing", "paused"),
        track=track,
        position_ms=_position(
            _mapping(raw.get("position")), playing, track.duration_ms if track else None,
            int(time() * 1000) if now_ms is None else now_ms,
        ),
        volume=volume,
        capabilities=actions,
        shuffle=shuffle if type(shuffle) is bool else None,
        repeat=repeat if repeat in ("off", "context", "track") else None,
    )


async def read_soloist(settings: Settings) -> Source:
    try:
        output = await run_command(settings.soloist_path, "ctl", "now", "--json", timeout=settings.timeout_seconds)
        data = json.loads(output)
        if not isinstance(data, dict):
            raise AdapterUnavailable
        return parse_soloist(data, controls=settings.live_controls)
    except (AdapterUnavailable, ValueError, RecursionError):
        return Source(id="spotify", status="unavailable")


def soloist_messages(source: Source, action: PlayerAction) -> list[dict]:
    if action.action not in source.capabilities:
        raise ActionError("source_action_unavailable")
    name, value = action.action, action.value
    if name == "seek":
        duration = source.track.duration_ms if source.track else None
        if type(value) is not int or duration is None or value >= duration:
            raise ActionError("seek_out_of_range", 422)
        return [{"command": "seek", "position_ms": value}]
    if name == "volume":
        return [{"command": "set_volume", "volume": value}]
    if name == "shuffle":
        return [{"command": "set_shuffle", "enabled": value}]
    if name == "repeat":
        if source.repeat == value:
            return []
        messages = []
        if source.repeat in ("track", "context"):
            messages.append({"command": f"set_repeat_{source.repeat}", "enabled": False})
        if value in ("track", "context"):
            messages.append({"command": f"set_repeat_{value}", "enabled": True})
        return messages
    command = {"play": "play", "pause": "pause", "next": "skip_next", "previous": "skip_prev"}.get(name)
    if command is None:
        raise ActionError("source_action_unavailable")
    return [{"command": command}]


async def control_soloist(settings: Settings, action: PlayerAction) -> None:
    source = await read_soloist(settings)
    messages = soloist_messages(source, action)
    if not messages:
        return
    try:
        async with asyncio.timeout(settings.timeout_seconds * 2):
            async with connect(
                settings.soloist_ws_url, open_timeout=settings.timeout_seconds,
                close_timeout=settings.timeout_seconds, max_size=512 * 1024, proxy=None,
            ) as socket:
                for message in messages:
                    await socket.send(json.dumps({"type": "command", **message}))
                    # The acknowledgement confirms dispatch. The state collector
                    # reports the subsequent read, never optimistic playback.
                    while True:
                        event = _mapping(json.loads(await socket.recv()))
                        if event.get("type") == "error":
                            raise AdapterUnavailable
                        if event.get("type") == "command_result" and event.get("command") == message["command"]:
                            break
    except (AdapterUnavailable, OSError, TimeoutError, ValueError, RecursionError, WebSocketException):
        raise ActionError("player_command_failed", 503) from None


async def watch_soloist(settings: Settings, wake: asyncio.Event) -> None:
    delay = 1
    while True:
        try:
            async with connect(
                settings.soloist_ws_url,
                open_timeout=settings.timeout_seconds,
                close_timeout=settings.timeout_seconds,
                max_size=512 * 1024,
                proxy=None,
            ) as socket:
                wake.set()
                async for message in socket:
                    delay = 1
                    try:
                        event_type = _mapping(json.loads(message)).get("type")
                    except (ValueError, RecursionError):
                        continue
                    if isinstance(event_type, str) and event_type in _EVENT_TYPES:
                        wake.set()
        except (OSError, TimeoutError, ValueError, WebSocketException):
            pass
        await asyncio.sleep(delay)
        delay = min(delay * 2, 30)
