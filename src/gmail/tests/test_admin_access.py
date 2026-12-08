import httpx
import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient
from test_app import BASE, FakeGoogle, callback, oauth_start

from prodog_gmail.app import COOKIE, create_app
from prodog_gmail.config import Settings


@pytest.fixture
def setup(tmp_path):
    settings = Settings(_env_file=None, app_mode="google", google_client_id="fake-client",
                        google_client_secret="fake-secret", admin_emails=" ADMIN@example.invalid, ",
                        database_path=tmp_path / "test.db",
                        token_encryption_key=Fernet.generate_key().decode(),
                        dashboard_url="http://127.0.0.1:5173",
                        dynamic_default_model="synthetic-model",
                        dynamic_default_max_tokens=8192,
                        dynamic_default_base_url="http://host.docker.internal:21434")
    transport = httpx.MockTransport(lambda _: httpx.Response(200, json={"prompts": []}))
    app = create_app(settings, transport=httpx.MockTransport(FakeGoogle()),
                     dynamic_transport=transport)
    with TestClient(app, base_url=BASE) as client:
        yield client, settings


def login(client, code):
    response = callback(client, oauth_start(client)["state"][0], code)
    assert response.headers["location"] == "http://127.0.0.1:5173/#/"
    return client.get("/api/session").json()


@pytest.mark.parametrize("code,expected", [("user", False), ("admin", True)])
def test_only_allowlisted_google_account_gets_admin_role(setup, code, expected):
    client, _ = setup
    assert client.get("/api/session").json()["is_admin"] is False
    assert login(client, code)["is_admin"] is expected


@pytest.mark.parametrize("method,path", [
    ("GET", "/api/dynamic/deployment"), ("POST", "/api/dynamic/deployment"),
    ("GET", "/api/dynamic/models"), ("POST", "/api/dynamic/check"),
    ("GET", "/api/dynamic/prompts"), ("PUT", "/api/dynamic/prompts/example"),
    ("PUT", "/api/dynamic/settings"), ("POST", "/api/dynamic/experiments"),
    ("POST", "/api/scan/file"), ("POST", "/api/dynamic/manual-mail/example"),
])
def test_nonadmin_cannot_call_hidden_operations_even_with_spoofed_headers(setup, method, path):
    client, _ = setup
    assert client.request(method, path).status_code == 401
    session = login(client, "user")
    response = client.request(method, path, json={"is_admin": True}, headers={
        "Origin": BASE, "X-CSRF-Token": session["csrf_token"],
        "X-User-Email": "admin@example.invalid", "X-Role": "admin",
    })
    assert response.status_code == 403
    assert response.headers["cache-control"] == "no-store"
    assert response.json()["error"]["code"] == "admin_required"


def test_regular_dashboard_apis_keep_working_and_operator_defaults_are_used(setup):
    client, _ = setup
    login(client, "user")
    assert client.get("/api/mails").status_code == 200
    assert client.get("/api/dynamic/jobs").status_code == 200
    data = client.get("/api/dynamic/settings").json()
    assert data["configured"] is True
    assert data["settings"]["model"] == "synthetic-model"
    assert data["settings"]["base_url"] == "http://host.docker.internal:21434"
    assert data["settings"]["limits"]["max_tokens"] == 8192


def test_regular_user_can_save_and_reset_a_verdict_for_their_collected_mail(setup):
    client, _ = setup
    session = login(client, "user")
    message = client.get("/api/mails").json()["messages"][0]
    path = "/api/mails/" + message["id"] + "/verdict"
    headers = {"Origin": BASE, "X-CSRF-Token": session["csrf_token"]}
    saved = client.put(path, json={"verdict": "safe"}, headers=headers)
    assert saved.status_code == 200
    assert saved.json()["manual_verdict"] == "safe"
    reset = client.put(path, json={"verdict": None}, headers=headers)
    assert reset.status_code == 200
    assert reset.json()["manual_verdict"] is None


def test_admin_access_is_revoked_on_logout_and_mutations_still_require_csrf(setup):
    client, _ = setup
    session = login(client, "admin")
    assert client.get("/api/dynamic/prompts").status_code == 200
    assert client.put("/api/dynamic/settings", json={"model": "synthetic"}).status_code == 403
    assert client.put("/api/dynamic/settings", json={"model": "synthetic"}, headers={
        "Origin": "https://evil.invalid", "X-CSRF-Token": session["csrf_token"],
    }).status_code == 403
    assert client.post("/api/logout", headers={
        "Origin": BASE, "X-CSRF-Token": session["csrf_token"],
    }).status_code == 200
    assert client.get("/api/session").json()["is_admin"] is False
    assert client.get("/api/dynamic/prompts").status_code == 401


def test_empty_allowlist_and_reconnect_never_grant_admin(setup):
    client, settings = setup
    login(client, "admin")
    settings.admin_emails = ""
    assert client.get("/api/session").json()["is_admin"] is False
    assert client.get("/api/dynamic/prompts").status_code == 403
    settings.admin_emails = "admin@example.invalid"
    store = client.app.state.store
    account = store.session(client.cookies.get(COOKIE))["account_id"]
    tokens = store.tokens(account)
    store.save_tokens(account, {**tokens, "needs_reconnect": True})
    assert client.get("/api/session").json()["is_admin"] is False
    assert client.get("/api/dynamic/prompts").status_code == 401
