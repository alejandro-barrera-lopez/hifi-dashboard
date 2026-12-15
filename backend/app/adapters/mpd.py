import asyncio
import re
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from app.config import Settings
from app.errors import ActionError
from app.models import AudioFormat, PlayerAction, PlayerActionName, Source, SourceStatus, Track

from .commands import AdapterUnavailable
from .metadata import finite_number, nonnegative_int, safe_tag, volume_percent


_AUDIO_RE = re.compile(r"([0-9]{1,6}):([0-9]{1,2}|f):([0-9]{1,2})")
_STATUS: dict[str, SourceStatus] = {"play": "playing", "pause": "paused", "stop": "idle"}
_STATUS_FIELDS = frozenset({"state", "songid", "elapsed", "duration", "volume", "audio", "bitrate", "playlistlength"})
_SONG_FIELDS = frozenset({"id", "title", "artist", "album", "duration", "time"})


def _fields(lines: list[str], allowed: frozenset[str]) -> dict[str, list[str]]:
    result: dict[str, list[str]] = {}
    for line in lines:
        name, delimiter, value = line.partition(": ")
        key = name.lower()
        if delimiter and key in allowed:
            result.setdefault(key, []).append(value)
    return result


def _first(fields: dict[str, list[str]], key: str) -> str:
    values = fields.get(key)
    return values[0] if values else ""


def _milliseconds(value: str) -> int | None:
    seconds = finite_number(value)
    return nonnegative_int(seconds * 1000) if seconds is not None else None


def _track(song: dict[str, list[str]], duration: int | None) -> Track | None:
    title = safe_tag(_first(song, "title"))
    if title is None:
        return None
    return Track(
        title=title,
        artists=[artist for tag in song.get("artist", []) if (artist := safe_tag(tag))],
        album=safe_tag(_first(song, "album")),
        duration_ms=duration,
    )


def _audio(status: dict[str, list[str]]) -> AudioFormat:
    pcm = _AUDIO_RE.fullmatch(_first(status, "audio"))
    bitrate = nonnegative_int(_first(status, "bitrate")) or None
    if pcm is None:
        return AudioFormat(bitrate_kbps=bitrate)
    rate, depth, channels = pcm.groups()
    return AudioFormat(
        sample_rate_hz=int(rate) or None,
        bit_depth=(int(depth) or None) if depth != "f" else None,
        channels=int(channels) or None,
        bitrate_kbps=bitrate,
    )


def parse_mpd(status_lines: list[str], song_lines: list[str], *, controls: bool = False) -> Source:
    status = _fields(status_lines, _STATUS_FIELDS)
    playback = _STATUS.get(_first(status, "state"), "unavailable")
    if playback == "unavailable":
        return Source(id="navidrome")

    volume = volume_percent(_first(status, "volume"))
    actions: list[PlayerActionName] = []
    if controls:
        if volume is not None:
            actions.append("volume")
        if playback == "playing":
            actions.extend(("pause", "previous", "next"))
        elif playback == "paused" or nonnegative_int(_first(status, "playlistlength")):
            actions.append("play")
    if playback == "idle":
        return Source(id="navidrome", status=playback, volume=volume, capabilities=actions)

    song = _fields(song_lines, _SONG_FIELDS)
    status_id, song_id = _first(status, "songid"), _first(song, "id")
    if status_id and song_id and status_id != song_id:
        # A track may change between the two read-only requests.
        song = {}
    duration = _milliseconds(_first(status, "duration"))
    if duration is None:
        duration = _milliseconds(_first(song, "duration") or _first(song, "time"))
    position = _milliseconds(_first(status, "elapsed"))
    if position is not None and duration is not None:
        position = min(position, duration)
    if controls and playback == "playing" and status_id and song_id == status_id and duration and position is not None:
        actions.append("seek")
    return Source(
        id="navidrome",
        status=playback,
        active=playback == "playing",
        track=_track(song, duration),
        position_ms=position,
        volume=volume,
        capabilities=actions,
        audio=_audio(status),
    )


@asynccontextmanager
async def _connection(settings: Settings) -> AsyncIterator[tuple[asyncio.StreamReader, asyncio.StreamWriter]]:
    async with asyncio.timeout(settings.timeout_seconds):
        reader, writer = await asyncio.open_connection(settings.mpd_host, settings.mpd_port)
    try:
        async with asyncio.timeout(settings.timeout_seconds):
            if not (await reader.readline()).startswith(b"OK MPD "):
                raise AdapterUnavailable
        yield reader, writer
    finally:
        writer.close()


async def _request(
    reader: asyncio.StreamReader, writer: asyncio.StreamWriter, command: bytes,
) -> list[str]:
    writer.write(command + b"\n")
    await writer.drain()
    lines: list[str] = []
    size = 0
    while True:
        line = await reader.readline()
        if line == b"OK\n":
            return lines
        size += len(line)
        if not line.endswith(b"\n") or line.startswith(b"ACK") or size > 256 * 1024:
            raise AdapterUnavailable
        lines.append(line[:-1].decode("utf-8", errors="replace"))


async def read_mpd(settings: Settings) -> Source:
    try:
        async with asyncio.timeout(settings.timeout_seconds):
            async with _connection(settings) as (reader, writer):
                status = await _request(reader, writer, b"status")
                song = await _request(reader, writer, b"currentsong")
        return parse_mpd(status, song, controls=settings.live_controls)
    except (AdapterUnavailable, OSError, TimeoutError, ValueError):
        return Source(id="navidrome")


async def control_mpd(settings: Settings, action: PlayerAction) -> None:
    try:
        async with asyncio.timeout(settings.timeout_seconds):
            async with _connection(settings) as (reader, writer):
                status = await _request(reader, writer, b"status")
                song = await _request(reader, writer, b"currentsong")
                source = parse_mpd(status, song, controls=True)
                if action.action not in source.capabilities:
                    raise ActionError("source_action_unavailable")
                command = {
                    "play": b"pause 0" if source.status == "paused" else b"play",
                    "pause": b"pause 1",
                    "previous": b"previous",
                    "next": b"next",
                }.get(action.action)
                if action.action == "volume":
                    command = f"setvol {action.value}".encode("ascii")
                elif action.action == "seek":
                    duration = source.track.duration_ms if source.track else None
                    if duration is None or type(action.value) is not int or action.value >= duration:
                        raise ActionError("seek_out_of_range", 422)
                    command = f"seekcur {action.value // 1000}.{action.value % 1000:03}".encode("ascii")
                if command is None:
                    raise ActionError("source_action_unavailable")
                await _request(reader, writer, command)
    except (AdapterUnavailable, OSError, TimeoutError, ValueError):
        raise ActionError("player_command_failed", 503) from None


async def watch_mpd(settings: Settings, wake: asyncio.Event) -> None:
    delay = 1
    while True:
        try:
            async with _connection(settings) as (reader, writer):
                wake.set()
                while True:
                    # The dedicated idle socket sends no writes to the player state.
                    async with asyncio.timeout(120):
                        await _request(reader, writer, b"idle player mixer")
                    delay = 1
                    wake.set()
        except (AdapterUnavailable, OSError, TimeoutError, ValueError):
            pass
        await asyncio.sleep(delay)
        delay = min(delay * 2, 30)
