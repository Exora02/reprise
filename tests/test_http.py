import time

import httpx

from reprise.providers._http import PacedTransport, Pacer


def test_retries_rate_limit_and_slows_down():
    calls = []

    def handler(request):
        calls.append(time.monotonic())
        if len(calls) == 1:
            return httpx.Response(429, headers={"retry-after": "0.2"})
        return httpx.Response(200, json={"ok": True})

    pacer = Pacer(100)
    client = httpx.Client(transport=PacedTransport(httpx.MockTransport(handler), pacer))
    r = client.post("https://x/y", json={"a": 1})
    assert r.status_code == 200 and len(calls) == 2
    assert calls[1] - calls[0] >= 0.2  # honored Retry-After
    assert pacer.rate < 100  # slowed down after the 429


def test_paces_requests():
    pacer = Pacer(20)
    client = httpx.Client(transport=PacedTransport(httpx.MockTransport(lambda r: httpx.Response(200)), pacer))
    start = time.monotonic()
    for _ in range(6):
        client.get("https://x/")
    assert time.monotonic() - start >= 5 / 20 * 0.9
