# Event Notifier

Matches employees to company events using their Workday skills, interests and groups, then notifies them by email, in-app message and browser push.

**Status:** Phase 0 (foundation) of the [implementation plan](docs/PLAN.md). The services start and report their health; there are no product features yet.

## Run everything

Requires Docker.

```sh
docker compose up --build
```

| Service | Address |
|---|---|
| Web app | http://localhost:5173 |
| API docs | http://localhost:8000/docs |
| Test inbox (Mailpit) | http://localhost:8025 |
| Mock Workday | http://localhost:8100/docs |

## Develop

Requires [uv](https://docs.astral.sh/uv/) and Node 24 or later. Copy `.env.example` to `.env`, then start the databases with `docker compose up mongo redis`.

```sh
cd backend
uv run uvicorn app.main:app --reload   # API
uv run python -m app.worker            # worker
uv run pytest -m "not integration"     # tests; drop the filter if the databases are running
uv run ruff check . && uv run mypy

cd frontend
npm install
npm run dev
npm test && npm run lint && npm run build
```

## Previous version

The original Node and Socket.IO prototype is at the `legacy-node` git tag.
