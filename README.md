# HiFi Dashboard

An independent, Spanish-language network audio dashboard for **HiFi Audio**. Use demo mode to explore the player, source selection, signal path, Bluetooth pairing and device activity, mixing policies, and diagnostics with synthetic data. Demo controls update shared state and simulate playback without producing sound.

![HiFi Dashboard in demo mode, showing playback controls, sources and signal path](docs/images/dashboard.png)

## Run locally

Requires Python 3.12 or 3.13 and Node.js 24 with npm. From the repository root, install the pinned Python dependencies and the frontend lockfile:

```sh
python3 -m venv .venv
.venv/bin/python -m pip install -r backend/requirements-dev.txt
npm --prefix frontend ci
```

On Debian, install the `python3-venv` package if Python cannot create a virtual environment. If the machine already has uv, `uv venv .venv` and `uv pip install --python .venv/bin/python -r backend/requirements-dev.txt` also work.

On Codex Cloud, use `npm --prefix frontend ci --cache /tmp/hifi-npm-cache` if the default npm cache is outside the writable workspace.

Run the backend in one terminal:

```sh
cd backend
HIFI_MODE=demo ../.venv/bin/python -m uvicorn app.main:app --host 127.0.0.1 --port 8000
```

Run the frontend in another:

```sh
npm --prefix frontend run dev
```

Open the URL Vite prints. It proxies the API to port 8000. Set `HIFI_DEV_API_TARGET` on the Vite command if using a different backend port. Demo mode requires no audio devices, credentials, or external services.

## Build and preview

```sh
npm --prefix frontend run build
cd backend
HIFI_MODE=demo ../.venv/bin/python -m uvicorn app.main:app --host 127.0.0.1 --port 8000
```

The backend serves the compiled UI and versioned API from the same origin. On a Codex Cloud computer, port 8000 is reserved. For a cloud preview, use port 3000 and bind the **demo** instance to `0.0.0.0`:

```sh
# From the backend directory, after building the frontend
HIFI_MODE=demo ../.venv/bin/python -m uvicorn app.main:app --host 0.0.0.0 --port 3000
```

Verify the app from the cloud terminal with `curl --fail http://127.0.0.1:3000/api/v1/state`. To view it from outside the cloud computer, use the owner-only HTTP Preview for port 3000. If the port is absent, add it under **Edit Environment → HTTP Previews** and apply the change to the chat. If the preview proxy rewrites the host or scheme, set `HIFI_ALLOWED_ORIGIN` to its exact HTTPS origin and restart the demo so controls can verify the browser's origin. The app can also be opened locally in the Cloud desktop browser.

## Check

```sh
(cd backend && ../.venv/bin/python -m pytest)
npm --prefix frontend run typecheck
npm --prefix frontend test
npm --prefix frontend run build
```

## Production deployment

Use the GitHub Actions frontend artifact to deploy compiled assets without Node.js on the LXC. See the [v0.3 deployment and acceptance guide](docs/DEPLOYMENT_V03.md) for the host agent, Bluetooth rollout and policy migration. The [v0.2 deployment guide](docs/DEPLOYMENT.md) covers the localhost-only launcher and Tailscale operator configuration. [Architecture and API notes](docs/ARCHITECTURE.md) cover adapter behavior and audio-quality limits.

## Responsive browser checks

With the production demo running, install Playwright in a separate test environment and install Chromium, or point the script at an existing Chromium binary:

```sh
python -m pip install playwright
python -m playwright install chromium
python scripts/verify_mobile.py --url http://127.0.0.1:3100 --output /tmp/hifi-screenshots
```

Run the demo on the matching port with an unmodified starting playback state. On Codex Cloud, the script can use `--chromium /usr/bin/chromium`. It checks four phone sizes in portrait and landscape, desktop rendering, mobile controls, long metadata, and the production PWA's offline behavior.

## Host-agent tests

The production agent uses system Python and its own isolated environment. The test suite runs with fake D-Bus controls and an isolated socket.

```sh
cd host-agent
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt pytest==9.2.0
.venv/bin/python -m pytest
```
