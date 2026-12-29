"""
The Google half of signing in: building the authorization URL and turning the
code Google sends back into a verified identity.

Authorization-code flow with PKCE. Two things guard it:

- `state`, returned by Google unchanged and compared against a value kept in a
  short-lived cookie, so a callback the person did not start is refused (CSRF).
- `code_verifier` (PKCE), so a code intercepted in the redirect is useless
  without the secret this server kept.

The ID token's signature is not checked here, and that is deliberate rather
than an omission: it is read from the response of a direct, server-to-server
HTTPS call to Google's token endpoint, authenticated with this client's
secret. Google's own documentation treats a token obtained that way as
trusted. What is checked is that its `aud` is this client and its `iss` is
Google, so a token minted for a different application cannot be replayed here.
Any flow that received an ID token from somewhere else would have to verify
the signature against Google's JWKS.
"""

from __future__ import annotations

import base64
import hashlib
import json
import secrets
import time
import urllib.error
import urllib.parse
import urllib.request

import config

AUTH_ENDPOINT = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_ENDPOINT = "https://oauth2.googleapis.com/token"
ISSUERS = ("https://accounts.google.com", "accounts.google.com")
SCOPES = "openid email profile"
STATE_COOKIE = "ra_oauth_state"
STATE_TTL_S = 600


class GoogleAuthError(RuntimeError):
    pass


def redirect_uri() -> str:
    return f"{config.PUBLIC_APP_URL}/api/auth/google/callback"


def _b64url(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode().rstrip("=")


def start() -> tuple[str, str]:
    """(url to send the person to, the cookie value that must come back)."""
    if not config.google_oauth_configured():
        raise GoogleAuthError("Google sign-in is not configured on this server.")
    state = _b64url(secrets.token_bytes(24))
    verifier = _b64url(secrets.token_bytes(32))
    challenge = _b64url(hashlib.sha256(verifier.encode()).digest())
    params = {
        "client_id": config.GOOGLE_CLIENT_ID,
        "redirect_uri": redirect_uri(),
        "response_type": "code",
        "scope": SCOPES,
        "state": state,
        "code_challenge": challenge,
        "code_challenge_method": "S256",
        # Ask for the account chooser rather than silently reusing whichever
        # Google account the browser happens to be signed in to.
        "prompt": "select_account",
    }
    cookie = json.dumps({"state": state, "verifier": verifier, "issued": int(time.time())})
    return f"{AUTH_ENDPOINT}?{urllib.parse.urlencode(params)}", _b64url(cookie.encode())


def _read_cookie(value: str | None) -> dict:
    if not value:
        raise GoogleAuthError("This sign-in did not start here. Try again.")
    try:
        padded = value + "=" * (-len(value) % 4)
        data = json.loads(base64.urlsafe_b64decode(padded.encode()).decode())
        state, verifier, issued = data["state"], data["verifier"], int(data["issued"])
    except Exception as exc:
        raise GoogleAuthError("This sign-in did not start here. Try again.") from exc
    if not (isinstance(state, str) and state.isascii() and isinstance(verifier, str) and verifier):
        raise GoogleAuthError("This sign-in did not start here. Try again.")
    if time.time() - issued > STATE_TTL_S:
        raise GoogleAuthError("This sign-in took too long. Try again.")
    return {"state": state, "verifier": verifier}


def _post(url: str, fields: dict) -> dict:
    body = urllib.parse.urlencode(fields).encode()
    request = urllib.request.Request(
        url, data=body,
        headers={"Content-Type": "application/x-www-form-urlencoded",
                 "Accept": "application/json"})
    try:
        with urllib.request.urlopen(request, timeout=20) as response:
            return json.loads(response.read().decode())
    except urllib.error.HTTPError as exc:
        raise GoogleAuthError(f"Google refused the sign-in ({exc.code}).") from exc
    except ValueError as exc:
        raise GoogleAuthError("Google returned an unreadable response. Try again.") from exc
    except OSError as exc:
        raise GoogleAuthError("Could not reach Google to complete sign-in.") from exc


def _claims(id_token: str) -> dict:
    try:
        payload = id_token.split(".")[1]
        payload += "=" * (-len(payload) % 4)
        claims = json.loads(base64.urlsafe_b64decode(payload.encode()).decode())
        if not isinstance(claims, dict):
            raise ValueError("Expected an object")
        return claims
    except Exception as exc:
        raise GoogleAuthError("Google returned a sign-in token this server could not read.") from exc


def finish(code: str, state: str, cookie: str | None) -> dict:
    """
    Exchange the code and return {subject, email, email_verified, name}.

    Raises GoogleAuthError for anything that does not check out.
    """
    if not config.google_oauth_configured():
        raise GoogleAuthError("Google sign-in is not configured on this server.")
    kept = _read_cookie(cookie)
    if not code or not state or not state.isascii() or not secrets.compare_digest(state, kept["state"]):
        raise GoogleAuthError("This sign-in did not start here. Try again.")

    tokens = _post(TOKEN_ENDPOINT, {
        "client_id": config.GOOGLE_CLIENT_ID,
        "client_secret": config.GOOGLE_CLIENT_SECRET,
        "code": code,
        "code_verifier": kept["verifier"],
        "grant_type": "authorization_code",
        "redirect_uri": redirect_uri(),
    })
    id_token = tokens.get("id_token") if isinstance(tokens, dict) else None
    if not id_token:
        raise GoogleAuthError("Google did not return an identity for this sign-in.")

    claims = _claims(id_token)
    if claims.get("aud") != config.GOOGLE_CLIENT_ID:
        raise GoogleAuthError("That sign-in token was issued for a different application.")
    if not isinstance(claims.get("iss"), str) or claims["iss"] not in ISSUERS:
        raise GoogleAuthError("That sign-in token did not come from Google.")
    try:
        if int(claims.get("exp", 0)) < time.time():
            raise GoogleAuthError("That sign-in token has expired. Try again.")
    except (TypeError, ValueError, OverflowError) as exc:
        raise GoogleAuthError("That sign-in token has no valid expiry.") from exc

    verified = claims.get("email_verified")
    return {
        "subject": str(claims.get("sub") or ""),
        "email": str(claims.get("email") or ""),
        "email_verified": verified is True or str(verified).lower() == "true",
        "name": str(claims.get("name") or ""),
    }
