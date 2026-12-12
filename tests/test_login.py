"""Browser login handled by Reprise, and the TIDAL token-renewal fix. No real network."""

from datetime import datetime, timedelta
from urllib.parse import parse_qs, urlparse

import httpx
from starlette.testclient import TestClient

from reprise.store import Store
from reprise.vault import Vault
from reprise.web import build
from test_smarter import DictKeyring


class OAuthFake:
    name, label, help, secrets = "svc", "Service", "redirect {redirect}", ()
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


def test_tidal_renews_the_token_only_when_expired(monkeypatch):
    from reprise.providers.tidal import _client_class

    renewals = []
    monkeypatch.setattr(httpx, "post", lambda url, **kw: renewals.append(url) or httpx.Response(
        200, json={"access_token": "NEW", "token_type": "Bearer", "expires_in": 3600},
        request=httpx.Request("POST", url)))
    from reprise.providers.tidal import Tidal

    client = _client_class()(auth_flow="pkce", client_id="id", redirect_uri="https://127.0.0.1/unused",
                             store_tokens=False, scopes=Tidal.oauth["scopes"], access_token="AT", refresh_token="RT",
                             expires_at=(datetime.now() + timedelta(hours=1)).strftime("%Y-%m-%dT%H:%M:%SZ"))
    client._client._transport = httpx.MockTransport(
        lambda r: httpx.Response(200, json={"data": {"id": "1", "type": "users", "attributes": {"country": "BE"}}}))
    client._request("GET", "tracks")
    client._request("GET", "tracks")
    assert renewals == []  # Minim 2.0-dev would have renewed twice here
    client._expires_at = datetime.now() - timedelta(seconds=1)
    client._request("GET", "tracks")
    assert len(renewals) == 1
