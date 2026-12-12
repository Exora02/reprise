"""Browser login handled by Reprise, and the TIDAL token-renewal fix. No real network."""

from datetime import datetime, timedelta
from urllib.parse import parse_qs, urlparse

import httpx
from starlette.testclient import TestClient

from reprise.oauth import BrowserLogin
from reprise.store import Store
from reprise.vault import Vault
from reprise.web import build
from test_smarter import DictKeyring


class OAuthFake(BrowserLogin):
    name, label, help, secrets = "svc", "Service", "", ()
    steps = [("Add the redirect URI {redirect} to your app.", None)]
    fields = [("client_id", "Client ID", "text")]
    oauth = {"authorize": "https://login.example/authorize", "token": "https://login.example/token",
             "scopes": ["a", "b"]}

    def __init__(self, client_id, tokens=None):
        assert tokens and tokens["access_token"] == "AT"
        self.client_id, self.restored = client_id, tokens

    def tokens(self):
        return self.restored


def test_browser_login(tmp_path, monkeypatch):
    posted = []

    def fake_post(url, data, timeout):
        posted.append((url, data))
        return httpx.Response(200, json={"access_token": "AT", "refresh_token": "RT", "expires_in": 3600})

    monkeypatch.setattr("reprise.oauth.httpx.post", fake_post)
    store, ring = Store(tmp_path / "t.db"), DictKeyring()
    c = TestClient(build(store, {"svc": OAuthFake}, Vault(store, ring)), base_url="http://127.0.0.1:8765",
                   follow_redirects=False)
    assert "http://127.0.0.1:8765/callback" in c.get("/").text  # the URI to register is shown

    r = c.post("/connect/svc", data={"client_id": " my-id "})
    assert r.status_code == 303
    url = urlparse(r.headers["location"])
    q = {k: v[0] for k, v in parse_qs(url.query).items()}
    assert url.netloc == "login.example" and q["client_id"] == "my-id" and q["scope"] == "a b"
    assert q["redirect_uri"] == "http://127.0.0.1:8765/callback" and q["code_challenge_method"] == "S256"

    assert c.get(f"/callback?code=xyz&state={q['state']}").status_code == 303
    (token_url, data), = posted
    assert token_url == "https://login.example/token" and data["code"] == "xyz" and data["code_verifier"]
    assert Vault(store, ring).get("svc")["tokens"]["access_token"] == "AT"
    assert "connected" in c.get("/").text

    # A link can only be used once, and a refusal on the service side is shown.
    assert "unknown or was already used" in c.get(f"/callback?code=xyz&state={q['state']}").text
    r = c.post("/connect/svc", data={"client_id": "my-id"})
    state = parse_qs(urlparse(r.headers["location"]).query)["state"][0]
    c.get(f"/callback?error=access_denied&state={state}")


def test_tokens_are_renewed_only_when_expired_or_refused(monkeypatch):
    from reprise.providers._api import OAuthClient

    renewals = []
    monkeypatch.setattr(httpx, "post", lambda url, **kw: renewals.append(kw["data"]) or httpx.Response(
        200, json={"access_token": f"NEW{len(renewals)}", "expires_in": 3600}, request=httpx.Request("POST", url)))
    soon = (datetime.now() + timedelta(hours=1)).strftime("%Y-%m-%dT%H:%M:%SZ")
    api = OAuthClient("https://api.example/v2/", 100, "https://auth.example/token", "cid",
                      {"access_token": "AT", "refresh_token": "RT", "expires_at": soon})
    seen = []

    def handler(request):
        seen.append(request.headers["authorization"])
        if request.url.path.endswith("/expired-for-the-server"):
            return httpx.Response(401 if len(seen) == 3 else 200, json={})
        return httpx.Response(200, json={"ok": True})

    api.http._transport = httpx.MockTransport(handler)
    assert api.get("tracks") == {"ok": True} and api.get("tracks") == {"ok": True}
    assert renewals == [] and seen == ["Bearer AT", "Bearer AT"]  # a valid token is not renewed
    api.get("expired-for-the-server")  # a 401: renewed once, then retried
    assert renewals[0] == {"grant_type": "refresh_token", "refresh_token": "RT", "client_id": "cid"}
    assert seen[-1] == "Bearer NEW1"
    api.expires_at = datetime.now() - timedelta(seconds=1)  # expired: renewed before the request
    api.get("tracks")
    assert len(renewals) == 2 and seen[-1] == "Bearer NEW2"
    assert api.tokens()["access_token"] == "NEW2" and api.tokens()["refresh_token"] == "RT"


def test_qobuz_login_through_qobuz_com(tmp_path, monkeypatch):
    from reprise.providers.qobuz import Qobuz

    monkeypatch.setattr("reprise.providers.qobuz.web_player_credentials", lambda: ("123456789", "privkey"))
    exchanged = []

    def fake_get(url, params, headers, timeout):
        exchanged.append((url, params, headers))
        return httpx.Response(200, json={"token": "UAT", "user": {"id": 1}})

    monkeypatch.setattr("reprise.providers.qobuz.httpx.get", fake_get)
    monkeypatch.setattr(httpx.Client, "send", lambda *a, **k: (_ for _ in ()).throw(AssertionError("network")))

    store, ring = Store(tmp_path / "t.db"), DictKeyring()
    c = TestClient(build(store, {"qobuz": Qobuz}, Vault(store, ring)), base_url="http://127.0.0.1:8765",
                   follow_redirects=False)
    r = c.post("/connect/qobuz", data={})
    url = urlparse(r.headers["location"])
    q = {k: v[0] for k, v in parse_qs(url.query).items()}
    assert url.netloc == "www.qobuz.com" and url.path == "/signin/oauth"
    assert q == {"ext_app_id": "123456789", "redirect_url": "http://127.0.0.1:8765/"}

    assert c.get("/?code_autorisation=abc").status_code == 303
    (url, params, headers), = exchanged
    assert url.endswith("/oauth/callback") and params["code"] == "abc" and params["private_key"] == "privkey"
    assert headers["X-App-Id"] == "123456789"
    assert Vault(store, ring).get("qobuz")["tokens"] == {"user_auth_token": "UAT"}
    assert store.get_setting("conn.qobuz") == {"app_id": "123456789"}  # no web bundle fetch on restart
