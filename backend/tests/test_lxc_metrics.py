import asyncio
import os
from types import SimpleNamespace

from app.adapters import health
from app.config import Settings


def _write(path, content):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content + "\n")


def _mount_line(number, root, mount, kind, source):
    escaped_mount = str(mount).replace(" ", r"\040")
    return f"{number} 22 0:27 {root} {escaped_mount} ro - {kind} {source} ro"


def test_lxc_enclosing_group_takes_precedence_over_dashboard_service_limits(tmp_path, monkeypatch):
    proc = tmp_path / "proc"
    mount = tmp_path / "cgroup mount"
    service = mount / "user.slice" / "hifi-dashboard.service"
    _write(proc / "self/cgroup", "0::/lxc/104/user.slice/hifi-dashboard.service")
    _write(proc / "self/mountinfo", _mount_line(31, "/lxc/104", mount, "cgroup2", "none"))
    _write(mount / "memory.max", str(1024 * 1024**2))
    _write(mount / "memory.current", str(167 * 1024**2))
    _write(mount / "cpu.max", "200000 100000")
    _write(mount / "cpuset.cpus.effective", "4-5")
    _write(mount / "cpu.stat", "usage_usec 1000000")
    _write(service / "memory.max", str(96 * 1024**2))
    _write(service / "memory.current", str(45 * 1024**2))
    _write(service / "cpu.max", "50000 100000")
    _write(service / "cpu.stat", "usage_usec 90000")
    clock = iter((1.0, 2.0))
    monkeypatch.setattr(health, "time", SimpleNamespace(monotonic=lambda: next(clock)))

    sampler = health.ResourceSampler(filesystem=tmp_path, proc=proc)
    first = sampler.read()
    assert first.scope == "container"
    assert first.memory_percent == 16.3
    assert first.cpu_percent is None
    assert first.disk_percent is not None

    _write(mount / "cpu.stat", "usage_usec 1600000")
    assert sampler.read().cpu_percent == 30.0


def test_namespace_relative_bind_mount_requires_cgroup_membership(tmp_path):
    proc = tmp_path / "proc"
    mount = tmp_path / "cgroup"
    service = mount / "user.slice" / "hifi-dashboard.service"
    _write(proc / "self/cgroup", "0::/user.slice/hifi-dashboard.service")
    _write(proc / "self/mountinfo", _mount_line(31, "/lxc/104", mount, "cgroup2", "none"))
    _write(mount / "memory.max", "100")
    _write(mount / "memory.current", "20")
    _write(service / "cgroup.procs", str(os.getpid() + 1))

    unverified = health.ResourceSampler(filesystem=tmp_path, proc=proc).read()
    assert unverified.scope == "filesystem"
    assert unverified.memory_percent is None
    assert unverified.disk_percent is not None

    _write(service / "cgroup.procs", str(os.getpid()))
    verified = health.ResourceSampler(filesystem=tmp_path, proc=proc).read()
    assert verified.scope == "container"
    assert verified.memory_percent == 20.0


def test_lxcfs_fallback_reads_only_proven_virtualized_proc_files(tmp_path):
    proc = tmp_path / "proc"
    mount = tmp_path / "cgroup"
    _write(proc / "self/cgroup", "0::/")
    # A quota can be readable even when its cumulative CPU counter is hidden.
    _write(mount / "cpu.max", "200000 100000")
    cgroup = _mount_line(31, "/", mount, "cgroup2", "none")
    lxcfs_stat = _mount_line(32, "/proc/stat", proc / "stat", "fuse.lxcfs", "lxcfs")
    _write(proc / "self/mountinfo", cgroup + "\n" + lxcfs_stat)
    _write(proc / "stat", "cpu 100 0 20 880 0 0 0 0 10 0\ncpu0 100 0 20 880 0 0 0 0 10 0")
    _write(proc / "meminfo", "MemTotal: 1048576 kB\nMemAvailable: 876544 kB")

    sampler = health.ResourceSampler(filesystem=tmp_path, proc=proc)
    assert sampler.read().cpu_percent is None
    _write(proc / "stat", "cpu 120 0 25 955 0 0 0 0 12 0\ncpu0 120 0 25 955 0 0 0 0 12 0")
    measured = sampler.read()
    assert measured.scope == "container"
    assert measured.cpu_percent == 25.0
    assert measured.memory_percent is None
    assert measured.disk_percent is not None

    lxcfs_memory = _mount_line(33, "/proc/meminfo", proc / "meminfo", "fuse.lxcfs", "lxcfs")
    _write(proc / "self/mountinfo", "\n".join((cgroup, lxcfs_stat, lxcfs_memory)))
    assert health.ResourceSampler(filesystem=tmp_path, proc=proc).read().memory_percent == 16.4


def test_lxcfs_passthrough_is_rejected_if_it_exceeds_cgroup_capacity(tmp_path):
    proc = tmp_path / "proc"
    mount = tmp_path / "cgroup"
    _write(proc / "self/cgroup", "0::/")
    _write(proc / "self/mountinfo", "\n".join((
        _mount_line(31, "/", mount, "cgroup2", "none"),
        _mount_line(32, "/proc/stat", proc / "stat", "fuse.lxcfs", "lxcfs"),
        _mount_line(33, "/proc/meminfo", proc / "meminfo", "fuse.lxcfs", "lxcfs"),
    )))
    _write(mount / "cpu.max", "200000 100000")
    _write(mount / "memory.max", str(1024**3))
    _write(proc / "meminfo", "MemTotal: 4194304 kB\nMemAvailable: 3145728 kB")

    sampler = health.ResourceSampler(filesystem=tmp_path, proc=proc)
    for user in (10, 20):
        cpu_rows = "\n".join(f"cpu{index} {user} 0 0 100 0 0 0 0" for index in range(4))
        _write(proc / "stat", f"cpu {4 * user} 0 0 400 0 0 0 0\n{cpu_rows}")
        observed = sampler.read()
        assert observed.cpu_percent is None
        assert observed.memory_percent is None
        assert observed.disk_percent is not None


def test_disk_remains_available_when_cgroup_and_lxcfs_are_unavailable(tmp_path, monkeypatch):
    proc = tmp_path / "proc"
    _write(proc / "self/cgroup", "0::/")
    _write(proc / "self/mountinfo", _mount_line(32, "/", proc, "proc", "proc"))
    _write(proc / "stat", "cpu 100 0 20 880 0 0 0 0 10 0")
    _write(proc / "meminfo", "MemTotal: 1048576 kB\nMemAvailable: 876544 kB")
    monkeypatch.setattr(health.shutil, "disk_usage", lambda _: SimpleNamespace(used=4_000, total=7_800))

    measured = health.ResourceSampler(filesystem=tmp_path, proc=proc).read()
    assert measured.scope == "filesystem"
    assert measured.disk_percent == 51.3
    assert measured.cpu_percent is None
    assert measured.memory_percent is None


def test_health_includes_the_configured_dashboard_service(tmp_path, monkeypatch):
    async def command(*args, **_kwargs):
        if "--user" in args:
            assert "dashboard-qa.service" in args
            return "\n".join("active" for _ in args[3:])
        assert args == ("systemctl", "is-active", "upmpdcli.service")
        return "inactive"

    monkeypatch.setattr(health, "run_command", command)
    sampler = health.ResourceSampler(filesystem=tmp_path, proc=tmp_path / "proc")
    observed = asyncio.run(health.read_health(Settings(dashboard_service="dashboard-qa.service"), sampler))
    services = {service.name: service.status for service in observed.services}
    assert services["dashboard-qa"] == "active"
    assert services["upmpdcli"] == "inactive"
