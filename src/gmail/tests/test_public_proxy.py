from urllib.parse import parse_qs, urlsplit

import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient

from prodog_gmail.app import create_app
from prodog_gmail.config import Settings

PUBLIC = "https://prodog.example.invalid"
TUNNEL = "https://test-tunnel.example.invalid"


def settings(tmp_path, **overrides):
    return Settings(
        _env_file=None,
        token_encryption_key=Fernet.generate_key().decode(),
        database_path=tmp_path / "test.db",
        public_https_enabled=True,
        app_base_url=PUBLIC,
        dashboard_url=PUBLIC,
        tunnel_base_url=TUNNEL,
        **overrides,
    )


def test_public_session_and_csrf_through_tunnel(tmp_path):
    with TestClient(create_app(settings(tmp_path)), base_url=PUBLIC) as client:
        client.headers["Host"] = urlsplit(TUNNEL).netloc
        response = client.get("/api/session")
        assert response.status_code == 200
        cookie = response.headers["set-cookie"].lower()
        assert "secure" in cookie and "httponly" in cookie and "samesite=lax" in cookie
        assert "domain=" not in cookie
        assert response.headers["cache-control"] == "no-store"
        token = response.json()["csrf_token"]
        assert client.post("/api/demo/connect", headers={
            "Origin": TUNNEL, "X-CSRF-Token": token,
        }).status_code == 403
        assert client.post("/api/demo/connect", headers={
            "Origin": PUBLIC, "X-CSRF-Token": token,
        }).status_code == 200


def test_forwarded_host_cannot_bypass_host_allowlist(tmp_path):
    with TestClient(create_app(settings(tmp_path)), base_url=PUBLIC) as client:
        assert client.get("/api/session", headers={
            "Host": "evil.invalid", "X-Forwarded-Host": urlsplit(PUBLIC).netloc,
        }).status_code == 400


def test_google_start_uses_public_callback(tmp_path):
    config = settings(tmp_path, app_mode="google", google_client_id="fake-client",
                      google_client_secret="fake-secret")
    with TestClient(create_app(config), base_url=PUBLIC) as client:
        client.headers["Host"] = urlsplit(TUNNEL).netloc
        token = client.get("/api/session").json()["csrf_token"]
        response = client.post("/api/oauth/google/start", headers={
            "Origin": PUBLIC, "X-CSRF-Token": token,
        })
        assert response.status_code == 200
        query = parse_qs(urlsplit(response.json()["authorization_url"]).query)
        assert query["redirect_uri"] == [PUBLIC + "/oauth/google/callback"]
        assert query["code_challenge_method"] == ["S256"]


@pytest.mark.parametrize("origin", [
    "http://public.invalid", "https://public.invalid/path", "https://user:pass@public.invalid",
    "https://*.invalid", "https://public.invalid?query=1", "https://public.invalid#fragment",
])
def test_invalid_public_origin_rejected(tmp_path, origin):
    with pytest.raises(ValueError):
        Settings(_env_file=None, token_encryption_key=Fernet.generate_key().decode(),
                 public_https_enabled=True, app_base_url=origin)
