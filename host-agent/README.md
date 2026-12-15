# HiFi Bluetooth agent

This service accesses BlueZ and BlueALSA on the system bus. It exposes a single protocol through an AF_UNIX stream socket. The dashboard authenticates web operators before calling it. The agent independently verifies the host-mapped UID from Linux `SO_PEERCRED`. Processes running as the same mapped UID have equivalent socket access. See [the v0.3 deployment guide](../docs/DEPLOYMENT_V03.md) for staging, D-Bus permissions, and rollback.

Run from this directory using the host system Python with an isolated environment.

```sh
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python -m bluetooth_agent --help
```

The systemd template assumes this directory is installed at `/opt/hifi-agent`. Read-only is the default. Write mode handles one operator-confirmed 120-second enrollment at a time. BlueZ's discoverable and pairable timeouts still expire if the agent is terminated abruptly. Controller changes and device commands use fixed calls. A timed-out D-Bus command can still finish inside BlueZ. Observe the next state before retrying.

## Socket configuration

| Variable | Default |
| --- | --- |
| `HIFI_AGENT_SOCKET` | `/mnt/bindmounts/hifi-agent/control.sock` |
| `HIFI_AGENT_PEER_UID` | `101000` |
| `HIFI_AGENT_ADAPTER` | `hci0` |
| `HIFI_AGENT_BLUEALSA_SERVICE` | `org.bluealsa` |
| `HIFI_AGENT_BRIDGE_UNIT` | `hifi-bluetooth.service` |
| `HIFI_AGENT_ID_KEY` | `/var/lib/hifi-agent/device-id.key` |
| `HIFI_AGENT_WRITES` | `0` |
| `HIFI_AGENT_PCM_CONTROLS` | `0` |

The parent directory is owned by the service user, with group traversal and without group write or permissions for others. A set-GID parent mode of `2750` keeps the socket group aligned with the mapped LXC GID. The listening socket is mode `0660`. Use a read-only directory bind mount on the container side and keep the enclosing host directories admin-owned. The service takes a per-socket file lock and refuses to replace active or foreign endpoints.

## Protocol version 1

Send one UTF-8 JSON object followed by a newline per connection. Requests accept at most 4 KiB including the newline. Responses are newline-framed JSON and bounded to 512 KiB. Success contains `{ "version": 1, "ok": true, "result": {...} }`. Errors contain one fixed code in `{ "version": 1, "ok": false, "error": "..." }`.

| Operation | Additional request keys |
| --- | --- |
| `state` | None |
| `watch` | None. The connection receives an initial snapshot and coalesced updates, with a snapshot heartbeat after 30 seconds. |
| `pair_start` | None |
| `pair_cancel` | None |
| `pair_confirm` | `confirmation_id` from the current snapshot and boolean `accept` |
| `device_action` | Opaque `device_id`, enum `action`, and for volume or mute only an integer `level` (0–100) or boolean `muted` |

Device actions are `connect`, `disconnect`, `trust`, `untrust`, `forget`, `pause`, `volume`, and `mute`. A successful mutation returns a fresh snapshot. Each snapshot carries a process-unique `epoch` and an increasing `revision`. Treat transport activity, audio flow, and audible output as distinct observations. Codec and PCM fields can remain unknown. Scope device volume and mute to unambiguously matched PCM endpoints and enable them only after the hardware acceptance checks.

For tests, install pytest into a development environment containing the agent dependency, then run `python -m pytest` from this directory.
