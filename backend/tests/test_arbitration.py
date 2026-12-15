import asyncio
from dataclasses import replace
import json

import pytest

from app.arbitration import Arbitration, Input, PlaybackRules, PolicyStore
from app.errors import ActionError
from app.models import Bluetooth, BluetoothDevice, BluetoothStream, Observation, Source


SPOTIFY = Input("spotify", "spotify", False, can_pause=True)
MPD = Input("navidrome", "navidrome", False, can_pause=True)
PHONE = Input("bluetooth", "pcm-phone", False, device="phone", can_suppress=True)
LAPTOP = Input("bluetooth", "pcm-laptop", False, device="laptop", can_suppress=True)


def activity(sample, state=True):
    return replace(sample, active=state)


def actions(rules, policy):
    return {(decision.input.key, decision.action) for decision in rules.decide(policy)}


def test_debounced_transition_is_not_triggered_by_connection_or_short_burst():
    rules = PlaybackRules(debounce=0.25)
    rules.observe(1, 0, [activity(SPOTIFY), PHONE])
    rules.observe(2, 0.3, [activity(SPOTIFY), PHONE])
    assert actions(rules, "exclusive") == set()
    rules.observe(3, 0.4, [activity(SPOTIFY), activity(PHONE)])
    assert actions(rules, "exclusive") == set()
    rules.observe(4, 0.5, [activity(SPOTIFY), PHONE])
    rules.observe(5, 0.8, [activity(SPOTIFY), PHONE])
    assert actions(rules, "exclusive") == set()
    rules.observe(6, 1, [activity(SPOTIFY), activity(PHONE)])
    rules.observe(7, 1.3, [activity(SPOTIFY), activity(PHONE)])
    assert actions(rules, "exclusive") == {("spotify", "pause")}


def test_debounced_idle_does_not_turn_same_transport_into_new_activation():
    rules = PlaybackRules(debounce=0.2)
    rules.observe(1, 0, [activity(SPOTIFY), PHONE])
    rules.observe(2, 0.3, [activity(SPOTIFY), PHONE])
    rules.observe(3, 1, [activity(SPOTIFY), activity(PHONE)])
    rules.observe(4, 1.3, [activity(SPOTIFY), activity(PHONE)])
    assert actions(rules, "exclusive") == {("spotify", "pause")}
    rules.observe(5, 1.5, [SPOTIFY, activity(PHONE)])
    assert actions(rules, "exclusive") == set()
    rules.observe(6, 1.6, [activity(SPOTIFY), activity(PHONE)])
    assert actions(rules, "exclusive") == {("spotify", "pause")}


@pytest.mark.parametrize("reverse", [True, False])
def test_simultaneous_activation_ties_have_documented_order(reverse):
    rules = PlaybackRules(debounce=0)
    rules.observe(1, 0, [SPOTIFY, MPD, PHONE])
    snapshots = [activity(SPOTIFY), activity(MPD), activity(PHONE)]
    rules.observe(2, 1, reversed(snapshots) if reverse else snapshots)
    assert actions(rules, "exclusive") == {("navidrome", "pause"), ("pcm-phone", "suppress")}


def test_all_policies_apply_to_overlapping_network_and_bluetooth_channels():
    rules = PlaybackRules(debounce=0)
    rules.observe(1, 0, [SPOTIFY, MPD, PHONE, LAPTOP])
    rules.observe(2, 1, [activity(SPOTIFY), MPD, PHONE, LAPTOP])
    rules.observe(3, 2, [activity(SPOTIFY), activity(MPD), activity(PHONE), LAPTOP])
    rules.observe(4, 3, [activity(SPOTIFY), activity(MPD), activity(PHONE), activity(LAPTOP)])
    assert actions(rules, "exclusive") == {
        ("spotify", "pause"), ("navidrome", "pause"), ("pcm-phone", "suppress"),
    }
    assert actions(rules, "bluetooth_mix") == {("spotify", "pause"), ("navidrome", "pause")}
    assert actions(rules, "mix_all") == set()

    rules.observe(5, 4, [SPOTIFY, MPD, activity(PHONE), activity(LAPTOP)])
    rules.observe(6, 5, [activity(SPOTIFY), MPD, activity(PHONE), activity(LAPTOP)])
    assert actions(rules, "bluetooth_mix") == {("pcm-phone", "suppress"), ("pcm-laptop", "suppress")}


def test_exclusive_allows_multiple_transports_from_the_winning_device():
    rules = PlaybackRules(debounce=0)
    second_pcm = replace(PHONE, key="pcm-phone-extra")
    rules.observe(1, 0, [PHONE, second_pcm, LAPTOP])
    rules.observe(2, 1, [PHONE, second_pcm, activity(LAPTOP)])
    rules.observe(3, 2, [activity(PHONE), activity(second_pcm), activity(LAPTOP)])
    assert actions(rules, "exclusive") == {("pcm-laptop", "suppress")}


def test_avrcp_failure_falls_back_to_local_suppression_only_once():
    rules = PlaybackRules(debounce=0)
    avrcp = replace(activity(PHONE), can_pause=True)
    rules.observe(1, 0, [avrcp, SPOTIFY])
    rules.observe(2, 1, [avrcp, activity(SPOTIFY)])
    (pause,) = rules.decide("exclusive")
    assert pause.action == "pause"
    rules.record(pause, False)
    (suppress,) = rules.decide("exclusive")
    assert suppress.action == "suppress"
    rules.record(suppress, False)
    assert actions(rules, "exclusive") == set()
    assert rules.issues("exclusive")


def test_avrcp_acknowledgement_has_bounded_wait_for_observed_pause():
    rules = PlaybackRules(debounce=0)
    avrcp = replace(activity(PHONE), can_pause=True)
    rules.observe(1, 0, [avrcp, SPOTIFY])
    rules.observe(2, 1, [avrcp, activity(SPOTIFY)])
    (pause,) = rules.decide("exclusive")
    rules.record(pause, True)
    rules.observe(3, 1.5, [avrcp, activity(SPOTIFY)])
    assert actions(rules, "exclusive") == set()
    rules.observe(4, 2.1, [avrcp, activity(SPOTIFY)])
    assert actions(rules, "exclusive") == {("pcm-phone", "suppress")}


def test_avrcp_pauses_each_losing_device_once_across_transports():
    rules = PlaybackRules(debounce=0)
    avrcp = replace(activity(PHONE), can_pause=True)
    second_pcm = replace(avrcp, key="pcm-phone-extra")
    rules.observe(1, 0, [avrcp, second_pcm, SPOTIFY])
    rules.observe(2, 1, [avrcp, second_pcm, activity(SPOTIFY)])
    (pause,) = rules.decide("exclusive")
    assert pause.action == "pause"
    rules.record(pause, True)
    assert actions(rules, "exclusive") == set()


def test_stale_duplicate_and_reconnect_events_do_not_steal_priority_or_repeat_pause():
    rules = PlaybackRules(debounce=0)
    rules.observe(1, 0, [activity(MPD), SPOTIFY])
    rules.observe(2, 1, [activity(MPD), activity(SPOTIFY)])
    (pause,) = rules.decide("exclusive")
    assert pause.input.key == "navidrome"
    rules.record(pause, True)
    assert not rules.observe(2, 1.5, [MPD, SPOTIFY])
    assert not rules.observe(3, 0.5, [MPD, SPOTIFY])
    rules.observe(4, 2, [activity(MPD, None), activity(SPOTIFY)])
    rules.observe(5, 3, [activity(MPD), activity(SPOTIFY)])
    assert actions(rules, "exclusive") == set()

    rules.observe(6, 4, [MPD, activity(SPOTIFY)])
    rules.observe(7, 5, [activity(MPD), activity(SPOTIFY)])
    assert actions(rules, "exclusive") == {("spotify", "pause")}


def test_policy_relaxation_does_not_automatically_resume_suppressed_input():
    rules = PlaybackRules(debounce=0)
    rules.observe(1, 0, [activity(PHONE), SPOTIFY])
    rules.observe(2, 1, [activity(PHONE), activity(SPOTIFY)])
    (suppress,) = rules.decide("exclusive")
    rules.record(suppress, True)
    assert actions(rules, "mix_all") == set()
    rules.observe(3, 2, [activity(PHONE, None), activity(SPOTIFY)])
    assert actions(rules, "mix_all") == set()
    rules.observe(4, 3, [activity(PHONE), SPOTIFY])
    assert actions(rules, "mix_all") == set()
    rules.observe(5, 4, [PHONE, SPOTIFY])
    (release,) = rules.decide("mix_all")
    assert release == replace(suppress, input=PHONE, action="release")
    rules.record(release, True)
    assert actions(rules, "mix_all") == set()


def test_muted_input_does_not_interrupt_other_sources():
    rules = PlaybackRules(debounce=0)
    rules.observe(1, 0, [activity(SPOTIFY), PHONE])
    rules.observe(2, 1, [activity(SPOTIFY), replace(activity(PHONE), muted=True)])
    assert actions(rules, "exclusive") == set()


def test_policy_file_is_atomic_private_and_validated(tmp_path, monkeypatch):
    path = tmp_path / "policy.json"
    assert PolicyStore(path).load() == "exclusive"
    PolicyStore(path).save("bluetooth_mix")
    assert json.loads(path.read_text()) == {"version": 1, "policy": "bluetooth_mix"}
    assert (path.stat().st_mode & 0o777) == 0o600
    assert PolicyStore(path).load() == "bluetooth_mix"

    def fail(_self, _target):
        raise OSError("private path")

    monkeypatch.setattr(type(path), "replace", fail)
    with pytest.raises(ActionError, match="arbitration_policy_storage_failed"):
        PolicyStore(path).save("mix_all")
    assert PolicyStore(path).load() == "bluetooth_mix"
    assert list(tmp_path.iterdir()) == [path]

    for invalid in (
        '{"version":true,"policy":"exclusive"}', '{"version":2,"policy":"exclusive"}',
        '{"version":1,"policy":"unknown"}', "[" * 257,
    ):
        path.write_text(invalid)
        store = PolicyStore(path)
        assert store.load() == "exclusive"
        assert store.invalid


async def unexpected(*_args):
    raise AssertionError("an unverified live source was actuated")


def test_live_policies_require_explicit_migration_and_recheck_legacy_arbiter(tmp_path):
    async def scenario():
        path = tmp_path / "policy.json"
        options = dict(
            observation=Observation(), sequence=1, pause_source=unexpected,
            pause_bluetooth=unexpected, suppress_bluetooth=unexpected,
        )
        disabled = Arbitration(mode="live", policy_file=path)
        status, _ = await disabled.reconcile(**options, legacy_inactive=True)
        assert status.status == "disabled"
        assert status.available_policies == []

        enabled = Arbitration(mode="live", enabled=True, policy_file=path)
        status, _ = await enabled.reconcile(**options)
        assert status.status == "standby"
        assert status.detail == "legacy_arbiter_unconfirmed"
        with pytest.raises(ActionError):
            enabled.set_policy("mix_all")
        status, _ = await enabled.reconcile(**options, legacy_inactive=True)
        assert status.detail == "bluetooth_arbitration_unverified"
        assert status.available_policies == ["mix_all"]
        with pytest.raises(ActionError):
            enabled.set_policy("bluetooth_mix")

        enabled.set_policy("mix_all")
        status, _ = await enabled.reconcile(**options, legacy_inactive=True)
        assert status.managed
        assert status.status == "active"
        status, _ = await enabled.reconcile(**options)
        assert not status.managed
        assert status.detail == "legacy_arbiter_unconfirmed"
        assert PolicyStore(path).load() == "mix_all"

    asyncio.run(scenario())


def test_demo_arbitration_never_uses_transport_or_connection_as_flow():
    async def scenario():
        clock = [0]
        manager = Arbitration(mode="demo", clock=lambda: clock[0])
        calls = []

        async def pause(source_id):
            calls.append(source_id)

        network = Source(id="spotify", status="playing", active=True, capabilities=["pause"])
        device = BluetoothDevice(id="phone", name="Phone", connected=True)
        stream = BluetoothStream(id="pcm", device_id=device.id, transport_active=True, audio_flowing=False)
        observation = Observation(sources=[network], bluetooth=Bluetooth(available=True, devices=[device], streams=[stream]))
        options = dict(pause_source=pause, pause_bluetooth=unexpected, suppress_bluetooth=unexpected)
        await manager.reconcile(observation, sequence=1, **options)
        assert calls == []
        clock[0] = 1
        stream.audio_flowing = True
        status, changed = await manager.reconcile(observation, sequence=2, **options)
        assert changed
        assert status.managed
        assert calls == ["spotify"]

    asyncio.run(scenario())
