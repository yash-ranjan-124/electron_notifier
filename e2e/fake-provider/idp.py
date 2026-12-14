"""A tiny OpenID Connect provider for the browser tests. It trusts anyone: never deploy."""

import base64
import hashlib
import html
import json
import os
import secrets
import time
from urllib.parse import parse_qs, urlencode

import jwt
import uvicorn
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse

ISSUER = os.getenv("ISSUER", "http://localhost:9000")
CLIENT_ID = "event-notifier"
KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
CODES: dict[str, tuple[str, str, str]] = {}

app = FastAPI()


@app.get("/.well-known/openid-configuration")
def discovery() -> dict[str, str]:
    return {
        "issuer": ISSUER,
        "authorization_endpoint": f"{ISSUER}/authorize",
        "token_endpoint": f"{ISSUER}/token",
        "jwks_uri": f"{ISSUER}/keys",
    }


@app.get("/keys")
def keys() -> dict[str, list[dict[str, object]]]:
    public = json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(KEY.public_key()))
    return {"keys": [public | {"kid": "k", "use": "sig"}]}


@app.get("/authorize", response_class=HTMLResponse)
def authorize(request: Request) -> str:
    hidden = "".join(
        f'<input type="hidden" name="{html.escape(name)}" value="{html.escape(value)}">'
        for name, value in request.query_params.items()
    )
    return (
        f'<h1>Fake provider</h1><form action="/approve">{hidden}'
        '<label>Email <input name="email"></label> <button>Sign in</button></form>'
    )


@app.get("/approve")
def approve(
    email: str, state: str, nonce: str, redirect_uri: str, code_challenge: str
) -> RedirectResponse:
    code = secrets.token_urlsafe(8)
    CODES[code] = (email, nonce, code_challenge)
    return RedirectResponse(f"{redirect_uri}?{urlencode({'code': code, 'state': state})}", 303)


@app.post("/token")
async def token(request: Request) -> JSONResponse:
    form = {name: values[0] for name, values in parse_qs((await request.body()).decode()).items()}
    email, nonce, challenge = CODES.pop(form["code"])
    digest = hashlib.sha256(form["code_verifier"].encode()).digest()
    if base64.urlsafe_b64encode(digest).rstrip(b"=").decode() != challenge:
        return JSONResponse({"error": "invalid_grant"}, 400)
    now = int(time.time())
    claims = {
        "iss": ISSUER,
        "aud": CLIENT_ID,
        "sub": f"sub-{email}",
        "email": email,
        "email_verified": True,
        "nonce": nonce,
        "iat": now,
        "exp": now + 300,
    }
    id_token = jwt.encode(claims, KEY, "RS256", headers={"kid": "k"})
    return JSONResponse({"id_token": id_token, "access_token": "unused", "token_type": "Bearer"})


if __name__ == "__main__":
    uvicorn.run(app, host=os.getenv("HOST", "127.0.0.1"), port=9000, log_level="warning")
