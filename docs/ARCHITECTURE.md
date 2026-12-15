# Architecture and operating boundaries

HiFi Streamer uses Vue 3, TypeScript, and FastAPI. Vite proxies local development API traffic. In production, one FastAPI process serves the compiled UI and versioned API from one origin. A shared collector samples telemetry at the existing cadence and accepts early refresh requests from Soloist and MPD events. Browser clients receive state via SSE.

## Modes and controls

- `demo` is the development default. It simulates playback, track changes, seeking, separate volumes, mute, shuffle and repeat on Spotify, source selection, and Bluetooth management. State resets on restart. A guest window starts closed and ends after 120 seconds, cancellation, or simulated successful pairing. No sound is emitted.
- `live` defaults to read-only. Writes require the dedicated loopback listener, explicitly configured Tailscale operators and HTTPS origin, enabled controls, and a valid same-origin request. See the [deployment guide](DEPLOYMENT.md) for the trust boundary and acceptance procedure.
- The dashboard displays availability and permissions separately. Selecting a source in live mode changes which player the browser displays. Playback commands are checked against fresh state. Overlaps are shown separately from observed PipeWire mixing.
- Bluetooth has a separately deployed Unix socket agent. The existing audio transport carries PCM independently of that socket. Demo devices and transports are synthetic. Optional live policy management stays disabled until legacy arbiter migration. YouTube Cast remains experimental and disabled.

## Verified player contracts

| Integration | Contract |
| --- | --- |
| Soloist | The local `ctl now --json` command supplies playback metadata including action availability. Local WebSocket commands use the documented `type: command` envelope and wait for a matching `command_result`, or report a rejection/timeout. Play and pause have no extra fields, previous and next use `skip_prev` and `skip_next`, seek uses integer `position_ms`, volume uses integer `volume` (0–100), and shuffle and repeat flags use `enabled`. The result acknowledges dispatch. The dashboard then reports the observed player state. Repeat changes may require two serialized commands. The app does not retry a command with an uncertain result. [Soloist WebSocket API](https://developer.spotify.com/documentation/soloist/reference/websocket-api) · [Spotifast interoperability reference](https://github.com/crmne/spotifast/blob/main/src/soloist/protocol.rs) |
| MPD | Loopback TCP uses the handshake, `status`, `currentsong`, and separate `idle` events. Commands are the fixed protocol forms `pause 0\|1`, `play`, `next`, `previous`, `seekcur <seconds>`, and `setvol <0–100>`. Sensitive media locations remain excluded from state and errors. [MPD protocol](https://www.musicpd.org/doc/html/protocol.html#controlling-playback) |
| ALSA | The configured playback `hw_params` file supplies actual transport format and rate when open. A closed file conveys idle state. |
| PipeWire | `pw-dump` identifies the configured sink by stable name and observes directly linked streams. Each write resolves its current ID. `wpctl set-volume --limit 1.0` and explicit `set-mute 0\|1` target that ID. A standalone unmute is refused if the current sink gain is unknown or exceeds unity. [WirePlumber 0.5.8 command implementation](https://github.com/PipeWire/wireplumber/blob/0.5.8/src/tools/wpctl.c) |
| System | Diagnostics query fixed audio units and a configurable dashboard user unit. CPU and memory use scoped cgroup counters with a verified LXCFS proc fallback. Disk uses the dashboard runtime's root filesystem and is sampled independently. |

## Bluetooth and playback policy

The agent runs under the host's unprivileged Bluetooth user. It speaks a bounded versioned JSON protocol over an AF_UNIX socket. It verifies the dashboard's host-mapped UID before parsing requests. A read-only directory mount keeps the host socket distinct from the existing Pulse audio bridge. The protocol exposes allowlisted Bluetooth operations and opaque identifiers. It exposes no general host administration or audio payloads. BlueZ and BlueALSA events feed the shared dashboard collector through one socket subscription. [Host-agent protocol](../host-agent/README.md)

A 120-second window and explicit confirmation authorize one device. The owner can separately trust, untrust, connect, disconnect and forget known devices. BlueZ's finite controller timeouts back up server expiry. Existing operator authorization, origin and CSRF protection apply to every live write.

Bluetooth connection, active transport, audio flow and suppression are independent observations. A BlueALSA PCM can be acquired without evidence of non-silent audio or audibility. The dashboard lists multiple inputs with per-stream PCM and codec information when available. Hardware writes for device level and mute require an unambiguous software-volume PCM and an additional host-side opt-in.

The LXC policy engine models Exclusive, Bluetooth Mix and Free Mix with deterministic activation order. It debounces state changes and never resumes playback automatically. The live engine defaults to off and requires the legacy arbiter to be verified inactive before migration. Free Mix is the live policy available at this stage. Exclusive and Bluetooth Mix remain disabled for live use until reliable per-device flow and suppression have been verified. See [v0.3 deployment and hardware acceptance](DEPLOYMENT_V03.md).

## Audio quality

Spotify's playback JSON does not establish a codec or bitrate for a given recording. Its cover entries are ranked by declared dimensions or size, using credential-free Spotify image URLs. If Soloist provides one image, the dashboard displays that image.

Soloist verbose logs can report codec, file-average bitrate, nominal bitrate and decoder/output settings. Public client fixtures show both anonymous decoder lines and builds that emit a separate `track_uri` line. The line ordering can vary with file prefetch or concurrent decode. The target LXC has no verified per-stream correlation contract that ties these fields to the playing item and rendition. v0.2 therefore leaves live Spotify codec and bitrate unknown. No journal read permission, log polling, or timestamp-only association is introduced. To extend this later, capture sanitized output at track transitions with prefetched tracks and verify a stable shared file/stream identifier for the selected playback rendition. [Soloist log fixture example](https://github.com/crmne/spotifast/blob/main/src/soloist/quality.rs) · [Example timing-based attribution with prefetch caveat](https://github.com/blauesgruen/service.soloist/blob/main/service.soloist.native/source_quality.py)

The signal path shows encoded source, decoded PCM, processing and the actual ALSA transport as separate stages. MPD's stream bitrate is separate from its decoded format. ALSA word width is separate from physical DAC capability. Matching PCM and DAC rates do not establish bit-perfect playback or source quality.

## API

All endpoints are under `/api/v1`. See `/openapi.json` for validated request and response schemas.

| Method and route | Purpose |
| --- | --- |
| `GET /state` | Read normalized playback, capabilities, signal path, Bluetooth, health, build and freshness. |
| `GET /session` | Read this caller's `can_control` status. |
| `GET /health` | Read backend diagnostics. |
| `GET /events` | Receive complete state snapshots via server-sent events. |
| `POST /player/{source}/action` | Apply an allowed action. Optional values are milliseconds for seek, 0–100 for source volume, a boolean for shuffle, or `off\|context\|track` for repeat. |
| `POST /audio/volume` | Set master level (0–100) and/or explicit mute state. |
| `POST /bluetooth/pairing` | Start, cancel or confirm an enrollment. Simulation actions are limited to demo mode. |
| `POST /bluetooth/devices/{device_id}` | Manage an opaque device identifier, including trust status and supported PCM controls. |
| `POST /playback/policy` | Select an available policy from `exclusive`, `bluetooth_mix`, and `mix_all`. |
