# Running Event Notifier in production

[← Docs](README.md) · [Project page](../README.md)

For the person who installs and looks after the server.

**Jump to:** [Install](#install) · [Backups](#backups) · [Monitoring](#watching-it) · [Personal data](#personal-data) · [Load test](#load-test) · [Updating](#updating)

```mermaid
flowchart LR
  I([Internet]) -->|HTTPS| P[Your proxy] --> W[web<br/>nginx :8080]
  W --> A[api]
  A --- D[(MongoDB + Redis<br/>private network)]
  K[worker] --- D
  K --> S[Email · push]
```

## Install

Requires Docker, a domain name, an SMTP provider and something that provides HTTPS in front (a load balancer or a reverse proxy).

1. Create `.env.production` in the project folder. Generate the keys with `python -m app.cli generate-keys` (inside `backend/`).

   ```
   APP_URL=https://events.example.com
   CORS_ORIGINS=["https://events.example.com"]
   SECRET_KEY=...
   ENCRYPTION_KEYS=["..."]
   VAPID_PRIVATE_KEY=...
   VAPID_CONTACT=mailto:you@example.com
   SMTP_HOST=smtp.example.com
   SMTP_PORT=587
   SMTP_TLS=starttls
   SMTP_USERNAME=...
   SMTP_PASSWORD=...
   EMAIL_FROM=Event Notifier <events@example.com>
   OLLAMA_URL=
   METRICS_TOKEN=a-long-random-value
   ```

2. Start it:

   ```sh
   docker compose --env-file .env.production -f docker-compose.prod.yml up --build --detach
   docker compose --env-file .env.production -f docker-compose.prod.yml exec api \
     python -m app.cli create-platform-admin --email you@example.com --name "Your Name"
   ```

3. Point your HTTPS proxy at `127.0.0.1:8080`.

Keep a copy of `.env.production` somewhere safe. Without `ENCRYPTION_KEYS`, stored Workday and single sign-on secrets cannot be read.

**Visitor addresses.** Sign-in limits count attempts per address. `frontend/nginx.conf` passes on the address it sees, which behind your HTTPS proxy is the proxy's. Add nginx's `set_real_ip_from <proxy address>;` and `real_ip_header X-Forwarded-For;` to that file. If you expose the API without this web server, set `FORWARDED_ALLOW_IPS` to your proxy's address, never `*`.

**Database.** The included MongoDB and Redis have no passwords and can be reached only by the other containers. For anything larger than one server, or if others can use the Docker host, use a managed MongoDB and Redis with authentication (`MONGO_URL`, `REDIS_URL`). MongoDB must be a replica set.

**Email.** Set up SPF, DKIM and DMARC for the sending domain, or messages will land in spam.

## Backups

```sh
scripts/backup.sh /var/backups/event-notifier     # one compressed file
scripts/restore.sh /var/backups/event-notifier/event_notifier-<time>.archive.gz
```

Run the backup daily from cron, copy the files to another machine, and delete old ones in line with your retention rules. Stop `api` and `worker` before restoring. Redis holds only short-lived data and needs no backup.

A backup still contains people who were deleted afterwards. After a restore, delete them again.

## Watching it

- `GET /api/v1/health/ready` answers 503 if MongoDB or Redis is unreachable.
- Logs are one JSON object per line. Request lines name the route, never the full path, because paths can carry single-use tokens. Every response has an `X-Request-ID`.
- `GET /api/v1/metrics` with `Authorization: Bearer $METRICS_TOKEN` gives Prometheus figures. The included web server does not expose it; scrape the `api` container.

| Alert when | Meaning |
|---|---|
| `event_notifier_worker_heartbeat_age_seconds` is over 300, or -1 | The worker has stopped |
| `event_notifier_oldest_due_job_seconds` is over 600 | Messages are piling up |
| `event_notifier_deliveries_failed_day` rises | Email or push is failing |
| `event_notifier_jobs{status="failed"}` rises | Work was given up; see the worker log |

Request counts in the metrics are per API process and start from zero when it restarts.

The worker also emails an organization's administrators, at most once a day per problem, when its last Workday sync failed or needs review, when 10 or more messages failed in a day, or when an announcement could not be processed. If email itself is down those alerts cannot arrive, so keep the metrics alerts.

## Personal data

| Task | How |
|---|---|
| Someone wants a copy of their data | They use **Interests and settings → Download my data**, or an admin uses **Employees → Data** |
| Someone wants to be deleted | Deactivate, then **Delete** under **Employees**. Someone still in Workday must be removed there first, or the next sync adds them again |
| How long history is kept | **Settings → Months of history to keep** (24 by default) |
| An organization leaves | `python -m app.cli export-organization --organization acme --out ./acme`, then `delete-organization --organization acme` |

Deleting a person removes their profile, answers, attendance, messages and clicks, so past figures change. The administrators' audit log keeps a bare ID that no longer leads to anyone.

## Load test

```sh
cd backend
python -m scripts.load_test --url http://localhost:5173 --people 10000
```

It creates a temporary organization and sends one email per person, so use it with a test mail server, not in production.

Measured on 14 December 2026 on one Windows laptop (everything in WSL, one API process, one worker, a mail server that only writes to a file), for 10,000 people:

| | |
|---|---|
| Audience preview | 0.7 s |
| Publish request | 0.02 s |
| All in-app notifications created | 39 s |
| All emails handed to the mail server | 126 s (about 80 a second) |
| Slowest page request while sending | 0.06 s |

A real email provider is slower and limits the rate, so expect it to set the pace. More worker processes can be started if the worker is the limit.

## Updating

Pull the new version and run the `up --build --detach` command again. Take a backup first.
