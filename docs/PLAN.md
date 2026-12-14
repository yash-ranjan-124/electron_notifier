# Plan: Workday-connected event notification platform

[← Docs](README.md) · [Project page](../README.md)

## 1. Context

This repo is a small Express prototype: an event is posted, and connected users whose stored interest matches its category get a socket message. The goal is a product that any organization using Workday can adopt. It should:

- pull employees and their skills, interests and groups from Workday
- let admins create events in a dashboard
- notify relevant employees by email, in-app notification and browser push, following their preferences
- remind interested employees one week before the event
- recommend events with AI
- report attendance, notification clicks and unsubscribes

### Decisions made

| Topic | Decision |
|---|---|
| Stack | FastAPI, React, MongoDB, LangGraph |
| Tenancy | Multi-tenant SaaS: one deployment, many organizations |
| Workday | No tenant available, so build against a mock behind a connector interface |
| Clients | Web app with browser push. No Electron or mobile app |
| AI | Fully local through Ollama. No employee data goes to an AI vendor |

### Assumptions to correct if wrong

- **"When the event is hosted" means when an admin publishes it.** That triggers the announcement. A "starting now" message at start time is an optional per-event setting.
- **"Shown interest" means the employee clicked Interested or Going.** Only they get reminders. A matching Workday skill alone triggers the announcement, not reminders.
- Employees are notified by default and can opt out. Each organization should confirm this with its HR or legal team.

## 2. Repository analysis (Plan 1)

### What exists

About 560 lines of Node: Express 4.16, Mongoose 5, Socket.IO 2, with EJS placeholder pages. There are no tests, no admin UI, no authentication middleware and no Electron code, despite the README title.

| Current file | What it does | What happens to it |
|---|---|---|
| `services/event.js` | Saves an event, finds users by interest, emits `new_event` | Keep the **flow**; split into event service, audience matching and delivery |
| `models/event.js`, `eventCategory.js`, `user.js` | Three Mongoose schemas | Basis for the new models (section 5) |
| `libs/socketIOHandler.js` | Socket server with one room per email | Rebuild with authenticated rooms |
| `routes/index.js`, `controllers/*` | Six endpoints | Replace with versioned FastAPI routers |
| `services/user.js` | Sign-up and sign-in | Replace entirely |
| `app.js`, `bin/www`, `libs/mongoHandler.js`, `ecosystem.config.js`, `views/`, `public/` | Bootstrap, PM2, placeholder pages | Remove |

The language changes, so no code carries over directly. The reusable parts are the domain model (user, interest, category, event) and the publish → match → notify flow.

### Problems the rewrite must not repeat

1. Passwords are stored and compared as plain text, and the full user record, password included, is returned (`services/user.js`).
2. Sign-in passes the request body straight into a Mongo query, which allows operator injection such as `{"$ne": null}`.
3. No endpoint checks identity, so anyone can create events.
4. Any socket client can join any user's room by sending their email (`libs/socketIOHandler.js:13`).
5. Socket error handlers `throw`, which can crash the process.
6. Notifications exist only as live socket messages. Offline users miss them, and there is no record, retry or tracking.
7. `PostEventsToUser` is not awaited and rethrows, causing unhandled rejections.
8. PM2 runs two instances with no shared Socket.IO adapter, so messages reach only some users.
9. The HTTP and socket ports both default to 3000.
10. Errors without a status return HTTP 200. CORS is open to all origins.
11. Typos: `venu`, `/categroy/add`, and `timestamp` instead of `timestamps` in `models/eventCategory.js`.

### Feature gaps

Everything in the goal beyond basic matching is new: Workday sync, organizations, roles, admin UI, employee portal, email, push, preferences, reminders, RSVP, attendance, tracking, unsubscribe, recommendations and analytics.

## 3. Workday integration

### How data is fetched

Organizations configure Workday differently, especially for interests and groups. The connector therefore relies on a **custom report exposed as a web service (RaaS)** with a fixed column contract. Each customer's Workday admin builds that report once and maps their own fields to our columns.

| Report column | Required | Maps to |
|---|---|---|
| `Worker_ID` | Yes | `external_id` (stable key) |
| `Email`, `Full_Name` | Yes | Identity |
| `Active_Status` | Yes | Deactivation |
| `Department`, `Location`, `Job_Title` | No | Audience filters |
| `Skills`, `Interests`, `Groups` (multi-value) | No | Matching |
| `Time_Zone`, `Locale` | No | Send times and formatting |
| `Last_Updated` | No | Incremental sync |

- **Authentication:** OAuth 2.0 API client for integrations with a refresh token, tied to a read-only Integration System User. The report must be type Advanced and shared with that user.
- **Alternative sources:** Workday's REST skills resources or the SOAP `Get_Workers` operation can be added later as another connector class. I could not confirm their exact endpoint paths and scopes from public documentation, so nothing depends on them.

### Connector interface

```python
class HRConnector(Protocol):
    async def test_connection(self) -> ConnectionResult: ...
    def fetch_workers(self, updated_since: datetime | None) -> AsyncIterator[WorkerRecord]: ...
```

- `WorkdayRaasConnector`: the real implementation. Token refresh, retries with backoff, streaming parse.
- `mock_workday/`: a small FastAPI app serving the same token and report endpoints with about 500 seeded employees. The **real connector runs against it**, so the HTTP and auth code is exercised from day one. It can also simulate expired tokens, rate limits, malformed rows and leavers.

### Sync rules

1. Full sync on first connection and weekly; incremental daily if `Last_Updated` is present; plus a manual "Sync now" button.
2. Upsert on `(org_id, external_id)`.
3. Store Workday values and employee-entered values **separately**, so a sync never overwrites what an employee chose.
4. Normalize free-text skills and interests into tags through a per-organization alias table ("JS" → "JavaScript").
5. Deactivate workers marked inactive. Deactivate workers *missing* from a full sync only if it completed and the count fell by less than 20%; otherwise stop and alert the admin.
6. Record each run in `sync_runs` with counts and row-level errors.

## 4. Architecture (Plan 2)

```mermaid
flowchart LR
  WD[Workday report<br/>or mock] --> W
  subgraph Backend
    API[FastAPI + Socket.IO]
    W[Worker: sync, scheduling,<br/>matching, delivery]
  end
  UI[React app<br/>admin + employee] <--> API
  API <--> DB[(MongoDB)]
  W <--> DB
  API <--> R[(Redis)]
  W --> R
  W --> OL[Ollama]
  W --> SMTP[Email provider]
  W --> WP[Browser push services]
```

| Concern | Choice | Reason |
|---|---|---|
| Database access | Beanie 2.x on PyMongo Async | Motor is deprecated |
| Background jobs | `jobs` collection in MongoDB, claimed with atomic leases | Jobs commit in the same transaction as the event change, and survive restarts |
| Realtime | `python-socketio` with the Redis manager | Works across processes (fixes problem 8) |
| Email | SMTP adapter: Mailpit locally, any provider in production | No vendor lock-in |
| Push | Web Push with VAPID keys and a service worker | No Firebase needed for browsers |
| Frontend | React, TypeScript, Vite, TanStack Query, React Router, Tailwind, Recharts | Conventional choices |

MongoDB must run as a replica set, even locally, because transactions need it.

### Repository layout

```
backend/
  app/
    main.py  worker.py
    core/            config, security, db, tenancy, jobs
    models/          Beanie documents
    api/v1/          routers
    services/        events, audience, notifications, reminders, analytics, sync
    connectors/      base.py, workday_raas.py
    channels/        base.py, email.py, in_app.py, web_push.py
    recommender/     graph.py, nodes.py, embeddings.py
    templates/       email templates
  tests/
mock_workday/
frontend/src/        admin/  portal/  shared/  sw.ts
docker-compose.yml   mongo (replica set), redis, mailpit, ollama, mock_workday, api, worker, frontend
docs/PLAN.md  docs/workday-setup.md
```

### Tenancy and access

- Every document except `organizations` has an `org_id`. Repositories take it from the verified session, never from request input, and compound indexes start with it.
- A test suite calls every endpoint with another organization's IDs and expects 404.
- Roles: `platform_admin` (creates organizations), `org_admin` (settings, Workday, events, analytics), `event_manager` (events, analytics), `employee`.
- Sign-in: admins use password (Argon2); employees use an emailed single-use link, since Workday supplies their address. Single sign-on (OIDC) per organization comes in Phase 7.
- Sessions use short-lived access tokens and rotating refresh tokens in HttpOnly cookies, with CSRF protection.
- Workday secrets are encrypted at rest with a key held outside the database, and never returned by the API.

## 5. Data models

| Collection | Main fields | Key indexes |
|---|---|---|
| `organizations` | name, slug, timezone, branding, default reminder offsets, matching threshold | unique `slug` |
| `workday_connections` | token URL, report URL, client ID, encrypted secrets, schedule, status | unique `org_id` |
| `sync_runs` | type, status, counts, errors, timestamps | `org_id, started_at` |
| `users` | external_id, email, name, role, department, location, timezone, `workday_tags`, `self_tags`, groups, active, embedding, profile_hash | unique `org_id, external_id`; unique `org_id, email` |
| `tags` | name, kind (skill / interest / group), aliases | unique `org_id, kind, name` |
| `events` | title, description, category, tags, venue or online URL, `starts_at`, `ends_at`, timezone, capacity, audience rules, reminder offsets, status, `schedule_version`, embedding | `org_id, status, starts_at` |
| `event_responses` | user, event, response (interested / going / declined) | unique `event_id, user_id` |
| `attendance` | user, event, check-in method, time | unique `event_id, user_id` |
| `preferences` | channel × message-type settings, muted tags, quiet hours | unique `user_id` |
| `push_subscriptions` | user, endpoint, keys, user agent | unique `endpoint` |
| `notifications` | user, event, type, title, body, reason, `read_at` | `user_id, created_at` |
| `deliveries` | notification, channel, status, attempts, provider ID, error, timestamps | unique `dedupe_key` |
| `engagement_events` | type, user, event, delivery, channel, timestamp, suspected bot | `org_id, event_id, type` |
| `recommendations` | user, event, score, reason, model version | unique `user_id, event_id` |
| `jobs` | type, payload, `run_at`, status, lease, attempts, dedupe key | `status, run_at`; unique `dedupe_key` |
| `audit_logs` | actor, action, target, time | `org_id, created_at` |

Dates are stored in UTC, with the event's timezone name kept alongside.

Event states: `draft → published → completed`, with `cancelled` reachable from `published`.

## 6. Notifications and reminders

### Message types

| Type | Trigger | Audience |
|---|---|---|
| Announcement | Publish | Matched audience |
| Reminder | 7 days and 24 hours before start (editable per event) | Interested or Going |
| Starting now | Start time (optional) | Going |
| Changed | Time or venue edited | Interested or Going |
| Cancelled | Cancelled | Interested or Going |

### Delivery flow

1. Publishing sets the event status and inserts an `announce` job plus reminder jobs in one transaction.
2. The worker resolves the audience and applies preferences, mutes and unsubscribes.
3. It creates one `notification` per person and one `delivery` per allowed channel.
4. Channel adapters send, retrying temporary failures with backoff up to 5 attempts, then mark the delivery failed.
5. Permanent failures clean up: HTTP 404/410 removes a push subscription; a hard bounce suppresses that email address.

### Rules that prevent wrong sends

- **Duplicates:** the delivery key is `event + user + type + offset + schedule_version + channel`, with a unique index. A crash between a provider accepting a message and the database update can still cause a rare repeat.
- **Rescheduling:** increases `schedule_version`, which makes old reminder jobs no-ops, and creates new ones.
- **Late publishing:** an offset that has already passed is skipped. An event published 3 days ahead sends only the 24-hour reminder.
- **Late interest:** reminder audiences are resolved at send time, so someone who clicks Interested five days ahead still gets the 24-hour reminder.
- **Quiet hours:** email and push wait until quiet hours end in the employee's timezone, unless that would be after the event starts. In-app is immediate.
- **Push permission:** requested only after the employee clicks "Enable push". On iOS, web push needs the site added to the home screen, so the UI explains this.

### Unsubscribe

- Every email has a visible unsubscribe link plus `List-Unsubscribe` and `List-Unsubscribe-Post` headers (RFC 8058 one-click).
- The one-click endpoint accepts POST with a signed token and no sign-in. The visible link opens a confirmation page, so link scanners cannot unsubscribe people.
- Unsubscribing applies to a channel or message type and records which event prompted it.

## 7. AI recommendations with LangGraph

A local model cannot realistically run once per employee per event: 10,000 employees at 2 seconds each is over 5 hours. So the language model runs **once per event**, and fast scoring handles people.

```mermaid
flowchart LR
  A[Load event] --> B[LLM: suggest tags<br/>and topic summary]
  B --> C[Validate tags against<br/>org tag list]
  C --> D[Embed event]
  D --> E[Apply hard filters]
  E --> F[Score employees]
  F --> G[Threshold + exploration]
  G --> H[Build reasons]
  H --> I[Save recommendations]
```

- **Hard filters:** organization, active, admin audience rules, mutes. These are plain code and never delegated to the model.
- **Score:** `0.45 tag overlap + 0.30 embedding similarity + 0.20 past engagement + 0.05 freshness`. Weights are configurable starting values, to be tuned on real data. Employees without history have the engagement weight redistributed.
- **Engagement signal:** attended > going > clicked > ignored, decaying over time.
- **Exploration:** about 5% of the audience is drawn from just below the threshold, so people are not locked into past interests.
- **Reasons** come from templates using real matches ("Because you listed Python"), so they are always true.
- **Admin control:** suggested tags and the audience preview (count plus sample with reasons) are shown before publishing. Admins can edit both, or choose everyone or specific groups.
- **Employee feed:** the same scoring ranks upcoming events for each person, refreshed nightly and when their profile changes.
- **Failure handling:** if Ollama is unavailable, matching uses tags and engagement only. Publishing is never blocked.
- **Models:** set by environment variable; start with `nomic-embed-text` for embeddings and an 8B-class instruct model. Re-embed only when the profile or event hash changes.
- **Vector search:** in-memory NumPy per organization, behind an interface that allows a vector index later.
- **Privacy:** only tags and job context are used. No protected characteristics are imported, and the model never sees names or emails.

## 8. Engagement tracking and analytics

| Metric | Definition |
|---|---|
| Delivered | Accepted by the provider, minus bounces |
| Click rate | Unique employees who clicked ÷ unique employees delivered to, per channel |
| Interest rate | Interested or Going ÷ employees notified |
| Attendance rate | Checked in ÷ Going; walk-ins shown separately |
| Unsubscribes | Opt-outs by channel, message type and originating event |

- **Clicks:** links go through `/t/{signed_token}`. The destination is looked up server-side from the delivery, which avoids open redirects. Very fast or known-scanner clicks are flagged and excluded by default.
- **Opens:** not used as a headline metric, because mail clients that preload images make them unreliable.
- **Attendance:** QR code or short code at the venue (sign-in required), manual marking, or CSV import. Online events can check in through the join link.
- **Dashboard:** summary tiles; funnel (notified → clicked → interested → attended); trends; channel comparison; per-event table; top tags; CSV export; date, category and department filters.
- **Small groups:** breakdowns with fewer than 5 employees are hidden. Per-person detail is limited to the attendance list.

## 9. API and screens

All routes are under `/api/v1`.

| Area | Endpoints |
|---|---|
| Auth | `POST /auth/login`, `/auth/magic-link`, `/auth/verify`, `/auth/refresh`, `/auth/logout` |
| Organizations | `POST /orgs`, `GET/PATCH /org` |
| Workday | `GET/PUT /workday/connection`, `POST /workday/test`, `POST /workday/sync`, `GET /workday/sync-runs` |
| Events | CRUD on `/events`; `POST /events/{id}/publish`, `/cancel`, `/suggest-tags`, `/audience-preview` |
| Participation | `PUT /events/{id}/response`, `POST /events/{id}/check-in`, `POST /events/{id}/attendance/import` |
| Employee | `GET /me/feed`, `GET/PATCH /me/profile`, `GET/PUT /me/preferences`, `GET /me/notifications`, `POST /me/notifications/{id}/read`, `POST/DELETE /me/push-subscriptions` |
| Analytics | `GET /analytics/overview`, `/analytics/events/{id}`, `/analytics/export` |
| Public | `GET /t/{token}`, `GET/POST /unsubscribe/{token}`, `POST /webhooks/email/{provider}` (signature checked) |

- **Admin screens:** overview; event list; event editor (details, date, time and timezone, audience, reminders, preview); event detail with check-in; employees and tags; Workday settings with sync history; organization settings; analytics.
- **Employee screens:** recommended events; event page; notification centre; interests; notification preferences.

## 10. Implementation phases (Plan 3)

Each phase ends with working, tested software.

### Phase 0: Foundation
- [x] Copy this plan to `docs/PLAN.md`
- [x] Tag the current commit `legacy-node`, then remove the Node files
- [x] Scaffold `backend/`, `frontend/`, `mock_workday/`, `docker-compose.yml`, `.env.example`
- [x] Add linting, type checks, pytest, Vitest and CI
- [x] Rewrite the README

**Done when:** `docker compose up` starts everything and CI passes.  
**Still to confirm:** the compose stack and the CI workflow have not been run yet.

### Phase 1: Organizations, sign-in, events
- [x] Models, indexes, tenancy layer, roles, audit log
- [x] Admin password and employee magic-link sign-in, with rate limits
- [x] Event and category CRUD, state transitions
- [x] Admin shell, event list and editor

**Done when:** an admin can create a draft event and cross-organization tests pass. Both are met.

### Phase 2: Workday sync
- [x] Mock server and seed data
- [x] RaaS connector, encrypted credentials, job runner with leases
- [x] Sync rules from section 3, tag aliases
- [x] Workday settings and employee screens; `docs/workday-setup.md`

**Done when:** 500 mock employees sync, a second run changes nothing, and leavers are deactivated safely. All three are met against the mock server.

### Phase 3: Notifications and reminders
- [x] Tag-based audience matching and preview
- [x] Publish flow, notifications, deliveries, retries
- [x] In-app channel, email channel, web push with service worker
- [x] Reminders, reschedule, cancel, quiet hours
- [x] Employee portal: events, RSVP, notification centre, preferences, unsubscribe

**Done when:** publishing reaches matched users on all three channels, and 7-day reminders go only to those interested. **This is the first usable release.**

Both are met. How it differs from sections 4 and 6:

- Push encryption is about 60 lines on top of `cryptography`, checked against the example in RFC 8291, instead of `pywebpush`, which brings in two more HTTP clients.
- In-app has no on/off switch. The notification list is the record of everything sent, so people switch off email and push only.
- A change notice waits one minute, so several quick edits make one message.
- Not built yet: alerts to admins about failed deliveries (Phase 7). Counts are shown on each event.

### Phase 4: Tracking and attendance
- [x] Signed click links, bot filtering, bounce webhooks
- [x] QR and code check-in, manual marking, CSV import

How it differs from sections 5 and 8:

- Attendance has its own collection instead of `attended_at` on responses, so people who come without answering are recorded too.
- Check-in is open from one hour before the event until one hour after it. Managers can record attendance later as well.
- Clicks within 5 seconds of delivery, or from a known scanner, are stored but marked as suspected bots and left out of the counts.
- Bounce webhooks exist for SendGrid and Mailgun. They follow the providers' documentation but have not received a real report yet. Check one before relying on them.

### Phase 5: Analytics dashboard
- [x] Aggregations, charts, filters, export, small-group hiding

**Done when:** dashboard figures match hand-calculated totals from a fixture dataset.

Met, see `backend/tests/test_analytics.py`. How it differs from sections 4, 8 and 9:

- The date filter goes by the day an event starts. Cancelled events are left out.
- People are counted once per event, so someone told about three events counts three times.
- Attendance rate only looks at events that have started, so upcoming ones do not lower it.
- The charts are small components of our own instead of Recharts, which is a large dependency for bars and one line chart.
- There is no `/analytics/events/{id}`; each event's own page shows its figures.
- If only a few people would be hidden in all, the next smallest department is hidden too, because the total would give them away. Comparing different filters can still narrow a small group down, so this protects against accidents, not against a determined event manager.

### Phase 6: AI recommendations
- [x] Ollama client, embeddings, LangGraph graph with fallback
- [x] Tag suggestions in the editor, reasons, ranked feed
- [x] Offline comparison with tag-only matching (precision at 10)

**Done when:** it beats tag-only matching on the labelled seed data, and publishing works with Ollama stopped.

Both are met. `python -m app.recommender.evaluate`, on the 16 events not used for choosing limits:

| | Precision at 10 |
|---|---|
| Tags only | 0.316 |
| Recommended | 0.383 |
| Best possible | 0.411 |

The suggested tag was right for 13 of those 16 events. The events, people and labels are made up and were labelled by the recommender's author, so these numbers show that the method works, not how well it does for a real company. Measure again once there are real answers.

How it differs from section 7:

- **The model's guesses alone never send a message.** Only about half of the tags it finds related are right. A recommended announcement therefore goes to people who share a tag or liked similar events, plus about 5% to try it out on, whom the model picks. Related events do appear in people's own "For you" list, where a wrong guess costs nothing.
- It is a third audience choice in the editor. "Matching a tag" stays the default.
- LangGraph runs the tag suggestions, where steps depend on what is available: chat model, then embeddings, then plain words. Scoring people is ordinary code. LangGraph's cloud tracing is switched off in code.
- Tag names are embedded, not people. Nothing about a person is sent to the model, and group names (such as New Parents) are left out altogether.
- Scores are worked out when a page or message needs them, so there is no `recommendations` collection. Vectors are kept in `text_vectors`.
- Freshness is not scored. Among events that suit equally well, the next one comes first.
- Clicks count only in a person's own list, because an audience preview could otherwise show managers who opened what.

### Phase 7: Production readiness
- [x] OIDC single sign-on per organization
- [x] Data export, deletion and retention settings
- [x] Structured logs, metrics, alerts for failed syncs and deliveries, backups
- [x] Load test: 10,000 employees, one publish
- [x] Security review
- [ ] Validate against a real Workday tenant before the first customer

The last item needs a tenant, which we do not have. Do it before the first customer.

- Single sign-on has been tried only with a fake provider, not with Entra ID, Okta or Google.
- The load test and its results are in [operations.md](operations.md); the review is in [security.md](security.md). The review was our own, not an independent one.
- Deleting a whole organization and exporting one are commands, not screens.
- The production images and compose file have not been run. The same nginx configuration was tried with nginx outside Docker.

### Data migration
If the old database matters, a one-off script can import categories and events (`venu` → `venue`). Old users are not imported, because their passwords are plain text. Any existing desktop client using the `join` and `new_event` socket messages will stop working.

## 11. Verification

**Automated:** unit tests for scoring, preferences, reminder times (including daylight-saving changes) and tokens; integration tests against real MongoDB and Redis containers with an injectable clock; Playwright for the main journeys.

**End to end:**

1. Run `docker compose up`, then the seed command. Sign in as the demo admin.
2. Connect to the mock Workday, test the connection and sync. Expect 500 employees.
3. Create an event 10 days ahead tagged "Python". Check the audience preview, then publish.
4. Confirm the email in Mailpit (`localhost:8025`), the live in-app notification and the browser push.
5. As an employee, follow the email link and choose Interested.
6. Advance the test clock to 7 days before. Only interested employees get one reminder each. Restart the worker and confirm there are no duplicates.
7. Reschedule the event. Confirm the change notice, and that old reminders do not fire.
8. Check in by code, then unsubscribe another employee by email link.
9. Confirm analytics show the click, attendance and unsubscribe.
10. Stop Ollama, publish another event, and confirm it still sends.
11. Repeat with a second organization and confirm neither can see the other's data.

## 12. Risks

| Risk | Response |
|---|---|
| The mock differs from a real Workday tenant | Fixed report contract, isolated connector, real-tenant validation before launch |
| Customers do not record interests or groups in Workday | Employees add interests in the portal; skills and department still match |
| Employees get too many messages | Audience preview, per-person weekly announcement cap (default 5), preferences |
| Emails land in spam | SPF, DKIM and DMARC per sending domain; bounce suppression |
| Local model is slow or poor | One call per event, admin review of tags, tag-only fallback |
| Privacy concerns about employee data | Minimal fields, hidden small groups, retention limits, local AI |
