# v0.2 deployment and acceptance

The v0.2 build reuses the existing FastAPI process, Python environment, and static frontend. It adds no runtime Node.js process, database, audio daemon, or host agent.

## Install compiled frontend

Download the `hifi-frontend-<commit>` artifact from the successful frontend job in GitHub Actions for the revision being deployed. Extract it to a new directory and point `HIFI_FRONTEND_DIST` at that directory. Its root contains `index.html`, `assets/`, `icons/`, the manifest, service worker, and `build-info.json`. Deploy the Python source from the same commit. A locally compiled bundle can use `HIFI_BUILD_COMMIT` to report its build revision in Settings.

The Python dependencies are unchanged. Keep one backend worker. The existing user unit can continue serving read-only mode. Use the dedicated production entry point before enabling controls:

```ini
[Service]
WorkingDirectory=/absolute/path/to/hifi-streamer/backend
ExecStart=
ExecStart=/absolute/path/to/venv/bin/python -m app.serve --port 8000
Environment=HIFI_MODE=live
Environment=HIFI_LIVE_CONTROLS=0
Environment=HIFI_DASHBOARD_SERVICE=hifi-dashboard.service
```

Set `HIFI_DASHBOARD_SERVICE` to the actual systemd **user** unit name. Adjust the entry point paths for the installation. Run the service under the existing dedicated audio user. The launcher binds to `127.0.0.1` and disables Uvicorn proxy-header processing. The generic `uvicorn app.main:app` entry point stays read-only in live mode even if live controls are configured.

## Trust boundary

Use Tailscale **Serve** for HTTPS. Restrict its port in the tailnet policy, and point it directly at `http://127.0.0.1:8000` in the same LXC. Verify the actual `tailscale serve status` and local listener with `ss -ltn`. The app expects the exact HTTPS browser origin, without a path or trailing slash. `Tailscale-User-Login` must be generated and overwritten by Serve from its authenticated peer. Confirm the installed Tailscale release has this behavior by testing with a non-operator and a client-supplied operator header. Tagged devices may have no user identity and are denied. Keep Funnel disabled and rule out any alternate proxy, tunnel, port forwarding, or public listener to the upstream. [Tailscale Serve identity headers](https://tailscale.com/kb/1312/serve#identity-headers)

The loopback check identifies a local TCP peer. Any process able to connect directly within the same network namespace can forge HTTP headers. Enable writes only when local users and processes in the dedicated LXC are trusted and Tailscale Serve is the sole ingress. Use read-only mode if this condition cannot be met. Treat Tailscale login names as exact values and grant access to specific operator accounts.

Enable the following settings together after checking that boundary:

```dotenv
HIFI_MODE=live
HIFI_LIVE_CONTROLS=1
HIFI_ALLOWED_ORIGIN=https://player.example.invalid
HIFI_OPERATORS=operator@example.invalid,backup@example.invalid
```

The same-origin frontend uses Tailscale identity without a separate login. Each live write requires one allowlisted identity header, the exact configured `Origin`, and `X-HiFi-Action: 1`. The last is a non-safelisted header a cross-origin browser cannot send without an approved CORS preflight. Cross-origin requests get no CORS grant. Requests marked cross-site are also refused. API responses and caller permissions carry `Cache-Control: no-store`. This model protects browser requests at the trusted HTTP boundary and assumes the application origin is served by code controlled by the operator.

## Check the deployed instance

1. Start with writes disabled. Verify Settings shows the version and build commit, available signals match the hardware, and the dashboard's user unit appears under Sistema.
2. Use an account outside the operator list and verify it remains read-only. Verify a client-supplied allowed identity sent through Serve is replaced with the real tailnet identity. Test missing-origin, cross-origin, and missing-custom-header writes through Serve. They should return HTTP 403. Read `/api/v1/session` to see the current request's control permission.
3. As an operator, test a quiet playback session. Verify Spotify and MPD transport and their separate source volumes, Spotify shuffle and repeat when offered, and master volume and mute on the intended PipeWire sink. Track changes and seeks require the player to report playing immediately before the action. An explicit Play action resumes existing media or starts MPD's existing nonempty queue. The dashboard delegates source switching effects to the existing arbiter. The player protocols provide no atomic state precondition, so exercise simultaneous changes from another Spotify or MPD client during acceptance.
4. Compare System values with the target container. Typical process baseline supplied for v0.1 was 44.8 MiB MemoryCurrent, 50.6 MiB MemoryPeak, 0.4% average CPU and 3 tasks. Total container memory used was 167 MiB with 856 MiB available. Disk was 4.0 GiB used out of 7.8 GiB. Measure v0.2 on the same host and workload before comparing. CPU needs two samples. LXCFS can fall back to host counters after an internal error. The dashboard rejects incompatible values when independent limits are visible. Verify LXCFS virtualization on the target if that fallback supplies its readings. The root filesystem usage can be displayed independently.
5. On a phone, check the installed app starts at the same HTTPS origin. Disconnect the phone and verify a new navigation shows the offline page. The service worker performs network-only navigation with an offline fallback. It leaves API and SSE requests untouched and stores no playback data.

Rollback to read-only by setting `HIFI_LIVE_CONTROLS=0` in the service environment and reloading the service. Keeping the last successful frontend artifact and matching backend revision enables a full rollback.
