import asyncio
import math
import os
import re
import shutil
import time
from collections.abc import Iterator
from pathlib import Path

from app.config import Settings
from app.models import Health, Resources, ServiceHealth

from .commands import AdapterUnavailable, run_command


_USER_SERVICES = (
    "pipewire",
    "pipewire-pulse",
    "wireplumber",
    "soloist",
    "mpd",
    "mpd-youtube",
    "hifi-arbiter",
)


def parse_service_states(names: tuple[str, ...], raw: str) -> list[ServiceHealth]:
    states = raw.splitlines()
    if len(states) != len(names):
        states = ["unknown"] * len(names)
    services = []
    for name, state in zip(names, states):
        state = state.strip()
        if state in {"active", "reloading"}:
            services.append(ServiceHealth(name=name, status="active"))
        elif state in {"inactive", "failed", "activating", "deactivating", "maintenance"}:
            services.append(ServiceHealth(name=name, status="inactive", detail=state))
        else:
            services.append(ServiceHealth(name=name, status="unavailable"))
    return services


async def _read_services(
    names: tuple[str, ...], *, user: bool, timeout: float
) -> list[ServiceHealth]:
    scope = ("--user",) if user else ()
    try:
        raw = await run_command(
            "systemctl",
            *scope,
            "is-active",
            *(f"{name}.service" for name in names),
            timeout=timeout,
            return_codes={0, 3, 4},
        )
    except AdapterUnavailable:
        raw = ""
    return parse_service_states(names, raw)


def _number(raw: str) -> int | None:
    if re.fullmatch(r"[0-9]{1,20}", raw):
        return int(raw)
    return None


def _cpu_quota(raw: str) -> float | None:
    tokens = raw.split()
    if len(tokens) != 2:
        return None
    quota, period = map(_number, tokens)
    return quota / period if quota and period else None


def _cpuset_count(raw: str) -> int | None:
    if not raw:
        return None
    cpu_count = 0
    previous_end = -1
    for cpu_range in raw.split(","):
        start, separator, end = cpu_range.partition("-")
        first = _number(start)
        last = _number(end) if separator else first
        if first is None or last is None or first <= previous_end or last < first:
            return None
        cpu_count += last - first + 1
        previous_end = last
    return cpu_count


def _cpu_usage(raw: str) -> int | None:
    for line in raw.splitlines():
        name, _, value = line.partition(" ")
        if name == "usage_usec":
            return _number(value.strip())
    return None


def _percent(used: float, total: float) -> float | None:
    if total > 0:
        return round(min(100.0, used * 100 / total), 1)
    return None


def _read(path: Path, limit: int = 4096) -> str:
    try:
        with path.open(encoding="ascii") as file:
            return file.read(limit).strip()
    except (OSError, UnicodeError):
        return ""


def _mount_path(value: str) -> Path:
    return Path(re.sub(r"\\([0-7]{3})", lambda match: chr(int(match[1], 8)), value))


def _mounts(proc: Path) -> Iterator[tuple[Path, Path, str, str]]:
    for line in _read(proc / "self/mountinfo", 256 * 1024).splitlines():
        before, _, after = line.partition(" - ")
        fields, filesystem = before.split(), after.split()
        if len(fields) >= 5 and len(filesystem) >= 2:
            yield _mount_path(fields[3]), _mount_path(fields[4]), filesystem[0], filesystem[1]


def _cgroup_paths(proc: Path) -> list[Path]:
    for line in _read(proc / "self/cgroup").splitlines():
        if line.startswith("0::/"):
            process_path = Path(line[3:])
            break
    else:
        return []
    if ".." in process_path.parts:
        return []
    candidates: list[list[Path]] = []
    for root, mount, kind, _ in _mounts(proc):
        if kind != "cgroup2" or ".." in root.parts:
            continue
        if process_path.is_relative_to(root):
            group = mount / process_path.relative_to(root)
        else:
            # A bind mount can show the host-side root while cgroup paths are
            # relative to the container namespace. Require membership before
            # accepting that mapping.
            group = mount / process_path.relative_to("/")
            if str(os.getpid()) not in _read(group / "cgroup.procs").split():
                continue
        candidates.append([group, *(parent for parent in group.parents if parent.is_relative_to(mount))])
    return max(candidates, key=len, default=[])


def _lxcfs_paths(proc: Path) -> set[Path]:
    return {
        mount for _, mount, kind, source in _mounts(proc)
        if (kind == "fuse.lxcfs" or source == "lxcfs") and mount in {proc / "stat", proc / "meminfo"}
    }


def _proc_ticks(raw: str, max_cpus: int | None) -> tuple[int, int] | None:
    lines = raw.splitlines()
    cpu_count = sum(1 for line in lines if re.match(r"^cpu[0-9]+\s", line))
    if not cpu_count or (max_cpus is not None and cpu_count > max_cpus):
        return None
    for line in lines:
        fields = line.split()
        if fields and fields[0] == "cpu" and len(fields) >= 9:
            ticks = []
            for value in fields[1:9]:
                number = _number(value)
                if number is None:
                    return None
                ticks.append(number)
            total = sum(ticks)
            return total, total - ticks[3] - ticks[4]
    return None


def _proc_memory(raw: str, limit_bytes: int | None) -> float | None:
    fields = dict(re.findall(r"^(MemTotal|MemAvailable):\s+([0-9]{1,20}) kB$", raw, re.MULTILINE))
    total, available = _number(fields.get("MemTotal", "")), _number(fields.get("MemAvailable", ""))
    if total and limit_bytes is not None and total * 1024 > limit_bytes:
        return None
    return _percent(total - available, total) if total and available is not None and available <= total else None


class ResourceSampler:
    """Observe bounded container counters and this runtime's root filesystem."""

    def __init__(
        self, cgroup: Path | None = None, filesystem: Path = Path("/"), proc: Path = Path("/proc"),
    ) -> None:
        self.groups = [cgroup] if cgroup is not None else _cgroup_paths(proc)
        self.lxcfs = _lxcfs_paths(proc) if cgroup is None else set()
        self.proc = proc
        self.filesystem = filesystem
        self._previous_cpu: tuple[Path, float, int, float] | None = None
        self._previous_ticks: tuple[int, int] | None = None

    def _sample_cpu(self, group: Path, capacity: float, usage: int) -> float | None:
        previous = self._previous_cpu
        timestamp = time.monotonic()
        self._previous_cpu = (group, timestamp, usage, capacity)
        if previous is None:
            return None
        prior_group, prior_timestamp, prior_usage, prior_capacity = previous
        if prior_group != group or usage < prior_usage or prior_capacity != capacity:
            return None
        return _percent(usage - prior_usage, (timestamp - prior_timestamp) * 1_000_000 * capacity)

    def _sample_lxcfs_cpu(self, capacity: float | None) -> float | None:
        bounds = [math.ceil(capacity)] if capacity else []
        try:
            bounds.append(len(os.sched_getaffinity(0)))
        except (AttributeError, OSError):
            pass
        max_cpus = min(bounds, default=None)
        current = _proc_ticks(_read(self.proc / "stat"), max_cpus)
        previous, self._previous_ticks = self._previous_ticks, current
        if current is None or previous is None:
            return None
        total, busy = current[0] - previous[0], current[1] - previous[1]
        return _percent(busy, total) if 0 <= busy <= total else None

    def read(self) -> Resources:
        # Use the outermost bounded group when the service has an additional
        # memory or CPU limit of its own.
        memory_limit, memory_group = next((
            (limit, group) for group in reversed(self.groups)
            if (limit := _number(_read(group / "memory.max")))
        ), (None, None))
        memory = _number(_read(memory_group / "memory.current")) if memory_group is not None else None
        memory_percent = _percent(memory, memory_limit) if memory is not None and memory_limit else None
        if memory_percent is None and self.proc / "meminfo" in self.lxcfs:
            memory_percent = _proc_memory(_read(self.proc / "meminfo"), memory_limit)

        quota, cpu_group = next((
            (quota, group) for group in reversed(self.groups)
            if (quota := _cpu_quota(_read(group / "cpu.max"))) is not None
        ), (None, memory_group))
        capacity = quota
        if cpu_group is not None:
            cpus = _cpuset_count(_read(cpu_group / "cpuset.cpus.effective"))
            if quota and cpus:
                capacity = min(quota, cpus)
            elif not quota and _cpuset_count(_read(cpu_group / "cpuset.cpus")):
                capacity = cpus
        usage = _cpu_usage(_read(cpu_group / "cpu.stat")) if cpu_group is not None and capacity else None
        if cpu_group is not None and capacity and usage is not None:
            self._previous_ticks = None
            cpu_percent = self._sample_cpu(cpu_group, capacity, usage)
        else:
            self._previous_cpu = None
            cpu_percent = self._sample_lxcfs_cpu(capacity) if self.proc / "stat" in self.lxcfs else None

        try:
            disk = shutil.disk_usage(self.filesystem)
            disk_percent = _percent(disk.used, disk.total)
        except OSError:
            disk_percent = None
        if capacity or memory_percent is not None or self.lxcfs:
            scope = "container"
        else:
            scope = "filesystem" if disk_percent is not None else "unavailable"
        return Resources(scope=scope, cpu_percent=cpu_percent, memory_percent=memory_percent, disk_percent=disk_percent)


async def read_health(settings: Settings, sampler: ResourceSampler | None = None) -> Health:
    user_services, system_services, resources = await asyncio.gather(
        _read_services((*_USER_SERVICES, settings.dashboard_service.removesuffix(".service")),
                       user=True, timeout=settings.timeout_seconds),
        _read_services(("upmpdcli",), user=False, timeout=settings.timeout_seconds),
        asyncio.to_thread((sampler or ResourceSampler()).read),
    )
    return Health(services=[*user_services, *system_services], resources=resources)
