# Security review

[← Docs](README.md) · [Project page](../README.md)

A review of our own code on 14 December 2026. It is not an independent audit or a penetration test; get one before handling a customer's employee data.

## Fixed in this review

| Problem | Fix |
|---|---|
| The server's access log recorded full paths, including unsubscribe and click tokens | Replaced by our own log that names the route only |
| The sign-in limit of 100 per address would lock out an office that shares one, and behind a proxy everyone shares it | Configurable, 300 by default; the production web server passes on the visitor's address |
| Interactive API pages were on in production | Switched off there |
| No security headers, and only a development web server | Headers on every API answer; production nginx with a content security policy |
| Saving single sign-on showed no confirmation the first time | Fixed |

## In place

- Every private endpoint needs a session, and another organization's IDs give 404 (`backend/tests/test_access.py`).
- Passwords are hashed with Argon2. Link and refresh tokens are stored hashed. Cookies are HttpOnly and SameSite, with a CSRF token on every change.
- Workday and single sign-on secrets are encrypted per organization and never returned.
- Addresses that customers enter cannot point inside our network: Workday and push are limited to known domains, single sign-on to public https addresses.
- Single sign-on uses PKCE, checks signature, issuer, audience, expiry and nonce, ties the answer to the browser that asked, and remembers each person's ID at the provider. It can never sign in a platform admin.
- CSV exports cannot carry spreadsheet formulas.
- `pip-audit` and `npm audit` found no known vulnerabilities on the date above. CI runs both.

## Accepted risks and gaps

- There is no second sign-in factor for passwords. Organizations that need one should use single sign-on.
- An organization's admin chooses its sign-in provider, and so could sign in as any non-platform user of that organization. Changes are recorded in the audit log.
- Requiring single sign-on does not end sessions that already exist; they expire within 14 days. Deactivating a person ends theirs at once.
- Ten wrong passwords lock that account's password sign-in for 15 minutes, which someone could do on purpose.
- The bundled MongoDB and Redis have no passwords and rely on the private container network.
- Keys live in `.env.production`. Use a secrets manager if you have one.
- The Docker images and the production compose file have not been run by us, and Workday has only been tested against the mock server.
