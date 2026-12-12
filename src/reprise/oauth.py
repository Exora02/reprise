"""Browser login for Spotify and TIDAL (OAuth 2.0 authorization code with PKCE).

Reprise runs the flow on its own web server: the service sends you back to
http://127.0.0.1:<port>/callback, which both services accept for local apps.
Minim then only receives the finished tokens.
"""

from __future__ import annotations

import base64
import hashlib
import secrets
from datetime import datetime, timedelta
from urllib.parse import urlencode

import httpx


def start(authorize_url: str, client_id: str, redirect_uri: str, scopes: list[str]) -> tuple[str, str, str]:
    """Returns (url to open, state, code verifier)."""
    verifier = secrets.token_urlsafe(64)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    state = secrets.token_urlsafe(24)
    query = urlencode({"response_type": "code", "client_id": client_id, "redirect_uri": redirect_uri,
                       "scope": " ".join(scopes), "state": state,
                       "code_challenge_method": "S256", "code_challenge": challenge})
    return f"{authorize_url}?{query}", state, verifier


def finish(token_url: str, client_id: str, code: str, verifier: str, redirect_uri: str) -> dict:
    """Trade the code for tokens, in the form Minim's clients accept."""
    resp = httpx.post(token_url, timeout=30, data={
        "grant_type": "authorization_code", "code": code, "redirect_uri": redirect_uri,
        "client_id": client_id, "code_verifier": verifier})
    if resp.status_code >= 400:
        raise RuntimeError(f"{resp.status_code} from the login server: {resp.text[:300]}")
    body = resp.json()
    # Minim compares expiry with the local naive clock, so store it that way.
    expires = datetime.now() + timedelta(seconds=int(body.get("expires_in", 3600)) - 60)
    return {"access_token": body["access_token"], "refresh_token": body.get("refresh_token"),
            "expires_at": expires.strftime("%Y-%m-%dT%H:%M:%SZ")}


class BrowserLogin:
    """Login through the service's own page (Spotify, TIDAL). Subclasses set `oauth`."""

    oauth: dict
    callback = "/callback"

    @classmethod
    def start_login(cls, form: dict, port: int) -> tuple[str, dict]:
        # Spotify accepts plain http only on a loopback IP, so 127.0.0.1 (not localhost).
        redirect = f"http://127.0.0.1:{port}{cls.callback}"
        url, state, verifier = start(cls.oauth["authorize"], form["client_id"], redirect, cls.oauth["scopes"])
        return url, {"state": state, "verifier": verifier, "redirect": redirect, "client_id": form["client_id"]}

    @classmethod
    def finish_login(cls, query: dict, ctx: dict) -> tuple[dict, dict]:
        """Returns (settings to keep, tokens)."""
        if query.get("error"):
            raise RuntimeError(query.get("error_description") or query["error"])
        tokens = finish(cls.oauth["token"], ctx["client_id"], query["code"], ctx["verifier"], ctx["redirect"])
        return {"client_id": ctx["client_id"]}, tokens
