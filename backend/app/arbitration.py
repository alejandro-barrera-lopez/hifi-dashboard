"""Playback policy and actuation, owned by the LXC state collector."""

from collections.abc import Awaitable, Callable, Iterable
from contextlib import suppress
from dataclasses import dataclass
import json
import os
from pathlib import Path
import stat
from tempfile import NamedTemporaryFile
from time import monotonic
from typing import Literal

from .config import VERSION
from .errors import ActionError
from .models import ArbitrationStatus, Observation, PlaybackPolicy, SourceId

POLICIES: tuple[PlaybackPolicy, ...] = ("exclusive", "bluetooth_mix", "mix_all")
Group = Literal["spotify", "navidrome", "bluetooth"]
_COMMAND_GRACE_SECONDS = 1.0


@dataclass(frozen=True)
class Input:
    group: Group
    key: str
    active: bool | None
    device: str | None = None
    muted: bool = False
    can_pause: bool = False
    can_suppress: bool = False

    @property
    def identity(self) -> tuple[Group, str]:
        return self.group, self.key


@dataclass(frozen=True)
class Decision:
    input: Input
    action: Literal["pause", "suppress", "release"]


@dataclass
class _Channel:
    sample: Input
    since: float
    stable: bool | None = None
    rank: tuple[float, int] = (float("-inf"), -1)
    pause_attempted_at: float | None = None
    pause_failed: bool = False
    suppression_attempted: bool = False
    suppressed: bool = False
    release_attempted: bool = False


class PlaybackRules:
    """Track activation edges separately from connection and suppression state."""

    def __init__(self, *, debounce: float = 0.4) -> None:
        self.debounce = debounce
        self.channels: dict[tuple[Group, str], _Channel] = {}
        self.sequence = -1
        self.now = float("-inf")

    def observe(self, sequence: int, now: float, samples: Iterable[Input]) -> bool:
        if sequence <= self.sequence or now < self.now:
            return False
        self.sequence, self.now = sequence, now
        current = {item.identity: item for item in samples}
        for key in self.channels.keys() - current.keys():
            del self.channels[key]
        for key, sample in current.items():
            channel = self.channels.setdefault(key, _Channel(sample=sample, since=now))
            previous, channel.sample = channel.sample.active, sample
            if sample.active is not previous:
                channel.since = now
            if sample.active is None:
                # Losing observation is not an idle edge. Keep prior rank and
                # attempts so reconnect cannot steal playback or repeat writes.
                channel.stable = None
                continue
            if sample.active is channel.stable or now - channel.since < self.debounce:
                continue
            previous_stable, channel.stable = channel.stable, sample.active
            if channel.stable is False:
                channel.rank = (float("-inf"), -1)
                channel.pause_attempted_at = None
                channel.pause_failed = False
                channel.suppression_attempted = False
            else:
                if previous_stable is False:
                    channel.rank = (channel.since, sequence)
                channel.release_attempted = False
        return True

    def _losers(self, policy: PlaybackPolicy) -> list[_Channel]:
        if policy == "mix_all":
            return []
        contenders = [
            channel for channel in self.channels.values()
            if not channel.sample.muted and not channel.suppressed
        ]
        if any(item.sample.active is not None and item.sample.active is not item.stable for item in contenders):
            return []
        audible_candidates = [
            channel for channel in contenders if channel.stable is True
        ]
        if len(audible_candidates) < 2:
            return []
        group_order = {"spotify": 0, "navidrome": 1, "bluetooth": 2}
        # A tie in the same observation never depends on payload ordering.
        winner = min(audible_candidates, key=lambda item: (
            -item.rank[0], -item.rank[1], group_order[item.sample.group], item.sample.key
        ))
        return [
            channel for channel in audible_candidates
            if channel is not winner
            and not (
                channel.sample.group == winner.sample.group == "bluetooth"
                and (
                    policy == "bluetooth_mix"
                    or channel.sample.device is not None and channel.sample.device == winner.sample.device
                )
            )
        ]

    def decide(self, policy: PlaybackPolicy) -> list[Decision]:
        actions = [
            Decision(channel.sample, "release")
            for channel in self.channels.values()
            if channel.suppressed and not channel.release_attempted
            and channel.stable is False and channel.sample.active is False and channel.sample.can_suppress
        ]
        bluetooth_pauses: set[str] = set()
        for channel in self._losers(policy):
            sample = channel.sample
            if sample.can_pause and channel.pause_attempted_at is None:
                if sample.device is None or sample.device not in bluetooth_pauses:
                    actions.append(Decision(sample, "pause"))
                    if sample.device is not None:
                        bluetooth_pauses.add(sample.device)
            elif sample.can_suppress and not channel.suppression_attempted:
                attempted = channel.pause_attempted_at
                if attempted is None or channel.pause_failed or self.now - attempted >= _COMMAND_GRACE_SECONDS:
                    actions.append(Decision(sample, "suppress"))
        return actions

    def record(self, decision: Decision, succeeded: bool) -> None:
        channel = self.channels[decision.input.identity]
        if decision.action == "pause":
            targets = [channel]
            if decision.input.device is not None:
                targets = [
                    item for item in self.channels.values()
                    if item.sample.device == decision.input.device and item.sample.active is True
                ]
            for target in targets:
                target.pause_attempted_at = self.now
                target.pause_failed = not succeeded
        elif decision.action == "suppress":
            channel.suppression_attempted = True
            channel.suppressed = succeeded
        else:
            channel.release_attempted = True
            if succeeded:
                channel.suppressed = False

    def issues(self, policy: PlaybackPolicy) -> bool:
        if any(channel.suppressed and channel.release_attempted for channel in self.channels.values()):
            return True
        return any(
            (not channel.sample.can_pause and not channel.sample.can_suppress)
            or (channel.suppression_attempted and not channel.suppressed)
            or (
                not channel.sample.can_suppress
                and channel.pause_attempted_at is not None
                and (
                    channel.pause_failed
                    or self.now - channel.pause_attempted_at >= _COMMAND_GRACE_SECONDS
                )
            )
            for channel in self._losers(policy)
        )


class PolicyStore:
    """Read one bounded, versioned setting, and replace it atomically on update."""

    def __init__(self, path: Path | None) -> None:
        self.path = path
        self.invalid = False

    def load(self) -> PlaybackPolicy:
        if self.path is None:
            return "exclusive"
        try:
            descriptor = os.open(self.path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
            with os.fdopen(descriptor, "rb") as file:
                file_stat = os.fstat(file.fileno())
                if not stat.S_ISREG(file_stat.st_mode) or file_stat.st_mode & 0o022:
                    raise ValueError("untrusted policy file")
                data = file.read(257)
            if len(data) > 256:
                raise ValueError("oversized policy file")
            parsed = json.loads(data)
            if (
                not isinstance(parsed, dict) or set(parsed) != {"version", "policy"}
                or type(parsed["version"]) is not int or parsed["version"] != 1
                or parsed["policy"] not in POLICIES
            ):
                raise ValueError("invalid policy file")
            return parsed["policy"]
        except FileNotFoundError:
            return "exclusive"
        except (OSError, ValueError, RecursionError):
            self.invalid = True
            return "exclusive"

    def save(self, policy: PlaybackPolicy) -> None:
        if policy not in POLICIES:
            raise ActionError("arbitration_policy_unavailable")
        if self.path is None:
            return
        temporary: Path | None = None
        try:
            self.path.parent.mkdir(parents=True, mode=0o700, exist_ok=True)
            with NamedTemporaryFile(dir=self.path.parent, prefix=".playback-", delete=False) as file:
                temporary = Path(file.name)
                file.write(json.dumps({"version": 1, "policy": policy}).encode("ascii") + b"\n")
                file.flush()
                os.fsync(file.fileno())
            temporary.replace(self.path)
        except OSError:
            raise ActionError("arbitration_policy_storage_failed", 503) from None
        finally:
            if temporary is not None:
                with suppress(OSError):
                    temporary.unlink(missing_ok=True)
        self.invalid = False


class Arbitration:
    """Actuate only when the effective policy is permitted for this runtime."""

    def __init__(
        self,
        *,
        mode: Literal["demo", "live"],
        enabled: bool = False,
        policy_file: Path | None = None,
        clock: Callable[[], float] = monotonic,
    ) -> None:
        self.mode = mode
        self.enabled = mode == "demo" or enabled
        self.clock = clock
        self.rules = PlaybackRules(debounce=0 if mode == "demo" else 0.4)
        self.store = PolicyStore(None if mode == "demo" else policy_file)
        self.policy = self.store.load()
        self.legacy_inactive = False

    def _available(self) -> list[PlaybackPolicy]:
        if self.mode == "demo":
            return list(POLICIES)
        if self.enabled and self.legacy_inactive and self.store.path is not None:
            # Running A2DP transport and device volume alone cannot prove flow
            # or guarantee an independent, reversible suppression gate.
            return ["mix_all"]
        return []

    def status(self) -> ArbitrationStatus:
        available = self._available()
        managed = self.policy in available and not self.store.invalid
        status: Literal["disabled", "standby", "active", "degraded"]
        detail = None
        if not self.enabled:
            status = "disabled"
            detail = "arbitration_disabled"
        elif not managed:
            status = "standby"
            if self.mode == "live" and not self.legacy_inactive:
                detail = "legacy_arbiter_unconfirmed"
            elif self.store.path is None:
                detail = "arbitration_policy_path_required"
            elif self.store.invalid:
                detail = "arbitration_policy_invalid"
            else:
                detail = "bluetooth_arbitration_unverified"
        elif self.rules.issues(self.policy):
            status = "degraded"
            detail = "arbitration_control_unavailable"
        else:
            status = "active"
        return ArbitrationStatus(
            policy=self.policy, available_policies=available, managed=managed, status=status,
            suppressed=sorted(
                item.sample.key for item in self.rules.channels.values()
                if item.suppressed and item.sample.group == "bluetooth"
            ),
            detail=detail,
            version=VERSION if self.enabled else None,
        )

    def set_policy(self, policy: PlaybackPolicy) -> None:
        if policy not in self._available():
            raise ActionError("arbitration_policy_unavailable")
        self.store.save(policy)
        self.policy = policy

    def _inputs(self, observation: Observation) -> list[Input]:
        sources = {
            source.id: source for source in observation.sources if source.id in ("spotify", "navidrome")
        }
        inputs: list[Input] = []
        network_sources: tuple[Literal["spotify", "navidrome"], ...] = ("spotify", "navidrome")
        for source_id in network_sources:
            source = sources.get(source_id)
            active = None
            if source is not None and source.status != "unavailable":
                active = source.status == "playing" and source.active
            inputs.append(Input(
                group=source_id, key=source_id, active=active,
                muted=source is not None and (source.muted is True or source.volume == 0),
                can_pause=source is not None and "pause" in source.capabilities,
            ))
        # Live Bluetooth telemetry is report-only until physical flow detection
        # and a local suppression mechanism are verified together.
        if self.mode == "demo" and observation.bluetooth.available:
            devices = {device.id: device for device in observation.bluetooth.devices}
            for stream in observation.bluetooth.streams:
                device = devices.get(stream.device_id)
                inputs.append(Input(
                    group="bluetooth", key=stream.id, device=stream.device_id,
                    active=stream.audio_flowing, muted=stream.muted is True or stream.level == 0,
                    can_pause=device is not None and device.can_pause,
                    can_suppress=True,
                ))
        return inputs

    async def reconcile(
        self,
        observation: Observation,
        *,
        sequence: int,
        pause_source: Callable[[SourceId], Awaitable[None]],
        pause_bluetooth: Callable[[str], Awaitable[None]],
        suppress_bluetooth: Callable[[str, bool], Awaitable[None]],
        legacy_inactive: bool = False,
    ) -> tuple[ArbitrationStatus, bool]:
        self.legacy_inactive = legacy_inactive
        if self.policy not in self._available() or self.store.invalid:
            return self.status(), False
        if not self.rules.observe(sequence, self.clock(), self._inputs(observation)):
            return self.status(), False
        changed = False
        for decision in self.rules.decide(self.policy):
            sample = decision.input
            try:
                if decision.action != "pause":
                    await suppress_bluetooth(sample.key, decision.action == "suppress")
                elif sample.device is not None:
                    await pause_bluetooth(sample.device)
                elif sample.group != "bluetooth":
                    await pause_source(sample.group)
                else:
                    raise ActionError("arbitration_control_unavailable")
            except (ActionError, OSError, TimeoutError):
                self.rules.record(decision, succeeded=False)
            else:
                self.rules.record(decision, succeeded=True)
                changed = True
        return self.status(), changed
