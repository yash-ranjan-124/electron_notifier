<p align="center">
  <img src="docs/images/banner.svg" alt="Event Notifier: the right people hear about the right events" width="100%">
</p>

<p align="center">
  <a href="https://github.com/yash-ranjan-124/electron_notifier/actions/workflows/ci.yml"><img src="https://github.com/yash-ranjan-124/electron_notifier/actions/workflows/ci.yml/badge.svg" alt="CI status"></a>
  <img src="https://img.shields.io/badge/Python-3.13-3776AB?logo=python&logoColor=white" alt="Python 3.13">
  <img src="https://img.shields.io/badge/FastAPI-009688?logo=fastapi&logoColor=white" alt="FastAPI">
  <img src="https://img.shields.io/badge/React-TypeScript-61DAFB?logo=react&logoColor=black" alt="React and TypeScript">
  <img src="https://img.shields.io/badge/MongoDB-47A248?logo=mongodb&logoColor=white" alt="MongoDB">
  <img src="https://img.shields.io/badge/AI-runs%20locally-7C3AED" alt="AI runs locally">
</p>

<p align="center">
  <a href="#-quick-start">Quick start</a> ·
  <a href="#-screens">Screens</a> ·
  <a href="docs/user-guide.md">User guide</a> ·
  <a href="#-how-it-works">How it works</a> ·
  <a href="docs/README.md">All docs</a>
</p>

---

Company events often go out as one email to everybody, and most people learn to ignore it. **Event Notifier** reads each employee's skills, interests and groups from Workday, tells only the people an event suits, reminds those who said yes, and shows organizers what worked.

<p align="center">
  <img src="docs/images/analytics-top.png" alt="Analytics screen with invitations, click, interest and attendance rates and a weekly trend" width="90%">
</p>

<sub>All screenshots show made-up demo data from the included mock Workday.</sub>

## ✨ What you get

| | |
|---|---|
| 🔄 **Workday sync** | Employees, departments, skills, interests and groups, kept up to date. Leavers are deactivated safely |
| 🎯 **Targeted announcements** | By tag, department and location, with a count and sample before you publish |
| 📬 **Three channels** | Email, live in-app messages and browser push, each person choosing what they get |
| ⏰ **Reminders** | Only to people who answered Going or Interested. Changes and cancellations too |
| ✅ **Check-in** | QR code, typed code, online link, by hand or from a list |
| 📊 **Analytics** | Clicks, interest, attendance and unsubscribes, with filters and CSV export |
| 🤖 **Local AI** | Suggests tags and ranks each person's list. No employee data leaves your servers |
| 🏢 **Many organizations** | Each sees only its own data, with its own single sign-on and retention period |

## 🚀 Quick start

Requires Docker.

```sh
git clone https://github.com/yash-ranjan-124/electron_notifier.git
cd electron_notifier
docker compose up --build
docker compose exec api python -m app.cli seed-demo   # in a second terminal, once
```

Open **http://localhost:5173** and sign in:

| Organization | Email | Password |
|---|---|---|
| `demo` | `admin@example.com` | `demo-password` |

| Service | Address |
|---|---|
| Web app | http://localhost:5173 |
| Test inbox (Mailpit), where the emails land | http://localhost:8025 |
| API docs | http://localhost:8000/docs |
| Mock Workday | http://localhost:8100/docs |

## 🧭 Your first event in five steps

1. **Connect Workday.** Open **Workday** and enter the mock server's details. 500 sample employees arrive.

   | Field | Value |
   |---|---|
   | Token address | `http://mock-workday:8100/ccx/oauth2/demo/token` |
   | Report address | `http://mock-workday:8100/ccx/service/customreport2/demo/isu/Event_Notifier` |
   | Client ID, client secret, refresh token | `mock-client`, `mock-secret`, `mock-refresh-token` |

2. **Create an event** with the tag `Python`. The editor tells you how many people would hear about it.
3. **Publish.** Emails appear in Mailpit, and open browsers update at once.
4. **Be an employee.** Open a link from one of those emails in a private window, ask for a sign-in link, and answer **Going**.
5. **See what happened** on the event's page and under **Analytics**.

## 🖼 Screens

### For organizers

<table>
<tr>
<td width="50%"><img src="docs/images/editor.png" alt="Event editor with suggested tags and audience preview"><br><b>Write an event.</b> Suggested tags, and who would be told</td>
<td width="50%"><img src="docs/images/event-activity.png" alt="A published event with its delivery and response figures"><br><b>Follow it.</b> Who was told, who answered, what was sent</td>
</tr>
<tr>
<td><img src="docs/images/attendance.png" alt="Attendance screen with a QR code and a typed check-in code"><br><b>Check people in</b> with a QR code or a short code</td>
<td><img src="docs/images/employees.png" alt="Employee list with skills, roles and access"><br><b>Your people,</b> as Workday knows them</td>
</tr>
</table>

### For employees

<table>
<tr>
<td width="62%"><img src="docs/images/feed.png" alt="Personal event list saying why each event is shown"><br><b>For you.</b> Every suggestion says why it is there</td>
<td width="38%" align="center"><img src="docs/images/phone.png" alt="The event list on a phone" width="260"><br><b>Works on a phone</b></td>
</tr>
<tr>
<td><img src="docs/images/email.png" alt="An announcement email with a button to respond and an unsubscribe link"><br><b>The email.</b> One button to answer, one link to stop</td>
<td align="center"><img src="docs/images/preferences.png" alt="Interests and message settings" width="260"><br><b>Full control</b> of channels and quiet hours</td>
</tr>
</table>

## ⚙ How it works

```mermaid
flowchart LR
  WD[(Workday report<br/>or mock)] -->|employees and skills| W
  subgraph Backend
    API[FastAPI<br/>+ Socket.IO]
    W[Worker<br/>sync · matching<br/>reminders · delivery]
  end
  UI[React app<br/>organizer + employee] <--> API
  API <--> DB[(MongoDB)]
  W <--> DB
  API <--> R[(Redis)]
  W --> R
  W -.optional.-> OL[Ollama<br/>local AI]
  W --> M[📧 Email]
  W --> P[🔔 Browser push]
```

**From "Publish" to a full room:**

```mermaid
sequenceDiagram
  autonumber
  actor O as Organizer
  participant S as Event Notifier
  actor E as Employee
  O->>S: Publish event
  S->>S: Pick the audience, apply preferences
  S->>E: Announcement (email, push, in app)
  E->>S: Going
  S->>E: Reminder, 7 days and 1 day before
  E->>S: Scan the QR code at the venue
  S->>O: Attendance and analytics
```

**Who gets told** is decided in plain code, in this order:

```text
active people in this organization
  → in the chosen departments and locations
  → who share a tag (optionally also: liked similar events, plus a few to try it out on)
  → minus muted tags and unsubscribes
  → at most 5 new-event emails or pushes a week; further ones wait in the app
```

The AI model alone never sends anyone a message. It suggests tags for the organizer to accept and ranks each person's own list.

## 🔌 API example

Everything the web app does goes through `/api/v1`. Sign in, then send the CSRF cookie back as a header on anything that changes data:

```sh
curl -c jar -H "Content-Type: application/json" \
  -d '{"organization":"demo","email":"admin@example.com","password":"demo-password"}' \
  http://localhost:5173/api/v1/auth/login

CSRF=$(awk '$6=="csrf_token"{print $7}' jar)

curl -b jar -H "X-CSRF-Token: $CSRF" -H "Content-Type: application/json" \
  -d '{"title":"Python meetup","tags":["Python"],"venue":"Room 4",
       "starts_at_local":"2027-03-10T17:00","ends_at_local":"2027-03-10T19:00",
       "timezone":"Asia/Kolkata","reminder_minutes":[10080,1440]}' \
  http://localhost:5173/api/v1/events
```

It returns the draft with its `id` and `version`; `POST /api/v1/events/{id}/publish` with `{"version": 1}` sends it.

## 🤖 AI (optional)

```sh
docker compose --profile ai up --build
docker compose exec ollama ollama pull nomic-embed-text   # 0.3 GB, compares texts
docker compose exec ollama ollama pull qwen3:4b           # 2.5 GB, suggests tags
```

Everything works without it: matching then uses tags and past events. Other models can be set with `OLLAMA_EMBED_MODEL` and `OLLAMA_CHAT_MODEL`. After a change, run `python -m app.recommender.evaluate` in `backend/`, because the limits in `app/recommender/scoring.py` fit one embedding model.

## 🛠 Develop

Requires [uv](https://docs.astral.sh/uv/) and Node 24 or later. Copy `.env.example` to `.env`, then start the databases and test inbox with `docker compose up mongo redis mailpit`. Outside Docker, use `localhost` instead of `mock-workday` in the addresses above.

```sh
cd backend
uv run uvicorn app.main:app --reload   # API
uv run python -m app.worker            # worker
uv run pytest                          # needs MongoDB and Redis; add -m "not integration" without them
uv run ruff check . && uv run mypy

cd mock_workday && uv run uvicorn main:app --port 8100

cd frontend && npm install && npm run dev
npm test && npm run lint && npm run build
```

```text
backend/        API, worker, tests
frontend/       organizer screens and employee portal
mock_workday/   a stand-in for a Workday tenant
docs/           guides, plan and screenshots
e2e/            browser tests (see e2e/README.md)
scripts/        backup and restore
```

## 🚢 Production and security

- **Run it for real:** [docs/operations.md](docs/operations.md)
- **What was checked, and what was not:** [docs/security.md](docs/security.md)
- **Connect a real Workday tenant:** [docs/workday-setup.md](docs/workday-setup.md)

## 📍 Project status

All [planned phases](docs/PLAN.md) are built. Not yet tried:

- a real Workday tenant (only the included mock)
- a real single sign-on provider such as Entra ID, Okta or Google
- the production compose file
- bounce reports from a real email provider

The security review was our own, not an independent audit.

## 🕰 Previous version

The original Node and Socket.IO prototype is at the [`legacy-node`](https://github.com/yash-ranjan-124/electron_notifier/tree/legacy-node) tag.

## 📄 License

[MIT](LICENSE) © 2026 Yashasvi Ranjan
