"""A small JSON API client shared by the Spotify, TIDAL and Qobuz adapters.

Replaces Minim: Reprise only needs a couple of dozen endpoints, and owning them avoids the library's
bugs (11 found during live tests) and its unreleased dependency. Every request is paced
(see _http.py). OAuth services renew their access token before it expires, or once after a 401.
"""

from __future__ import annotations

from datetime import datetime, timedelta

import httpx

from ._http import PacedTransport, Pacer

TIME_FORMAT = "%Y-%m-%dT%H:%M:%SZ"  # naive local time, as stored since 0.2.0


class ApiError(RuntimeError):
    """Starts with the HTTP status, so a transfer recognizes refusals (401, 403, 429) and stops."""


class Client:
    def __init__(self, base_url: str, rate: float, headers: dict | None = None):
        self.pacer = Pacer(rate)
        self.http = httpx.Client(base_url=base_url, headers=headers or {}, timeout=30,
                                 transport=PacedTransport(httpx.HTTPTransport(), self.pacer))

    def _send(self, method: str, path: str, **kw) -> httpx.Response:
        return self.http.request(method, path, **kw)

    def request(self, method: str, path: str, **kw) -> dict:
        resp = self._send(method, path, **kw)
        if resp.status_code >= 400:
            raise ApiError(f"{resp.status_code} {resp.reason_phrase} {self.detail(resp)}".strip())
        if not resp.content:
            return {}
        try:
            return resp.json()
        except ValueError:
            return {}

    def get(self, path: str, **params) -> dict:
        return self.request("GET", path, params={k: v for k, v in params.items() if v is not None})

    @staticmethod
    def detail(resp: httpx.Response) -> str:
        """The service's own error message, whatever its shape."""
        try:
            body = resp.json()
        except ValueError:
            return resp.text[:200]
        if isinstance(body.get("errors"), list) and body["errors"]:  # JSON:API (TIDAL)
            e = body["errors"][0]
            return f"({e.get('code')}) {e.get('detail') or e.get('title') or ''}"
        if isinstance(body.get("error"), dict):  # Spotify
            return body["error"].get("message", "")
        return str(body.get("message") or body.get("error_description") or body.get("error") or "")[:200]


class OAuthClient(Client):
    """Bearer token, renewed with the refresh token (public PKCE client: no secret)."""

    def __init__(self, base_url: str, rate: float, token_url: str, client_id: str, tokens: dict):
        super().__init__(base_url, rate)
        self.token_url, self.client_id = token_url, client_id
        self.access_token = tokens["access_token"]
        self.refresh_token = tokens.get("refresh_token")
        expires = tokens.get("expires_at")
        self.expires_at = datetime.strptime(expires, TIME_FORMAT) if expires else None

    def tokens(self) -> dict:
        return {"access_token": self.access_token, "refresh_token": self.refresh_token,
                "expires_at": self.expires_at.strftime(TIME_FORMAT) if self.expires_at else None}

    def renew(self) -> bool:
        if not self.refresh_token:
            return False
        resp = httpx.post(self.token_url, timeout=30, data={
            "grant_type": "refresh_token", "refresh_token": self.refresh_token, "client_id": self.client_id})
        if resp.status_code >= 400:
            raise ApiError(f"401 the login expired and could not be renewed ({self.detail(resp)}). "
                           "Disconnect and connect again.")
        body = resp.json()
        self.access_token = body["access_token"]
        self.refresh_token = body.get("refresh_token") or self.refresh_token  # Spotify may rotate it
        self.expires_at = datetime.now() + timedelta(seconds=int(body.get("expires_in", 3600)) - 60)
        return True

    def _send(self, method: str, path: str, **kw) -> httpx.Response:
        if self.expires_at and datetime.now() >= self.expires_at:
            self.renew()
        headers = {**kw.pop("headers", {}), "Authorization": f"Bearer {self.access_token}"}
        resp = self.http.request(method, path, headers=headers, **kw)
        if resp.status_code == 401 and self.renew():
            headers["Authorization"] = f"Bearer {self.access_token}"
            resp = self.http.request(method, path, headers=headers, **kw)
        return resp
