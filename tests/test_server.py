"""Running on a home server: allowed hosts, optional password, health check, public login redirects."""

import base64

from starlette.testclient import TestClient

from reprise.store import Store
from reprise.web import Config, build
from test_login import OAuthFake


def client(tmp_path, config, host="reprise.example.com"):
    return TestClient(build(Store(tmp_path / "t.db"), {"svc": OAuthFake}, config=config), base_url=f"https://{host}",
                      follow_redirects=False)


def test_public_address_is_allowed_and_used_for_logins(tmp_path):
    c = client(tmp_path, Config(public_url="https://reprise.example.com"))
    page = c.get("/").text
    assert "https://reprise.example.com/callback" in page  # the redirect URI to register
    r = c.post("/connect/svc", data={"client_id": "id"}, headers={"origin": "https://reprise.example.com"})
    assert "redirect_uri=https%3A%2F%2Freprise.example.com%2Fcallback" in r.headers["location"]
    (tmp_path / "b").mkdir()
    assert client(tmp_path / "b", Config(public_url="https://reprise.example.com"), "evil.example").get("/").status_code == 403


def test_allowed_hosts_and_defaults(tmp_path):
    assert Config().host_allowed("127.0.0.1:8765") and Config().host_allowed("[::1]:8765")
    assert not Config().host_allowed("192.168.1.10:8765")
    assert Config(allowed_hosts=frozenset({"192.168.1.10"})).host_allowed("192.168.1.10:8765")
    assert Config(allowed_hosts=frozenset({"*"})).host_allowed("anything:1")


def test_password_protects_everything_but_health(tmp_path):
    c = client(tmp_path, Config(public_url="https://reprise.example.com", password="s3cret"))
    assert c.get("/health").text == "ok"
    r = c.get("/")
    assert r.status_code == 401 and r.headers["www-authenticate"].startswith("Basic")
    bad = base64.b64encode(b"me:wrong").decode()
    assert c.get("/", headers={"authorization": f"Basic {bad}"}).status_code == 401
    good = base64.b64encode(b"anyone:s3cret").decode()
    assert c.get("/", headers={"authorization": f"Basic {good}"}).status_code == 200


def test_config_from_environment(monkeypatch):
    monkeypatch.setenv("REPRISE_PUBLIC_URL", "https://reprise.example.com/")
    monkeypatch.setenv("REPRISE_ALLOWED_HOSTS", "nas.lan, 10.0.0.2")
    monkeypatch.setenv("REPRISE_PASSWORD", "x")
    c = Config.from_env()
    assert c.public_url == "https://reprise.example.com" and c.allowed_hosts == {"nas.lan", "10.0.0.2"}
    assert c.base_url(8765) == "https://reprise.example.com" and Config().base_url(9000) == "http://127.0.0.1:9000"
