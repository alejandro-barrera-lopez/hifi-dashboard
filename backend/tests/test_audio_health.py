import asyncio
import json

from app.adapters import audio, health
from app.config import Settings


def test_dac_transport_is_distinct_from_physical_resolution(tmp_path):
    params = tmp_path / "hw_params"
    params.write_text(
        "access: MMAP_INTERLEAVED\nformat: S32_LE\nsubformat: STD\n"
        "channels: 2\nrate: 48000 (48000/1)\nperiod_size: 512\nbuffer_size: 32768\n"
    )
    settings = Settings(alsa_hw_params=params)
    observed = asyncio.run(audio.read_dac(settings))
    assert observed.status == "running"
    assert observed.sample_rate_hz == 48_000
    assert observed.channels == 2
    assert observed.format == "S32_LE"
    assert observed.transport_bits == 32
    assert observed.physical_bits == 24

    params.write_text("closed\n")
    idle = asyncio.run(audio.read_dac(settings))
    assert idle.status == "idle"
    assert idle.format is None
    assert idle.transport_bits is None
    assert idle.sample_rate_hz is None
    assert idle.physical_bits == 24

    params.write_text("rate: unknown\nformat: S32_LE\nchannels: 2\n")
    assert asyncio.run(audio.read_dac(settings)).status == "unavailable"
    params.unlink()
    assert asyncio.run(audio.read_dac(settings)).status == "unavailable"


def _node(node_id, name, media_class, state="running"):
    return {
        "type": "PipeWire:Interface:Node",
        "id": node_id,
        "info": {
            "state": state,
            "props": {"node.name": name, "media.class": media_class},
        },
    }


def _link(source_id, sink_id, state="active"):
    return {
        "type": "PipeWire:Interface:Link",
        "info": {"state": state, "output-node-id": source_id, "input-node-id": sink_id},
    }


def test_graph_reports_direct_streams_and_counts_stereo_once():
    graph = [
        _node(56, "another_sink", "Audio/Sink"),
        _node(83, "hifi_behringer", "Audio/Sink"),
        _node(12, "first", "Stream/Output/Audio"),
        _node(17, "second", "Stream/Output/Audio"),
        _link(12, 83),
        _link(12, 83),
        _link(17, 83, "paused"),
        _link(17, 56),
    ]
    assert audio.observe_sink(graph, "hifi_behringer") == (83, False)
    assert audio.observe_sink(graph, "unknown") == (None, None)

    graph.append(_link(91, 83))
    assert audio.observe_sink(graph, "hifi_behringer") == (83, None)

    graph.append(_link(17, 83))
    assert audio.observe_sink(graph, "hifi_behringer") == (83, True)


def test_master_read_targets_configured_sink_and_clamps_observed_volume(monkeypatch):
    async def command(*argv, timeout):
        if argv == ("pw-dump",):
            return json.dumps([_node(83, "test", "Audio/Sink")])
        assert argv == ("wpctl", "get-volume", "83")
        return "Volume: 1.24 [MUTED]\n"

    monkeypatch.setattr(audio, "run_command", command)
    volume, mixing = asyncio.run(audio.read_pipewire(Settings(sink_name="test")))
    assert mixing is None
    assert volume.level == 100
    assert volume.muted is True
    assert volume.controllable is False
    assert audio.parse_wpctl_volume("Volume: 0.39").level == 39
    assert audio.parse_wpctl_volume("invalid").level is None


def test_service_states_are_mapped_without_forwarding_command_errors():
    services = health.parse_service_states(
        ("ready", "down", "missing", "unknown"), "active\nfailed\nunknown\nunexpected detail\n"
    )
    assert [service.status for service in services] == [
        "active", "inactive", "unavailable", "unavailable"
    ]
    assert services[1].detail == "failed"
    assert services[-1].detail is None
    assert health.parse_service_states(("ready", "missing"), "active\n")[0].status == "unavailable"


def test_resource_sampler_measures_cgroup_usage_when_limits_are_visible(tmp_path, monkeypatch):
    cgroup = tmp_path / "cgroup"
    cgroup.mkdir()
    sampler = health.ResourceSampler(cgroup, tmp_path)
    assert sampler.read().scope == "filesystem"
    assert sampler.read().disk_percent is not None

    values = {
        "cpu.max": "150000 100000",
        "cpuset.cpus.effective": "0,2-3",
        "cpu.stat": "usage_usec 1000000\nuser_usec 10000\n",
        "memory.max": "1024000",
        "memory.current": "512000",
    }
    for name, value in values.items():
        (cgroup / name).write_text(value)
    fake_clock = iter((1.0, 3.0))
    monkeypatch.setattr(health.time, "monotonic", lambda: next(fake_clock))
    first = sampler.read()
    assert first.scope == "container"
    assert first.cpu_percent is None
    assert first.memory_percent == 50
    assert first.disk_percent is not None

    (cgroup / "cpu.stat").write_text("usage_usec 1750000\n")
    assert sampler.read().cpu_percent == 25
