# Event Notifier

Matches employees to company events using their Workday skills, interests and groups, then notifies them by email, in-app message and browser push.

**Status:** all phases of the [implementation plan](docs/PLAN.md) are built, except the check against a real Workday tenant. Publishing an event tells matching employees by email, in the app and by browser push. People who answer Going or Interested get reminders and hear about changes. At the event they check in with a QR code, a typed code or the online link; managers can also mark people by hand or import a list. Clicks in messages are counted, and **Analytics** shows how many people opened, answered and came, with a CSV download. A local AI model suggests tags for events and ranks each person's list; no employee data leaves your servers. Organizations can use their own single sign-on. The Workday sync has only been tested against the mock server, single sign-on against a fake provider, and bounce reports only with messages made by our own tests.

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

Then create an event with the tag `Python` and publish it. The emails arrive in Mailpit (http://localhost:8025). To see an employee's side, open a link from one of those emails in a private window and ask for a sign-in link. Push does not work in private windows; switch it on under **My events → Interests and settings** in a normal one.

Use `localhost` instead of `mock-workday` when you run the API outside Docker. To connect a real tenant, see [docs/workday-setup.md](docs/workday-setup.md).

To run it for real, follow [docs/operations.md](docs/operations.md). What has and has not been checked for security is in [docs/security.md](docs/security.md).

| Service | Address |
|---|---|
| Web app | http://localhost:5173 |
| API docs | http://localhost:8000/docs |
| Test inbox (Mailpit) | http://localhost:8025 |
| Mock Workday | http://localhost:8100/docs |

### AI (optional)

```sh
docker compose --profile ai up --build
docker compose exec ollama ollama pull nomic-embed-text   # 0.3 GB, compares texts
docker compose exec ollama ollama pull qwen3:4b           # 2.5 GB, suggests tags
```

Everything works without it: matching then uses tags and past events only. Other models can be set with `OLLAMA_EMBED_MODEL` and `OLLAMA_CHAT_MODEL`. After a change, run `python -m app.recommender.evaluate` in `backend/`, because the limits in `app/recommender/scoring.py` fit one embedding model.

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
