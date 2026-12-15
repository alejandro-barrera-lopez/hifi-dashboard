import asyncio
import json

from websockets.asyncio.server import serve

from app.adapters import mpd, soloist
from app.adapters.commands import AdapterUnavailable
from app.config import Settings


def _entity(name):
    return {"decorations": {"identity": {"name": name}}}


EXAMPLE_SOLOIST = {
    "type": "playback_state",
    "status": "paused",
    "item": {
        "uri": "spotify:track:example",
        "decorations": {
            "identity": {"name": "Example track"},
            "visual_identity": {"cover": [{"url": "https://example.invalid/cover.jpg", "size": "default"}]},
            "parent": {"entity": _entity("Example album")},
            "creators": [{"entity": _entity("Example artist")}, {"entity": _entity("Second artist")}],
            "playback": {"duration_ms": 355480},
        },
    },
    "position": {"position_ms": 278275, "timestamp_ms": 1796902346569, "speed": 1},
    "volume": 20,
    "is_active": False,
    "available_actions": {"play": {}, "seek": {}},
}


def test_soloist_inactive_paused_metadata_and_capabilities():
    observed = soloist.parse_soloist(EXAMPLE_SOLOIST, now_ms=1796902356569)
    assert observed.track.title == "Example track"
    assert observed.track.album == "Example album"
    assert observed.track.artists == ["Example artist", "Second artist"]
    assert observed.track.duration_ms == 355480
    assert observed.track.artwork is None
    assert observed.position_ms == 278275
    assert observed.status == "paused"
    assert not observed.active
    assert observed.volume == 20
    assert observed.capabilities == []
    assert observed.audio.codec is None


def test_soloist_extrapolates_only_active_playing_position():
    value = {**EXAMPLE_SOLOIST, "status": "playing", "is_active": True}
    assert soloist.parse_soloist(value, now_ms=1796902356569).position_ms == 288275
    assert soloist.parse_soloist(value, now_ms=1796902446569).position_ms == 355480
    inactive = soloist.parse_soloist({**value, "is_active": False}, now_ms=1796902356569)
    assert inactive.status == "idle"
    assert inactive.position_ms == 278275


def test_soloist_missing_or_invalid_nested_values():
    for data in ({}, {"item": None}, {"item": {"decorations": {"identity": ["unexpected"]}}}):
        observed = soloist.parse_soloist(data)
        assert observed.track is None
        assert observed.position_ms is None
        assert observed.volume is None
    observed = soloist.parse_soloist({"item": _entity("Example track"), "volume": -5})
    assert observed.track.artists == []
    assert observed.track.album is None
    assert observed.volume is None


def test_soloist_artwork_only_accepts_public_spotify_images():
    image = "https://i.scdn.co/image/" + "a" * 40
    item = _entity("Example track")
    item["decorations"]["visual_identity"] = {
        "cover": [{"url": image + "?t=FAKE"}, {"url": image}]
    }
    assert soloist.parse_soloist({"item": item}).track.artwork == image


def test_soloist_command_is_read_only_and_degrades_without_raw_errors(monkeypatch):
    async def success(*args, timeout):
        assert args == ("/usr/local/bin/soloist", "ctl", "now", "--json")
        assert timeout == 1.5
        return json.dumps(EXAMPLE_SOLOIST)

    async def failure(*args, timeout):
        raise AdapterUnavailable("synthetic private service details")

    monkeypatch.setattr(soloist, "run_command", success)
    assert asyncio.run(soloist.read_soloist(Settings())).status == "paused"
    monkeypatch.setattr(soloist, "run_command", failure)
    unavailable = asyncio.run(soloist.read_soloist(Settings()))
    assert unavailable.status == "unavailable"
    assert "private" not in unavailable.model_dump_json()


def test_soloist_websocket_receives_without_issuing_actions():
    async def check():
        connected = asyncio.Event()
        send_update = asyncio.Event()
        wake = asyncio.Event()

        async def handler(socket):
            connected.set()
            await send_update.wait()
            await socket.send(json.dumps({"type": "playback_changed"}))
            await socket.wait_closed()

        async with serve(handler, "127.0.0.1", 0) as listener:
            port = listener.sockets[0].getsockname()[1]
            task = asyncio.create_task(soloist.watch_soloist(Settings(soloist_ws_url=f"ws://127.0.0.1:{port}"), wake))
            try:
                async with asyncio.timeout(2):
                    await connected.wait()
                    await wake.wait()
                    wake.clear()
                    send_update.set()
                    await wake.wait()
            finally:
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)

    asyncio.run(check())


def test_mpd_idle_notifies_on_a_dedicated_read_only_connection():
    async def check():
        wake = asyncio.Event()
        idle_started = asyncio.Event()
        send_update = asyncio.Event()
        requests = []

        async def handler(reader, writer):
            try:
                writer.write(b"OK MPD 0.24.0\n")
                await writer.drain()
                requests.append(await reader.readline())
                idle_started.set()
                await send_update.wait()
                writer.write(b"changed: player\nOK\n")
                await writer.drain()
                await reader.read()
            finally:
                writer.close()
                await writer.wait_closed()

        async with await asyncio.start_server(handler, "127.0.0.1", 0) as listener:
            settings = Settings(mpd_port=listener.sockets[0].getsockname()[1])
            task = asyncio.create_task(mpd.watch_mpd(settings, wake))
            try:
                async with asyncio.timeout(2):
                    await idle_started.wait()
                    assert requests == [b"idle player mixer\n"]
                    await wake.wait()
                    wake.clear()
                    send_update.set()
                    await wake.wait()
            finally:
                send_update.set()
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)

    asyncio.run(check())


EXAMPLE_STATUS = [
    "volume: 60", "state: play", "elapsed: 17.625", "duration: 210.125", "songid: 42",
    "audio: 48000:24:2", "bitrate: 1869",
]
EXAMPLE_SONG = [
    "file: https://example.invalid/stream?t=SYNTHETIC_TOKEN", "Id: 42",
    "Title: Example track", "Artist: Example artist", "Artist: Second artist", "Album: Example album",
    "Comment: synthetic private details",
]


def test_mpd_playing_pcm_and_repeated_tags_without_stream_url():
    source = mpd.parse_mpd(EXAMPLE_STATUS, EXAMPLE_SONG)
    assert source.status == "playing"
    assert source.active
    assert source.position_ms == 17625
    assert source.track.duration_ms == 210125
    assert source.track.artists == ["Example artist", "Second artist"]
    assert source.track.album == "Example album"
    assert source.volume == 60
    assert source.audio.sample_rate_hz == 48000
    assert source.audio.bit_depth == 24
    assert source.audio.channels == 2
    assert source.audio.bitrate_kbps == 1869
    assert source.audio.codec is None
    serialized = source.model_dump_json()
    assert "example.invalid" not in serialized
    assert "SYNTHETIC_TOKEN" not in serialized
    assert "private" not in serialized


def test_mpd_stopped_and_missing_decoded_pcm():
    stopped = mpd.parse_mpd(["state: stop", "volume: -1", "audio: %audioformat%", "bitrate: 0"], EXAMPLE_SONG)
    assert stopped.status == "idle"
    assert stopped.track is None
    assert stopped.audio.sample_rate_hz is None
    assert stopped.audio.bitrate_kbps is None
    assert stopped.volume is None
    paused = mpd.parse_mpd(["state: pause", "audio: %audioformat%", "bitrate: 0"], EXAMPLE_SONG)
    assert paused.status == "paused"
    assert not paused.active
    assert paused.audio.sample_rate_hz is None
    assert paused.audio.bitrate_kbps is None


def test_mpd_malformed_or_changed_song_is_not_exposed():
    assert mpd.parse_mpd(EXAMPLE_STATUS, ["Id: 43", "Title: Changed"]).track is None
    assert mpd.parse_mpd(EXAMPLE_STATUS, ["Title: https://example.invalid/stream?t=FAKE"]).track is None
    assert mpd.parse_mpd([], []).status == "unavailable"


def test_mpd_protocol_commands_and_ack_redaction():
    async def check():
        requests = []
        rejected = False

        async def handler(reader, writer):
            try:
                writer.write(b"OK MPD 0.24.0\n")
                await writer.drain()
                while command := await reader.readline():
                    requests.append(command)
                    if rejected:
                        writer.write(b"ACK [4@0] {status} synthetic private details\n")
                    else:
                        payload = EXAMPLE_STATUS if command == b"status\n" else EXAMPLE_SONG
                        writer.write(("\n".join(payload) + "\nOK\n").encode())
                    await writer.drain()
            finally:
                writer.close()
                await writer.wait_closed()

        async with await asyncio.start_server(handler, "127.0.0.1", 0) as listener:
            settings = Settings(mpd_port=listener.sockets[0].getsockname()[1])
            observed = await mpd.read_mpd(settings)
            assert observed.track.title == "Example track"
            assert requests == [b"status\n", b"currentsong\n"]
            rejected = True
            observed = await mpd.read_mpd(settings)
            assert observed.status == "unavailable"
            assert "private" not in observed.model_dump_json()

    asyncio.run(check())
