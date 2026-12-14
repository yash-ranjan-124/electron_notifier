# Browser tests

Two journeys in a real browser, against a running stack:

| Test | Covers |
|---|---|
| `announce.spec.ts` | Workday sync, publish, the email, signing in by link, answering, the live update |
| `sso.spec.ts` | Setting up single sign-on and signing in through it |

```sh
docker compose -f docker-compose.yml -f docker-compose.e2e.yml up --build --detach --wait
docker compose exec api python -m app.cli seed-demo

cd e2e
npm ci
npx playwright install chromium
npm test
```

They use the demo organization and add data to it, so never point them at real data.
Push messages are not covered: a headless browser has no push service.

To use another setup, set `E2E_BASE_URL`, `E2E_MAIL_URL` (a Mailpit), `E2E_WORKDAY_URL` (as the
API sees it), `E2E_ISSUER`, or `E2E_CHANNEL` (for example `msedge`).
