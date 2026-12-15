import asyncio
import json

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError
from websockets.asyncio.server import serve

import app.adapters
from app.adapters import audio, mpd, soloist
from app.config import Settings
from app.errors import ActionError
from app.main import create_app
from app.models import Observation, PlayerAction, VolumeAction

ORIGIN = "https://player.example.invalid"
IDENTITY = "operator@example.invalid"
HEADERS = {"Origin": ORIGIN, "X-HiFi-Action": "1", "Tailscale-User-Login": IDENTITY}


def live_settings(**overrides):
    options = dict(mode="live", live_controls=True, allowed_origin=ORIGIN, operators=(IDENTITY,))
    return Settings(**(options | overrides))


@pytest.fixture
def live_adapter(monkeypatch):
    class SpyAdapter:
        calls = []

        def __init__(self, _settings):
            pass

        async def watch(self, _wake):
            pass

        async def read(self):
            return Observation()

        async def player_action(self, source, action):
            self.calls.append((source, action))

        async def volume_action(self, action):
            self.calls.append(("master", action))

    monkeypatch.setattr(app.adapters, "RealAdapters", SpyAdapter)
    return SpyAdapter


@pytest.mark.parametrize(
    "headers",
    [
        {},
        {"Origin": ORIGIN, "X-HiFi-Action": "1"},
        HEADERS | {"Tailscale-User-Login": "guest@example.invalid"},
        HEADERS | {"Tailscale-User-Login": f"{IDENTITY}, {IDENTITY}"},
        HEADERS | {"Tailscale-Funnel-Request": "?1"},
        HEADERS | {"Origin": "https://elsewhere.example.invalid"},
        HEADERS | {"X-HiFi-Action": "0"},
        HEADERS | {"Sec-Fetch-Site": "cross-site"},
        [(k, v) for k, v in HEADERS.items() if k != "X-HiFi-Action"],
        [(k, v) for k, v in HEADERS.items() if k != "Origin"],
        [*HEADERS.items(), ("Tailscale-User-Login", IDENTITY)],
    ],
)
def test_live_rejects_untrusted_mutations(live_adapter, headers):
    with TestClient(create_app(live_settings(), serve_listener=True), client=("127.0.0.1", 50000)) as client:
        response = client.post("/api/v1/audio/volume", headers=headers, json={"level": 35})
        assert response.status_code == 403
        assert response.headers["cache-control"] == "no-store"
    assert not live_adapter.calls


@pytest.mark.parametrize(
    "listener,peer,enabled",
    [(False, "127.0.0.1", True), (True, "192.0.2.1", True), (True, "127.0.0.1", False)],
)
def test_live_rejects_unconfigured_listener_or_peer(live_adapter, listener, peer, enabled):
    app = create_app(live_settings(live_controls=enabled), serve_listener=listener)
    with TestClient(app, client=(peer, 50000)) as client:
        assert client.get("/api/v1/session", headers=HEADERS).json() == {"can_control": False}
        response = client.post("/api/v1/audio/volume", headers=HEADERS, json={"level": 20})
        assert response.status_code == 403
    assert not live_adapter.calls


def test_authorized_operator_dispatches_typed_commands(live_adapter):
    with TestClient(create_app(live_settings(), serve_listener=True), client=("127.0.0.1", 50000)) as client:
        assert client.get("/api/v1/session").json() == {"can_control": False}
        session = client.get("/api/v1/session", headers=HEADERS)
        assert session.json() == {"can_control": True}
        assert session.headers["cache-control"] == "no-store"
        assert client.post("/api/v1/bluetooth/pairing", headers=HEADERS, json={"action": "start"}).status_code == 403
        path = "/api/v1/player/spotify/action"
        for invalid in (
            {"action": "shuffle", "value": 1}, {"action": "repeat", "value": "all"},
            {"action": "seek", "value": True}, {"action": "volume", "value": 101},
            {"action": "play", "uri": "spotify:track:example"},
        ):
            assert client.post(path, headers=HEADERS, json=invalid).status_code == 422
        state = client.post(path, headers=HEADERS, json={"action": "repeat", "value": "context"}).json()
        assert state["version"] == "0.3.0"
        assert client.post("/api/v1/audio/volume", headers=HEADERS, json={"muted": True}).status_code == 200
    assert live_adapter.calls == [
        ("spotify", PlayerAction(action="repeat", value="context")),
        ("master", VolumeAction(muted=True)),
    ]


def test_live_configuration_fails_closed():
    for overrides in (
        {"mode": "demo"}, {"operators": ()}, {"allowed_origin": "http://player.example.invalid"},
        {"mpd_host": "example.invalid"}, {"soloist_ws_url": "ws://example.invalid:8765"},
        {"dashboard_service": "--help.service"},
    ):
        with pytest.raises(ValidationError):
            live_settings(**overrides)


def test_funnel_requests_cannot_read_live_telemetry(live_adapter):
    with TestClient(create_app(Settings(mode="live"))) as client:
        rejected = client.get("/api/v1/state", headers={"Tailscale-Funnel-Request": "?1"})
    assert rejected.status_code == 403
    assert rejected.headers["cache-control"] == "no-store"


def test_build_commit_from_artifact_or_override(tmp_path):
    (tmp_path / "build-info.json").write_text(json.dumps({"commit": "abc1234" * 5}))
    assert Settings(frontend_dist=tmp_path).resolved_commit() == "abc1234" * 5
    assert Settings(frontend_dist=tmp_path, build_commit="deadcafe").resolved_commit() == "deadcafe"


def spotify_state():
    return {
        "is_active": True,
        "status": "playing",
        "volume": 24,
        "options": {"shuffle": False, "repeat": "context"},
        "available_actions": dict.fromkeys(("pause", "skip_next", "skip_prev", "seek", "shuffle", "set_repeat"), {}),
        "item": {"decorations": {"identity": {"name": "Example track"}, "playback": {"duration_ms": 180000}}},
    }


def test_soloist_honors_capabilities_and_prefers_largest_safe_artwork():
    fixture = spotify_state()
    fixture["item"]["decorations"]["visual_identity"] = {
        "cover": [
            {"url": "https://i.scdn.co/image/" + "a" * 40, "size": "small"},
            {"url": "https://i.scdn.co/image/" + "b" * 40, "size": "large"},
            {"url": "https://i.scdn.co/image/" + "c" * 40 + "?token=private", "width": 2048, "height": 2048},
        ]
    }
    source = soloist.parse_soloist(fixture, controls=True)
    assert source.track.artwork == "https://i.scdn.co/image/" + "b" * 40
    assert source.capabilities == ["pause", "next", "previous", "seek", "volume", "shuffle", "repeat"]
    with pytest.raises(ActionError):
        soloist.soloist_messages(source, PlayerAction(action="play"))
    with pytest.raises(ActionError):
        soloist.soloist_messages(source, PlayerAction(action="seek", value=180000))
    assert not soloist.parse_soloist(fixture).capabilities


def test_soloist_uses_acknowledged_websocket_commands(monkeypatch):
    expected = [
        {"type": "command", "command": "set_repeat_context", "enabled": False},
        {"type": "command", "command": "set_repeat_track", "enabled": True},
    ]

    async def command(*argv, timeout):
        assert argv[-3:] == ("ctl", "now", "--json")
        return json.dumps(spotify_state())

    monkeypatch.setattr(soloist, "run_command", command)

    async def scenario():
        sent = []

        async def socket_handler(socket):
            for _ in expected:
                message = json.loads(await socket.recv())
                sent.append(message)
                await socket.send(json.dumps({"type": "playback_changed"}))
                await socket.send(json.dumps({"type": "command_result", "command": message["command"]}))

        async with serve(socket_handler, "127.0.0.1", 0) as server:
            port = server.sockets[0].getsockname()[1]
            await soloist.control_soloist(
                live_settings(soloist_ws_url=f"ws://127.0.0.1:{port}"),
                PlayerAction(action="repeat", value="track"),
            )
        assert sent == expected

    asyncio.run(scenario())


@pytest.mark.parametrize(
    "state, action, value, expected",
    [
        ("pause", "play", None, b"pause 0\n"),
        ("stop", "play", None, b"play\n"),
        ("play", "pause", None, b"pause 1\n"),
        ("play", "next", None, b"next\n"),
        ("play", "previous", None, b"previous\n"),
        ("play", "seek", 32100, b"seekcur 32.100\n"),
        ("pause", "volume", 100, b"setvol 100\n"),
        ("pause", "next", None, None),
        ("pause", "seek", 32100, None),
    ],
)
def test_mpd_live_command_protocol(state, action, value, expected):
    async def scenario():
        sent = []

        async def connection(reader, writer):
            writer.write(b"OK MPD 0.24.0\n")
            for command, result in (
                (b"status\n", f"state: {state}\nvolume: 60\nplaylistlength: 2\nsongid: 4\nelapsed: 20.0\nduration: 200.0\nOK\n".encode()),
                (b"currentsong\n", b"Id: 4\nTitle: Example track\nOK\n"),
            ):
                assert await reader.readline() == command
                writer.write(result)
                await writer.drain()
            if received := await reader.readline():
                sent.append(received)
                writer.write(b"OK\n")
                await writer.drain()
            writer.close()
            await writer.wait_closed()

        async with await asyncio.start_server(connection, "127.0.0.1", 0) as server:
            settings = live_settings(mpd_port=server.sockets[0].getsockname()[1])
            request = PlayerAction(action=action, value=value)
            if expected is None:
                with pytest.raises(ActionError):
                    await mpd.control_mpd(settings, request)
            else:
                await mpd.control_mpd(settings, request)
        assert sent == ([expected] if expected else [])

    asyncio.run(scenario())


def test_pipewire_clamps_and_requires_safe_unmute(monkeypatch):
    calls = []

    async def sink(_settings):
        return 42, False

    async def command(*argv, timeout):
        calls.append(argv)
        return "Volume: 1.24 [MUTED]"

    monkeypatch.setattr(audio, "_sink", sink)
    monkeypatch.setattr(audio, "run_command", command)
    settings = live_settings()
    with pytest.raises(ActionError, match="unsafe_unmute"):
        asyncio.run(audio.control_pipewire(settings, VolumeAction(muted=False)))
    asyncio.run(audio.control_pipewire(settings, VolumeAction(level=100, muted=False)))
    assert calls == [
        ("wpctl", "get-volume", "42"),
        ("wpctl", "set-volume", "--limit", "1.0", "42", "100%"),
        ("wpctl", "set-mute", "42", "0"),
    ]
