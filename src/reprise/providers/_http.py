"""Request pacing shared by all services.

The goal is to never hit a rate limit rather than recover from one:
- every request waits for its slot, so reprise stays under a steady rate per service;
- on a 429 (or 502/503/504) it honors Retry-After, halves its rate, and retries;
- after each success the rate creeps back up toward the ceiling (additive increase).
"""

from __future__ import annotations

import threading
import time

import httpx

RETRY_STATUS = {429, 502, 503, 504}
MAX_WAIT = 60  # seconds; a longer "come back later" (quota exceeded) stops the job instead of hanging it


class TooLongToWait(httpx.HTTPError):
    """Starts with the status code so the transfer recognizes a refusal and stops cleanly.
    `host` and `until` (epoch seconds) let Reprise pause that service until then."""

    def __init__(self, message: str, host: str, until: float):
        super().__init__(message)
        self.host, self.until = host, until


def wait_text(seconds: float) -> str:
    minutes = max(1, round(seconds / 60))
    return f"{minutes} min" if minutes < 90 else f"{minutes // 60} h {minutes % 60:02d} min"


class Pacer:
    def __init__(self, per_second: float, floor: float = 0.2):
        self.ceiling = self.rate = per_second
        self.floor = floor
        self.next_slot = 0.0
        self.count = 0  # requests sent, retries included (shown per day on the home page)
        self.lock = threading.Lock()

    def wait(self) -> None:
        with self.lock:
            self.count += 1
            now = time.monotonic()
            slot = max(now, self.next_slot)
            self.next_slot = slot + 1 / self.rate
        if slot > now:
            time.sleep(slot - now)

    def slow_down(self, pause: float) -> None:
        with self.lock:
            self.rate = max(self.floor, self.rate / 2)
            self.next_slot = max(self.next_slot, time.monotonic() + pause)

    def ok(self) -> None:
        with self.lock:
            self.rate = min(self.ceiling, self.rate + 0.05)


def _retry_after(resp: httpx.Response, attempt: int) -> float:
    try:
        return max(0.0, float(resp.headers["retry-after"]))
    except (KeyError, ValueError):
        return min(60.0, 2.0**attempt)


class PacedTransport(httpx.BaseTransport):
    def __init__(self, inner: httpx.BaseTransport, pacer: Pacer, retries: int = 6):
        self.inner, self.pacer, self.retries = inner, pacer, retries

    def handle_request(self, request: httpx.Request) -> httpx.Response:
        request.read()  # buffer the body so a retry can send it again
        for attempt in range(self.retries + 1):
            self.pacer.wait()
            resp = self.inner.handle_request(request)
            if resp.status_code not in RETRY_STATUS or attempt == self.retries:
                if resp.status_code < 400:
                    self.pacer.ok()
                return resp
            pause = _retry_after(resp, attempt)
            resp.close()
            if pause > MAX_WAIT:
                raise TooLongToWait(f"{resp.status_code} {request.url.host} asks to wait about {wait_text(pause)} "
                                    "before the next request (rate limit or daily quota).",
                                    request.url.host, time.time() + pause)
            self.pacer.slow_down(pause)
        raise AssertionError("unreachable")

    def close(self) -> None:
        self.inner.close()


def pace(client, per_second: float) -> Pacer:
    """Wrap a Minim client's HTTP transport with pacing and retries."""
    pacer = Pacer(per_second)
    http: httpx.Client = client._client  # Minim keeps its httpx.Client here
    http._transport = PacedTransport(http._transport, pacer)
    return pacer


def oauth_tokens(client) -> dict:
    """Current OAuth tokens of a Minim client, in the form its constructor accepts back."""
    auth = client._client.headers.get("authorization", "")
    expires = client._expires_at
    return {"access_token": auth.split(" ", 1)[1] if " " in auth else None,
            "refresh_token": client._refresh_token,
            "expires_at": expires.strftime("%Y-%m-%dT%H:%M:%SZ") if expires else None}
