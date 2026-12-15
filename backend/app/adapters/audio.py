import asyncio
import json
import re
from pathlib import Path

from app.config import Settings
from app.errors import ActionError
from app.models import DAC, Volume, VolumeAction

from .commands import AdapterUnavailable, run_command


_TRANSPORT_BITS = {
    "S8": 8,
    "U8": 8,
    **{
        f"{pcm_format}_{endian}": width
        for pcm_format, width in (
            ("S16", 16),
            ("U16", 16),
            ("S24", 32),
            ("U24", 32),
            ("S32", 32),
            ("U32", 32),
            ("FLOAT", 32),
            ("FLOAT64", 64),
        )
        for endian in ("LE", "BE")
    },
    "S24_3LE": 24,
    "S24_3BE": 24,
    "U24_3LE": 24,
    "U24_3BE": 24,
}


def parse_hw_params(raw: str, *, name: str, physical_bits: int) -> DAC:
    if raw.strip() == "closed":
        return DAC(name=name, status="idle", physical_bits=physical_bits)

    fields = {}
    for line in raw.splitlines():
        key, separator, value = line.partition(":")
        if separator:
            fields[key.strip()] = value.strip()
    rate = re.fullmatch(r"([1-9][0-9]{0,6})(?: \([0-9]+/[0-9]+\))?", fields.get("rate", ""))
    channels = re.fullmatch(r"[1-9][0-9]{0,2}", fields.get("channels", ""))
    pcm_format = fields.get("format", "")
    if not rate or not channels or not re.fullmatch(r"[A-Z][A-Z_0-9]{0,15}", pcm_format):
        return DAC(name=name, status="unavailable", physical_bits=physical_bits)

    return DAC(
        name=name,
        status="running",
        format=pcm_format,
        sample_rate_hz=int(rate[1]),
        channels=int(channels[0]),
        transport_bits=_TRANSPORT_BITS.get(pcm_format),
        physical_bits=physical_bits,
    )


def _read_hw_params(path: Path) -> str:
    with path.open(encoding="ascii") as file:
        return file.read(4096)


async def read_dac(settings: Settings) -> DAC:
    try:
        raw = await asyncio.wait_for(
            asyncio.to_thread(_read_hw_params, settings.alsa_hw_params),
            settings.timeout_seconds,
        )
    except (OSError, UnicodeError, TimeoutError):
        raw = ""
    return parse_hw_params(raw, name=settings.dac_name, physical_bits=settings.dac_physical_bits)


def _mapping(value: object) -> dict:
    return value if isinstance(value, dict) else {}


def _valid_node_id(value: object) -> bool:
    return type(value) is int and 0 <= value < 2**32


def observe_sink(graph: object, sink_name: str) -> tuple[int | None, bool | None]:
    """Find the configured sink and observe active direct streams routed to it."""
    if not isinstance(graph, list):
        return None, None

    nodes = {
        obj["id"]: _mapping(obj.get("info"))
        for obj in graph
        if isinstance(obj, dict)
        and obj.get("type") == "PipeWire:Interface:Node"
        and _valid_node_id(obj.get("id"))
    }
    sinks = [
        node_id
        for node_id, info in nodes.items()
        if _mapping(info.get("props")).get("node.name") == sink_name
        and _mapping(info.get("props")).get("media.class") == "Audio/Sink"
    ]
    if len(sinks) != 1:
        return None, None
    sink_id = sinks[0]

    directly_routed = set()
    for obj in graph:
        if not isinstance(obj, dict) or obj.get("type") != "PipeWire:Interface:Link":
            continue
        info = _mapping(obj.get("info"))
        source_id = info.get("output-node-id")
        if (
            info.get("state") == "active"
            and info.get("input-node-id") == sink_id
            and _valid_node_id(source_id)
        ):
            directly_routed.add(source_id)

    streams = {
        source_id
        for source_id in directly_routed
        if nodes.get(source_id, {}).get("state") == "running"
        and _mapping(nodes[source_id].get("props")).get("media.class") == "Stream/Output/Audio"
    }
    if len(streams) > 1:
        return sink_id, True
    if len(streams) == 1 and streams == directly_routed:
        return sink_id, False
    return sink_id, None


def parse_wpctl_volume(raw: str) -> Volume:
    match = _wpctl_volume(raw)
    if not match:
        return Volume()
    return Volume(level=min(100, round(float(match[1]) * 100)), muted=bool(match[2]))


def _wpctl_volume(raw: str):
    match = re.fullmatch(r"Volume: ([0-9]{1,6}(?:\.[0-9]{1,6})?)( \[MUTED\])?", raw.strip())
    return match


async def _sink(settings: Settings) -> tuple[int | None, bool | None]:
    try:
        graph = json.loads(await run_command("pw-dump", timeout=settings.timeout_seconds))
    except (AdapterUnavailable, ValueError, RecursionError):
        return None, None
    return observe_sink(graph, settings.sink_name)


async def read_pipewire(settings: Settings) -> tuple[Volume, bool | None]:
    sink_id, mixing = await _sink(settings)
    if sink_id is None:
        return Volume(), None

    try:
        raw = await run_command("wpctl", "get-volume", str(sink_id), timeout=settings.timeout_seconds)
    except AdapterUnavailable:
        return Volume(), mixing
    volume = parse_wpctl_volume(raw)
    volume.controllable = settings.live_controls and volume.level is not None
    return volume, mixing


async def control_pipewire(settings: Settings, action: VolumeAction) -> None:
    sink_id, _ = await _sink(settings)
    if sink_id is None:
        raise ActionError("sink_unavailable")
    node = str(sink_id)
    timeout = settings.timeout_seconds
    try:
        if action.muted is False and action.level is None:
            current = _wpctl_volume(await run_command("wpctl", "get-volume", node, timeout=timeout))
            if not current or float(current[1]) > 1:
                raise ActionError("unsafe_unmute")
        if action.muted is True:
            await run_command("wpctl", "set-mute", node, "1", timeout=timeout)
        if action.level is not None:
            await run_command("wpctl", "set-volume", "--limit", "1.0", node, f"{action.level}%", timeout=timeout)
        if action.muted is False:
            await run_command("wpctl", "set-mute", node, "0", timeout=timeout)
    except AdapterUnavailable:
        raise ActionError("sink_command_failed", 503) from None
