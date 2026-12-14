# Event Notifier

Matches employees to company events using their Workday skills, interests and groups, then notifies them by email, in-app message and browser push.

**Status:** Phase 1 of the [implementation plan](docs/PLAN.md). Organizations, sign-in, roles, and creating and managing events work. Workday sync and notifications do not exist yet, so publishing an event tells nobody.

## Run everything

Requires Docker.

```sh
docker compose up --build
docker compose exec api python -m app.cli seed-demo   # in a second terminal, once
```

Sign in at http://localhost:5173 with organization `demo`, email `admin@example.com` and password `demo-password`.

Outside development, set `ENVIRONMENT=production` and a private `SECRET_KEY`, then create the first administrator with `python -m app.cli create-platform-admin`.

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

cd frontend
npm install
npm run dev
npm test && npm run lint && npm run build
```

## Previous version

The original Node and Socket.IO prototype is at the `legacy-node` git tag.
