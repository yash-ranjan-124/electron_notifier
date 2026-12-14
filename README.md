# Event Notifier

Matches employees to company events using their Workday skills, interests and groups, then notifies them by email, in-app message and browser push.

**Status:** Phase 2 of the [implementation plan](docs/PLAN.md). Organizations, sign-in, event management and Workday sync work. Notifications do not exist yet, so publishing an event tells nobody. The sync has only been tested against the mock Workday.

## Run everything

Requires Docker.

```sh
docker compose up --build
docker compose exec api python -m app.cli seed-demo   # in a second terminal, once
```

Sign in at http://localhost:5173 with organization `demo`, email `admin@example.com` and password `demo-password`.

To load 500 sample employees, open **Workday** and connect the mock server:

| Field | Value |
|---|---|
| Token address | `http://mock-workday:8100/ccx/oauth2/demo/token` |
| Report address | `http://mock-workday:8100/ccx/service/customreport2/demo/isu/Event_Notifier` |
| Client ID, client secret, refresh token | `mock-client`, `mock-secret`, `mock-refresh-token` |
| Fetch changes every day | On |

Use `localhost` instead of `mock-workday` when you run the API outside Docker. To connect a real tenant, see [docs/workday-setup.md](docs/workday-setup.md).

Outside development, set `ENVIRONMENT=production`, a private `SECRET_KEY` and private `ENCRYPTION_KEYS`, then create the first administrator with `python -m app.cli create-platform-admin`.

| Service | Address |
|---|---|
| Web app | http://localhost:5173 |
| API docs | http://localhost:8000/docs |
| Test inbox (Mailpit) | http://localhost:8025 |
| Mock Workday | http://localhost:8100/docs |

## Develop

Requires [uv](https://docs.astral.sh/uv/) and Node 24 or later. Copy `.env.example` to `.env`, then start the databases and test inbox with `docker compose up mongo redis mailpit`.

```sh
cd backend
uv run uvicorn app.main:app --reload   # API
uv run python -m app.worker            # worker
uv run pytest                          # needs MongoDB and Redis; add -m "not integration" without them
uv run ruff check . && uv run mypy

cd mock_workday
uv run uvicorn main:app --port 8100    # mock Workday

cd frontend
npm install
npm run dev
npm test && npm run lint && npm run build
```

## Previous version

The original Node and Socket.IO prototype is at the `legacy-node` git tag.
