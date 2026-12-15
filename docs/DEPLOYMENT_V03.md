# HiFi Streamer v0.3 deployment and hardware acceptance

Use this procedure from the Proxmox administrator shell. Review each stage before enabling the next. The existing Bluetooth audio bridge remains the transport. The host agent handles Bluetooth control and telemetry over a dedicated Unix socket, and the dashboard and audio policy run in LXC 104.

The v0.2 deployment to retain for rollback is `9f202bf6804690e2763a2d0cac2ceffbfc0c5156` on `feature/hifi-v0.2`.

## Production evidence

The owner verified the following on the actual Proxmox host and LXC 104:

- The unprivileged `hifi-bt` account can play PCM through the existing PulseAudio-compatible Unix socket into PipeWire in the LXC. Two simultaneous silent `pacat` clients reached the Behringer sink as independent S16LE stereo streams at 48 kHz and 44.1 kHz.
- PipeWire chose a 48 kHz graph and quantum 2048. ALSA reported stereo S32_LE at 48 kHz. No PipeWire errors were observed during the PCM test.
- `hifi-bt` could read BlueZ and BlueALSA D-Bus properties and set the Adapter1 PairableTimeout and DiscoverableTimeout properties. Both production timeouts were set to 120 seconds.
- BlueALSA 4.3.1 has compiled A2DP sink decoders for SBC, MP3, aptX, aptX-HD, FastStream and Opus. SBC is the currently enabled decoder. AAC and LDAC are absent from this build.

The PCM test validates the host-to-container bridge and PipeWire mixing. Actual phone pairing, A2DP decoding, AVRCP, and concurrent Bluetooth radio connections remain hardware acceptance work. Three or more simultaneous Bluetooth devices remain experimental. The agent reports observed transport state and PCM parameters, and leaves audio flow and audibility unknown when it has insufficient evidence.

## Keep the audio and control paths separate

| Path | Components |
| --- | --- |
| Audio | BlueZ and BlueALSA on the Proxmox host → existing `bluealsa-aplay` bridge → `/mnt/bindmounts/hifi-pulse/native` → PipeWire in LXC 104 → ALSA and the Behringer DAC |
| Control | Private Tailscale Serve → loopback FastAPI in LXC 104 → `/mnt/hifi-agent/control.sock` → host agent → BlueZ and BlueALSA D-Bus |
| Policy | Existing dashboard process and local policy file inside LXC 104 |

Retain private Serve, the v0.2 operator allowlist, and the localhost-only launcher from [v0.2 deployment](DEPLOYMENT.md). Keep Funnel disabled. Every live write requires the existing Serve identity, origin, custom CSRF header, and the live-controls switch. The host socket separately checks kernel peer credentials. The trust boundary includes any process running under the same mapped backend UID, and privileged administrators able to change the host socket or service configuration.

## Before staging

1. Save a copy of the active LXC config from `pct config 104`, the current dashboard unit and environment, and the host audio bridge unit and drop-ins. Record the current frontend path and dashboard release. Keep configuration and any operator identifiers local.
2. Run `pct exec 104 -- ss -ltn` and verify the dashboard is listening on `127.0.0.1:8000`. Keep the currently working Serve route and audio services. Keep the existing arbiter active until Stage E.
3. Use your existing `hifi_exec` helper for commands as the dedicated audio user. It must preserve the correct home, user bus and runtime directory. The examples below assume the helper is callable from the host shell. Execute it inside the LXC with `pct exec 104 -- hifi_exec …` if that is where yours is installed.
4. Choose versioned paths for the dashboard release, frontend artifact and host-agent files. The GitHub Actions `hifi-frontend-<commit>` artifact contains the static frontend, icons, PWA files and build metadata. Select an artifact from the exact code revision you intend to run. The PR validation build may identify a trial merge commit. The production LXC has no Node.js runtime requirement.

## Stage A — One real device through the current bridge

Use a known phone at a low, safe listening level. With the existing host stack, validate ordinary OS pairing, one real audio stream, playback routing, latency and reconnection. Return the controller to pairable and discoverable off. Keep the 120-second timeouts.

Read-only checks include:

```sh
systemctl is-active bluetooth.service bluealsa.service hifi-bluetooth.service
bluetoothctl show
bluealsa-cli list-pcms
hifi_exec wpctl status
pct exec 104 -- cat /proc/asound/U192k/pcm0p/sub0/hw_params
```

Check a current BlueALSA PCM's codec, sample rate and running state while audio is playing. Confirm that the actual stream reaches `hifi_behringer`. A successful service status or connected Bluetooth device alone does not demonstrate audio transfer. Do not copy raw D-Bus paths, trace logs or device addresses into review artifacts.

## Stage B — Read-only agent

Use the host's existing BlueZ, BlueALSA, D-Bus, bridge and systemd services. The only new Python runtime dependency is `dbus-next`. Use the host's system Python with its Debian `python3-venv` package if venv support is absent. `bluealsa-cli`, `pacat`, and `pactl` are optional operator diagnostic tools from the existing stack. The agent does not invoke them to manage audio.

Create a root-owned release directory and copy the reviewed `host-agent/` files into it. These example commands assume the reviewed copy is in `/opt/hifi-agent`:

```sh
python3 -m venv /opt/hifi-agent/.venv
/opt/hifi-agent/.venv/bin/python -m pip install -r /opt/hifi-agent/requirements.txt
getent group 101000
```

If GID 101000 is unused, create the host group with `groupadd --system --gid 101000 hifi-agent-access`. If it already exists, use its existing name in the unit's `Group=` setting and verify it is suitable for the LXC backend. GID 101000 maps to the LXC audio user's GID 1000 on this installation. Confirm the actual mapping before applying the example. The agent authenticates the backend's host-mapped UID 101000 independently of group permissions.

```sh
install -d -o hifi-bt -g 101000 -m 2750 /mnt/bindmounts/hifi-agent
install -m 0644 /opt/hifi-agent/deploy/hifi-agent.service /etc/systemd/system/hifi-agent.service
systemctl daemon-reload
systemctl start hifi-agent.service
stat -c '%U %g %a %n' /mnt/bindmounts/hifi-agent /mnt/bindmounts/hifi-agent/control.sock
```

The service runs as the existing unprivileged `hifi-bt` account with the access group and its audio supplementary group. It has no capabilities, uses AF_UNIX, and has a private state directory for the opaque-ID key. Group traversal on the socket directory and access to the socket are sufficient for the backend. The backend cannot create or replace entries in that directory. The kernel `SO_PEERCRED` UID check applies even if another local process obtains filesystem access. Keep the parent and its ancestors protected from replacement. A change to the ID key changes all opaque device identifiers.

Use the system bus service policies shipped with BlueZ and BlueALSA. The required read surface is ObjectManager, Properties, owner/signal subscription, and the fixed systemd service health reads. Pairing adds Adapter1 writes to the pairable and discoverable flags/timeouts, AgentManager1 registration/default-agent access and authenticated Agent1 callbacks. Device management adds Device1 connection and Trusted operations, Adapter1.RemoveDevice, optional MediaPlayer1.Pause, and optional BlueALSA PCM1.Volume writes. Read-only operation requires no default agent registration. If any method is denied, keep the affected feature disabled and inspect the shipped D-Bus policy for that exact method before making a narrowly scoped local exception. The verified timeout-property writes do not establish that the account may become the default pairing agent or write PCM volume. Do not mount the host D-Bus socket into the LXC.

Choose an unused mount index shown by `pct config 104`. In the following template, replace `mpN` with that index:

```sh
pct set 104 --mpN /mnt/bindmounts/hifi-agent,mp=/mnt/hifi-agent,ro=1,backup=0
```

Plan an LXC stop and start if the new mount is not applied while running. No Proxmox reboot is required. Confirm `pct exec 104 -- findmnt /mnt/hifi-agent`, the mapped ownership and the socket connect below. Use the read-only directory mount where the kernel and filesystem permit socket connections. If a maintenance decision requires a writable mount, preserve the agent-owned non-writable-to-backend directory and host UID check.

```sh
hifi_exec python3 - <<'PYRPC'
import json
import socket

with socket.socket(socket.AF_UNIX) as control:
    control.settimeout(4)
    control.connect("/mnt/hifi-agent/control.sock")
    control.sendall(b'{"version":1,"op":"state"}\n')
    with control.makefile("rb") as stream:
        reply = json.loads(stream.readline(524289))
    assert reply["version"] == 1 and reply["ok"]
    state = reply["result"]
    assert state["writable"] is False
    print("Agent connected:", state["available"], "known devices:", len(state["devices"]))
PYRPC
```

Start the matching v0.3 dashboard and static artifact under the existing user unit. Add the following to its local environment. Leave the v0.2 live settings and operator allowlist in place only if already verified. Leave the current arbiter running.

```dotenv
HIFI_BLUETOOTH_SOCKET=/mnt/hifi-agent/control.sock
HIFI_BLUETOOTH_AGENT_TIMEOUT_SECONDS=4.5
HIFI_ARBITRATION_ENABLED=0
```

Without a socket setting, Bluetooth remains unavailable. A missing socket or a disconnected bus must leave network playback status and authorized controls usable. Verify the Bluetooth host diagnostics in Sistema and compare their transport information with `bluealsa-cli list-pcms`. Stop and start the agent during a quiet test. The LXC dashboard and existing audio services should stay running.

## Stage C — Temporary pairing and device management

Keep the legacy arbiter and current bridge command. In the host-agent unit override, set `Environment=HIFI_AGENT_WRITES=1`. Its other optional variables are `HIFI_AGENT_SOCKET`, `HIFI_AGENT_PEER_UID`, `HIFI_AGENT_ADAPTER`, `HIFI_AGENT_BLUEALSA_SERVICE`, `HIFI_AGENT_BRIDGE_UNIT`, and `HIFI_AGENT_ID_KEY`. Reload systemd and restart only the agent. Leave `HIFI_AGENT_PCM_CONTROLS` off until Stage F.

From the authenticated dashboard, open a 120-second window. Pair using the guest's normal operating system. For numeric comparison, compare the code on both devices before approving. For a request without a code, verify the intended guest device before approving. Check that the dashboard closes the window after enrollment, cancellation and expiry. Exercise a rejected request, an unexpected request outside the window, agent restart during the window, and an abrupt process termination. The controller's finite BlueZ timeouts are the independent fallback for abrupt termination. Restarting the writable agent resets the flags when BlueZ is available. The agent requests the default-agent role when an operator opens a window and releases that role after enrollment authorization finishes. Verify flags with `bluetoothctl show` and confirm audio already playing continues throughout pairing.

Check that an enrolled guest stays untrusted until an operator explicitly marks it trusted. Exercise Connect, Disconnect, Trust, Untrust and Forget on a test device. Existing trusted devices should reconnect without a guest window when permitted by BlueZ. Pairing authorization and confirmed device display should be visible only through the intended private operator workflow.

## Stage D — Two radio streams with the existing socket

BlueALSA 4.3.1 `bluealsa-aplay` opens separate PCM clients without `--single-audio`. With that option enabled, the first active worker retains playback priority. Competing samples are discarded and the bridge can attempt remote pause. This behavior does not implement last-started arbitration. [BlueALSA 4.3.1 manual](https://github.com/arkq/bluez-alsa/blob/v4.3.1/doc/bluealsa-aplay.1.rst) · [Worker implementation](https://github.com/arkq/bluez-alsa/blob/v4.3.1/utils/aplay/aplay.c)

After Stage C, save the active bridge unit and add a dedicated drop-in to remove only that option. Replace the example with the current exact command if your unit has other arguments. This restart interrupts Bluetooth audio. It leaves the host socket, DAC route and software-volume mode in place.

```ini
[Service]
ExecStart=
ExecStart=/usr/bin/bluealsa-aplay --pcm=pulse:DEVICE=hifi_behringer --profile-a2dp --volume=software
```

Run `systemctl daemon-reload` and restart only `hifi-bluetooth.service` in the maintenance window. Pair Android and Windows devices, confirm both stay connected, then play two distinguishable test signals at low volume. Verify two BlueALSA streams and two PipeWire routes to the target sink, check codec and output format, and test stopping either side independently. Record real playback and latency. To roll back this stage, remove the dedicated drop-in and restart the bridge after reloading systemd.

## Stage E — Migrate audio policy inside the LXC

The v0.3 engine defaults to disabled. The demo and fixture tests exercise Exclusive, Bluetooth Mix and Free Mix. Live Exclusive and Bluetooth Mix remain unavailable until the installation has verified per-device flow detection and independent suppression. BlueALSA Running reports acquisition and readiness to transfer. It is insufficient evidence of flowing or audible audio. Multiple PipeWire clients behind the bridge cannot be mapped reliably to individual Bluetooth devices by transient node IDs or the bridge process name. The engine does not fall back to muting the shared DAC, changing user volume, or disconnecting a remote device.

Only after Stage D and with explicit approval, stop and disable the old arbiter so the two never manage the same players:

```sh
hifi_exec systemctl --user disable --now hifi-arbiter.service
hifi_exec systemctl --user show hifi-arbiter.service -p ActiveState -p LoadState
```

Set `HIFI_ARBITRATION_ENABLED=1` and `HIFI_ARBITRATION_POLICY_FILE` to an absolute file in a private, dashboard-owned directory inside the LXC. Start the dashboard through the production loopback launcher and keep the v0.2 operator protections. Verify that Settings reports migration readiness and configure Free Mix. With Free Mix selected, start Spotify, MPD and the test Bluetooth sources deliberately at low levels. Verify the observed overlaps and pause each source individually. While the legacy unit is active or its state cannot be verified, the new engine must remain blocked. Selecting a policy never sends Play or resumes a previously interrupted player.

## Stage F — Gains, reconnection and measurements

After confirming the installed BlueALSA PCM controls are isolated, set `HIFI_AGENT_PCM_CONTROLS=1` on the host agent and restart it. Confirm a single device's level and mute affect only its associated PCM and preserve the other device and master settings. USB DAC format alone does not prove the incoming codec or bit-perfect playback. Remote pause is best effort and should be tested separately on Android and Windows.

Start both sources well below full level and begin with a low master level. The dashboard caps requested gains at unity. Two full-scale signals can still clip when summed. Evaluate the signal before raising levels. No extra headroom, DSP or limiter is active by default. Keep any future processing explicit in Signal Path.

Compare the dashboard's steady-state and peak memory, CPU average, task count, and LXC storage with the supplied baseline of 44.8 MiB MemoryCurrent, 50.6 MiB MemoryPeak, 0.4% backend CPU, 3 tasks, 167 MiB total LXC memory used and 856 MiB available. Measure the host agent separately with `systemctl show hifi-agent.service -p MemoryCurrent -p MemoryPeak -p CPUUsageNSec -p TasksCurrent`. Event subscriptions add no audio stream, browser polling loop, database, or frontend runtime server. In a cloud smoke test with a private D-Bus daemon and unavailable hardware, the read-only agent used about 21.3 MiB RSS and one thread. The runtime-only virtual environment occupied about 0.73 MiB with the system Python symlinked. These are fixture measurements. Measure the live agent separately under real Bluetooth activity.

## Roll back to v0.2

1. Set `HIFI_ARBITRATION_ENABLED=0` and restart or stop the dashboard before re-enabling `hifi-arbiter.service` with `hifi_exec systemctl --user enable --now hifi-arbiter.service`. Restore the saved dashboard unit, v0.2 backend and matching static frontend. Keep the original localhost and Serve settings.
2. Remove only the new `hifi-bluetooth.service` drop-in from Stage D, reload systemd, and restart that bridge in the maintenance window. Confirm `--single-audio` and the existing Pulse socket path are restored.
3. Cancel any open guest window before stopping the host agent. Verify pairable and discoverable are off. Stop and disable `hifi-agent.service`, remove its unit and only its own overrides, and run `systemctl daemon-reload`.
4. Remove the added mount with `pct set 104 --delete mpN`, substituting the recorded mount index. If the mount change requires it, stop and start the LXC during the window. After the socket is gone, remove the new empty socket directory and the agent release. Keep a private backup of the identity key and policy file if you will redeploy. Remove the access group only if it was created exclusively for this rollout and is unused.
5. Check Spotify/MPD, the existing Bluetooth bridge, and the previous dashboard version. Confirm there is a single arbiter and the DAC routes as expected.
