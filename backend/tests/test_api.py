from datetime import datetime

import pytest
from fastapi.testclient import TestClient

import app.adapters
import app.demo
from app.collector import ActiveSources
from app.config import Settings
from app.main import create_app
from app.models import Observation, Source

ORIGIN = {"Origin": "http://testserver"}


@pytest.fixture
def demo(monkeypatch):
    clock = [1000.0]
    monkeypatch.setattr(app.demo, "monotonic", lambda: clock[0])
    with TestClient(create_app(Settings(mode="demo"))) as client:
        yield client, clock


def player(client, source, action, **payload):
    return client.post(
        f"/api/v1/player/{source}/action", headers=ORIGIN, json={"action": action, **payload}
    )


def source(state, source_id):
    return next(item for item in state["sources"] if item["id"] == source_id)


def test_demo_plays_seeks_changes_track_and_switches_source(demo):
    client, clock = demo
    initial = client.get("/api/v1/state").json()
    assert initial["mode"] == "demo"
    assert initial["active_source"] == "spotify"
    assert source(initial, "spotify")["track"]["title"] == "Nightfall"
    clock[0] += 5
    paused = player(client, "spotify", "pause").json()
    assert source(paused, "spotify")["position_ms"] == 89_000
    assert paused["active_source"] is None
    assert paused["dac"]["status"] == "idle"
    seek = player(client, "spotify", "seek", value=60_000).json()
    assert source(seek, "spotify")["position_ms"] == 60_000
    next_track = player(client, "spotify", "next").json()
    assert source(next_track, "spotify")["track"]["title"] == "Blue Hour"
    assert source(player(client, "spotify", "previous").json(), "spotify")["track"]["title"] == "Nightfall"
    assert player(client, "spotify", "play").json()["active_source"] == "spotify"
    selected = player(client, "navidrome", "select").json()
    assert selected["selected_source"] == "navidrome"
    assert selected["active_source"] == "spotify"
    switched = player(client, "navidrome", "play").json()
    assert switched["active_source"] == "navidrome"
    assert source(switched, "spotify")["status"] != "playing"
    assert switched["dac"]["sample_rate_hz"] == 48000
    assert switched["overlapping_sources"] == []


def test_demo_volumes_are_independent_and_strict(demo):
    client, _ = demo
    endpoint = "/api/v1/audio/volume"
    volume = client.post(endpoint, headers=ORIGIN, json={"level": 85, "muted": True}).json()
    assert volume["master_volume"] == {"level": 85, "muted": True, "controllable": True}
    app_volume = player(client, "spotify", "volume", value=50).json()
    assert source(app_volume, "spotify")["volume"] == 50
    assert app_volume["master_volume"]["level"] == 85
    for payload in ({"level": 101}, {"level": -1}, {"level": "42"}, {"muted": "true"}, {}, {"level": True}):
        assert client.post(endpoint, headers=ORIGIN, json=payload).status_code == 422
    for name, payload in (("volume", {"value": 110}), ("pause", {"value": 1}), ("seek", {}), ("shuffle", {})):
        assert player(client, "spotify", name, **payload).status_code == 422
    assert player(client, "unsupported", "play").status_code == 422
    assert player(client, "youtube", "select").status_code == 409
    assert player(client, "navidrome", "seek", value=900_000).status_code == 422
    assert client.get("/api/v1/state").json()["selected_source"] == "spotify"


def test_demo_shuffle_and_repeat_change_playback_order(demo):
    client, clock = demo
    shuffled = player(client, "spotify", "shuffle", value=True).json()
    assert source(shuffled, "spotify")["shuffle"] is True
    changed = player(client, "spotify", "next").json()
    assert source(changed, "spotify")["track"]["title"] == "Low Tide"
    repeated = player(client, "spotify", "repeat", value="track").json()
    assert source(repeated, "spotify")["repeat"] == "track"
    clock[0] += 225
    restarted = player(client, "spotify", "repeat", value="track").json()
    assert source(restarted, "spotify")["track"]["title"] == "Low Tide"
    assert source(restarted, "spotify")["position_ms"] == 0


def test_demo_rejects_cross_origin_and_allows_configured_proxy_origin(demo):
    client, _ = demo
    endpoint = "/api/v1/audio/volume"
    assert client.post(endpoint, json={"level": 10}).status_code == 403
    assert client.post(endpoint, headers={"Origin": "https://different.example"}, json={"level": 10}).status_code == 403
    with TestClient(create_app(Settings(allowed_origin="https://player.example"))) as proxied:
        assert proxied.post(endpoint, headers=ORIGIN, json={"level": 10}).status_code == 403
        result = proxied.post(endpoint, headers={"Origin": "https://player.example"}, json={"level": 10})
        assert result.status_code == 200
        assert result.headers["cache-control"] == "no-store"


def test_demo_guest_pairing_expires_cancels_and_closes_after_success(demo):
    client, clock = demo
    endpoint = "/api/v1/bluetooth/pairing"

    def pair(action):
        return client.post(endpoint, headers=ORIGIN, json={"action": action})

    state = pair("start").json()
    expires = datetime.fromisoformat(state["bluetooth"]["pairing_expires_at"])
    observed = datetime.fromisoformat(state["observed_at"])
    assert 119 < (expires - observed).total_seconds() <= 120
    clock[0] += 121
    assert pair("simulate").status_code == 409
    assert pair("cancel").json()["bluetooth"]["pairing_expires_at"] is None
    assert pair("start").status_code == 200
    success = pair("simulate").json()["bluetooth"]
    assert success["pairing_expires_at"] is None
    guest = next(device for device in success["devices"] if device["id"].startswith("demo-guest-"))
    assert guest["paired"] and not guest["trusted"]
    assert all(device["connected"] for device in success["devices"] if device["id"] in (guest["id"], "demo-phone"))
    assert pair("simulate").status_code == 409

    def manage(action):
        return client.post(
            f"/api/v1/bluetooth/devices/{guest['id']}", headers=ORIGIN, json={"action": action}
        )

    assert player(client, "bluetooth", "play").json()["active_source"] == "bluetooth"
    disconnected = manage("disconnect").json()
    assert disconnected["active_source"] is None
    assert any(device["connected"] for device in disconnected["bluetooth"]["devices"] if device["id"] == "demo-phone")
    assert not any(stream["transport_active"] for stream in disconnected["bluetooth"]["streams"])
    assert any(device["connected"] for device in manage("connect").json()["bluetooth"]["devices"])
    assert all(device["id"] != guest["id"] for device in manage("forget").json()["bluetooth"]["devices"])
    assert manage("connect").status_code == 404


def test_demo_pairing_confirmation_enrolls_only_the_pending_guest(demo):
    client, _ = demo
    endpoint = "/api/v1/bluetooth/pairing"

    def pair(action, **payload):
        return client.post(endpoint, headers=ORIGIN, json={"action": action, **payload})

    pair("start")
    pending = pair("simulate_request").json()["bluetooth"]
    confirmation = pending["confirmation"]
    assert confirmation and 0 <= confirmation["passkey"] <= 999999
    assert all(device["id"] != confirmation["device_id"] for device in pending["devices"])
    assert pair("confirm", confirmation_id="wrong-id", accept=True).status_code == 409
    accepted = pair("confirm", confirmation_id=confirmation["id"], accept=True).json()["bluetooth"]
    guest = next(device for device in accepted["devices"] if device["id"] == confirmation["device_id"])
    assert guest["paired"] and guest["connected"] and not guest["trusted"]
    assert accepted["confirmation"] is None and accepted["pairing_expires_at"] is None


def test_demo_multi_device_mix_and_exclusive_switch_preserve_gain_and_queues(demo):
    client, _ = demo

    def policy(name):
        return client.post("/api/v1/playback/policy", headers=ORIGIN, json={"policy": name}).json()

    def manage(device, action, **body):
        return client.post(
            f"/api/v1/bluetooth/devices/{device}", headers=ORIGIN, json={"action": action, **body}
        ).json()

    def pcm(state, device):
        return next(item for item in state["bluetooth"]["streams"] if item["device_id"] == device)

    assert policy("mix_all")["arbitration"]["managed"]
    connected = manage("demo-laptop", "connect")
    assert connected["active_source"] == "spotify"
    assert not pcm(connected, "demo-laptop")["transport_active"]
    manage("demo-laptop", "volume", level=31)
    manage("demo-laptop", "simulate_play")
    mixed = manage("demo-phone", "simulate_play")
    assert mixed["mixing"] and set(mixed["overlapping_sources"]) == {"spotify", "bluetooth"}
    assert all(item["transport_active"] for item in mixed["bluetooth"]["streams"])
    assert source(mixed, "spotify")["status"] == "playing"

    exclusive = policy("exclusive")
    assert not exclusive["mixing"]
    assert pcm(exclusive, "demo-phone")["transport_active"]
    laptop = pcm(exclusive, "demo-laptop")
    assert laptop["suppressed"] and laptop["level"] == 31 and not laptop["muted"]
    paused_player = source(exclusive, "spotify")
    assert paused_player["status"] == "paused"
    assert paused_player["track"]["title"] == "Nightfall"
    assert paused_player["position_ms"] == 84000

    assert pcm(policy("mix_all"), "demo-laptop")["suppressed"]
    redundant = manage("demo-laptop", "simulate_play")
    assert pcm(redundant, "demo-laptop")["suppressed"] and not redundant["mixing"]
    manage("demo-laptop", "simulate_stop")
    explicit = manage("demo-laptop", "simulate_play")
    assert explicit["mixing"] and not pcm(explicit, "demo-laptop")["suppressed"]
    assert source(explicit, "spotify")["status"] == "paused"


def test_live_mode_remains_read_only_without_mock_fallback(monkeypatch):
    class DisconnectedReaders:
        def __init__(self, _):
            pass

        async def watch(self, _):
            return

        async def read(self):
            return Observation()

    monkeypatch.setattr(app.adapters, "RealAdapters", DisconnectedReaders)
    with TestClient(create_app(Settings(mode="live"))) as client:
        state = client.get("/api/v1/state").json()
        assert state["mode"] == "live"
        assert state["active_source"] is None
        assert not state["bluetooth"]["available"]
        assert all(item["status"] == "unavailable" and not item["capabilities"] for item in state["sources"])
        assert client.get("/api/v1/health").status_code == 200
        assert player(client, "spotify", "play").status_code == 403
        assert client.post("/api/v1/audio/volume", headers=ORIGIN, json={"level": 50}).status_code == 403
        assert client.post("/api/v1/bluetooth/pairing", headers=ORIGIN, json={"action": "start"}).status_code == 403


def test_source_priority_is_observed_and_reports_overlap():
    priority = ActiveSources()
    spotify = Source(id="spotify", status="playing", active=True)
    mpd = Source(id="navidrome", status="playing", active=True)
    paused = Source(id="spotify", status="paused", active=False)
    assert priority.update([paused]) == (None, [])
    assert priority.update([spotify]) == ("spotify", [])
    assert priority.update([spotify, mpd]) == ("navidrome", ["navidrome", "spotify"])
    assert priority.update([spotify, mpd]) == ("navidrome", ["navidrome", "spotify"])
    assert priority.update([spotify]) == ("spotify", [])
    assert ActiveSources().update([mpd, spotify]) == ("spotify", ["spotify", "navidrome"])
