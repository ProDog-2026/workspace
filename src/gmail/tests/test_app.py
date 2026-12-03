import base64
import hashlib
import json
import sqlite3
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient
from oidc_provider import id_token, jwks

from prodog_gmail.app import COOKIE, create_app, select_mail_dynamic_job
from prodog_gmail.config import GMAIL_SCOPE, Settings
from prodog_gmail.demo import demo_messages
from prodog_gmail.scan import model_key
from prodog_gmail.store import digest

BASE = "http://127.0.0.1:8765"


@pytest.fixture
def settings(tmp_path):
    return Settings(
        _env_file=None,
        app_mode="demo",
        token_encryption_key=Fernet.generate_key().decode(),
        database_path=tmp_path / "test.db",
    )


@pytest.fixture
def client(settings):
    with TestClient(create_app(settings), base_url=BASE) as client:
        yield client


def post(client, path):
    csrf = client.get("/api/session").json()["csrf_token"]
    return client.post(path, headers={"Origin": BASE, "X-CSRF-Token": csrf})


def connect_demo(client):
    response = post(client, "/api/demo/connect")
    assert response.status_code == 200
    return response.json()


def test_select_mail_dynamic_job_preserves_observations_and_uses_same_id_updates():
    def job(job_id, source, observation, created, updated, **overrides):
        return {'id': job_id, 'source': source, 'observation': observation,
                'created_at': created, 'updated_at': updated,
                'mail_id': 'mail', 'body_hash': 'hash', **overrides}

    auto = job('auto', 'gmail', 'not_observed', 10, 10)
    manual = job('manual', 'gmail_manual', 'observed', 2, 2)
    assert select_mail_dynamic_job([auto, manual], 'mail', 'hash') == manual
    newer_auto = job('new-auto', 'gmail', 'not_observed', 20, 20)
    assert select_mail_dynamic_job([newer_auto, manual], 'mail', 'hash') == manual
    auto_observed = job('auto-observed', 'gmail', 'observed', 1, 1)
    assert select_mail_dynamic_job([manual, auto_observed], 'mail', 'hash') == auto_observed
    latest_manual = job('manual-new', 'gmail_manual', 'observed', 3, 3)
    assert select_mail_dynamic_job([manual, latest_manual], 'mail', 'hash') == latest_manual
    newer_update = job('manual', 'gmail_manual', 'not_observed', 2, 5)
    assert select_mail_dynamic_job([manual, auto, newer_update], 'mail', 'hash') == auto
    wrong_hash = job('wrong', 'gmail', 'observed', 100, 100, body_hash='other')
    experiment = job('exp', 'experiment', 'observed', 100, 100)
    assert select_mail_dynamic_job([wrong_hash, experiment], 'mail', 'hash') is None
    assert select_mail_dynamic_job([manual], 'mail', None) is None


def test_inbox_uses_owned_observed_manual_job_over_automatic_job(client):
    connect_demo(client)
    message = client.get('/api/mails?limit=1').json()['messages'][0]
    account = client.app.state.store.session(client.cookies.get(COOKIE))['account_id']

    def insert_job(job_id, owner, source, observation, created, body_hash):
        data = {'mail_id': message['id'], 'body_hash': body_hash,
                'source': source, 'observation': observation}
        with client.app.state.store.connection() as db:
            db.execute('INSERT INTO dynamic_jobs VALUES (?, ?, ?, ?, ?, ?, ?, ?)',
                       (job_id, owner, None, None, 'completed', created, created, json.dumps(data)))

    insert_job('automatic', account, 'gmail', 'not_observed', 20, message['body_hash'])
    insert_job('manual', account, 'gmail_manual', 'observed', 10, message['body_hash'])
    insert_job('foreign', 'different-owner', 'gmail', 'observed', 30, message['body_hash'])
    insert_job('different-body', account, 'gmail', 'observed', 40, 'different')
    current = client.get('/api/mails?limit=1').json()['messages'][0]
    assert current['dynamic']['id'] == 'manual'
    assert current['dynamic']['observation'] == 'observed'


def test_manual_verdict_auth_validation_cache_reset_and_account_isolation(client):
    path = '/api/mails/example/verdict'
    assert client.put(path, json={'verdict': 'safe'}).status_code in (401, 403)
    connect_demo(client)
    listed = client.get('/api/mails?limit=1').json()['messages'][0]
    mail_id = listed['id']
    path = f'/api/mails/{mail_id}/verdict'
    secret = client.cookies.get(COOKIE)
    headers = {'Origin': BASE, 'X-CSRF-Token': client.app.state.store.csrf(secret)}
    assert listed['manual_verdict'] is None
    assert client.put(path, json={'verdict': 'danger'}).status_code == 403
    for payload in ({}, {'verdict': 'unknown'}, {'verdict': True}, {'verdict': 'safe', 'extra': 1}):
        assert client.put(path, headers=headers, json=payload).status_code == 422
    for bad_id, status in [('not-found', 404), ('invalid%21', 400)]:
        bad_path = f'/api/mails/{bad_id}/verdict'
        assert client.put(bad_path, headers=headers, json={'verdict': 'safe'}).status_code == status
    changed = client.put(path, headers=headers, json={'verdict': 'danger'})
    assert changed.json() == {'manual_verdict': 'danger'}
    cached = client.get('/api/mails?limit=1').json()['messages'][0]
    assert cached['manual_verdict'] == 'danger'
    assert cached['detection'] == listed['detection']

    store = client.app.state.store
    other_account = store.account('other@example.invalid', 'demo')
    other_secret = store.new_session(other_account)
    other_headers = {'Cookie': f'{COOKIE}={other_secret}', 'Origin': BASE,
                     'X-CSRF-Token': store.csrf(other_secret)}
    # A foreign account cannot modify this ID until it has its own metadata row.
    assert client.put(path, headers=other_headers, json={'verdict': 'safe'}).status_code == 404
    store.save_metadata(other_account, listed)
    changed_other = client.put(path, headers=other_headers, json={'verdict': 'safe'})
    assert changed_other.json() == {'manual_verdict': 'safe'}
    assert store.manual_verdicts(other_account, [mail_id]) == {mail_id: 'safe'}
    assert client.get('/api/mails?limit=1').json()['messages'][0]['manual_verdict'] == 'danger'
    reset = client.put(path, headers=headers, json={'verdict': None})
    assert reset.json() == {'manual_verdict': None}
    assert client.get('/api/mails?limit=1').json()['messages'][0]['manual_verdict'] is None
    assert store.manual_verdicts(other_account, [mail_id]) == {mail_id: 'safe'}
    store.forget_account(other_account)
    assert store.manual_verdicts(other_account, [mail_id]) == {}


def test_manual_verdict_does_not_change_model_detection_or_its_cache(client, monkeypatch):
    connect_demo(client)
    client.app.state.detector = {
        'created_at': 'test', 'suspicious_threshold': 0.1, 'danger_threshold': 0.9,
    }
    detection = {'status': 'ok', 'verdict': 'suspicious', 'static_score': 30, 'pdf_results': []}
    monkeypatch.setattr('prodog_gmail.app.scan_mail', lambda *_: detection)
    first = client.get('/api/mails?limit=1').json()['messages'][0]
    secret = client.cookies.get(COOKIE)
    headers = {'Origin': BASE, 'X-CSRF-Token': client.app.state.store.csrf(secret)}
    path = f"/api/mails/{first['id']}/verdict"
    assert client.put(path, headers=headers, json={'verdict': 'safe'}).status_code == 200
    monkeypatch.setattr('prodog_gmail.app.scan_mail', lambda *_: pytest.fail('cache miss'))
    after = client.get('/api/mails?limit=1').json()['messages'][0]
    assert after['manual_verdict'] == 'safe'
    assert after['detection'] == detection


def test_static_scan_status_tracks_running_and_waiting_per_session(client, monkeypatch):
    assert client.get('/api/static-scan/status').status_code == 401
    connect_demo(client)
    secret = client.cookies.get(COOKIE)
    account_id = client.app.state.store.session(secret)['account_id']
    other_secret = client.app.state.store.new_session(account_id)
    client.app.state.detector = {
        'created_at': 'test', 'suspicious_threshold': 0.1, 'danger_threshold': 0.9,
    }
    started, release = threading.Event(), threading.Event()

    def slow_scan(detector, mail):
        started.set()
        assert release.wait(10)
        return {'status': 'ok', 'verdict': 'safe', 'pdf_results': []}

    monkeypatch.setattr('prodog_gmail.app.scan_mail', slow_scan)
    with ThreadPoolExecutor(max_workers=1) as executor:
        request = executor.submit(client.get, '/api/mails?limit=3')
        try:
            assert started.wait(5)
            deadline = time.monotonic() + 5
            while time.monotonic() < deadline:
                status = client.get('/api/static-scan/status').json()
                if status == {'running': 1, 'waiting': 2}:
                    break
                time.sleep(0.02)
            assert status == {'running': 1, 'waiting': 2}
            other = client.get(
                '/api/static-scan/status', headers={'Cookie': f'{COOKIE}={other_secret}'}
            )
            assert other.json() == {'running': 0, 'waiting': 0}
        finally:
            release.set()
        assert request.result(timeout=10).status_code == 200
    assert client.get('/api/static-scan/status').json() == {'running': 0, 'waiting': 0}

    # A cached response must not schedule another model invocation.
    monkeypatch.setattr('prodog_gmail.app.scan_mail', lambda *_: pytest.fail('cache miss'))
    assert client.get('/api/mails?limit=3').status_code == 200
    assert client.get('/api/static-scan/status').json() == {'running': 0, 'waiting': 0}


def test_static_scan_status_cleans_up_on_failure_and_skips_unconfigured_model(client, monkeypatch):
    connect_demo(client)
    monkeypatch.setattr(
        'prodog_gmail.app.scan_mail', lambda *_: pytest.fail('model not configured')
    )
    assert client.get('/api/mails?limit=1').status_code == 200
    assert client.get('/api/static-scan/status').json() == {'running': 0, 'waiting': 0}

    client.app.state.detector = {
        'created_at': 'test', 'suspicious_threshold': 0.1, 'danger_threshold': 0.9,
    }

    def fail_scan(*_):
        raise RuntimeError('test scan failure')

    monkeypatch.setattr('prodog_gmail.app.scan_mail', fail_scan)
    with pytest.raises(RuntimeError, match='test scan failure'):
        client.get('/api/mails?limit=1')
    assert client.get('/api/static-scan/status').json() == {'running': 0, 'waiting': 0}


def test_static_scan_status_keeps_count_when_request_is_cancelled(client, monkeypatch):
    connect_demo(client)
    secret = client.cookies.get(COOKIE)
    client.app.state.detector = {
        'created_at': 'test', 'suspicious_threshold': 0.1, 'danger_threshold': 0.9,
    }
    started, release = threading.Event(), threading.Event()

    def slow_scan(*_):
        started.set()
        assert release.wait(10)
        return {'status': 'ok', 'verdict': 'safe', 'pdf_results': []}

    monkeypatch.setattr('prodog_gmail.app.scan_mail', slow_scan)

    async def request_page():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=client.app), base_url=BASE,
                                     cookies={COOKIE: secret}) as session:
            await session.get('/api/mails?limit=1')

    request = client.portal.start_task_soon(request_page)
    try:
        assert started.wait(5)
        request.cancel()
        assert client.get('/api/static-scan/status').json() == {'running': 1, 'waiting': 0}
    finally:
        release.set()
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        status = client.get('/api/static-scan/status').json()
        if status == {'running': 0, 'waiting': 0}:
            break
        time.sleep(0.02)
    assert status == {'running': 0, 'waiting': 0}

def oauth_start(client):
    response = post(client, "/api/oauth/google/start")
    assert response.status_code == 200
    return parse_qs(urlsplit(response.json()["authorization_url"]).query)


def callback(client, state, code="good-code"):
    return client.get(
        "/oauth/google/callback", params={"state": state, "code": code}, follow_redirects=False
    )


class FakeGoogle:
    def __init__(self):
        self.calls = []
        self.refresh_calls = 0
        self.revoke_fail = False
        self.scope = GMAIL_SCOPE
        self.omit_refresh = False

    def __call__(self, request):
        self.calls.append(request)
        body = parse_qs(request.content.decode())
        path = request.url.path
        if path == "/oauth2/v3/certs":
            return httpx.Response(200, json=jwks())
        if path == "/token":
            if body.get("grant_type") == ["refresh_token"]:
                self.refresh_calls += 1
                return httpx.Response(200, json={"access_token": "new-access", "expires_in": 3600})
            data = {
                "access_token": "access-" + body["code"][0],
                "expires_in": 3600,
                "scope": self.scope,
            }
            data["id_token"] = id_token(body["code_verifier"][0], data["access_token"],
                                        body["code"][0] + "@example.invalid")
            if not self.omit_refresh:
                data["refresh_token"] = "refresh-" + body["code"][0]
            return httpx.Response(200, json=data)
        if path.endswith("/profile"):
            token = request.headers["authorization"].removeprefix("Bearer access-")
            return httpx.Response(200, json={"emailAddress": token + "@example.invalid"})
        if path.endswith("/messages"):
            messages = demo_messages()
            return httpx.Response(
                200, json={"messages": [{"id": m["id"]} for m in messages], "resultSizeEstimate": 3}
            )
        if "/messages/" in path:
            mail = dict(demo_messages()[0])
            mail["id"] = path.rsplit("/", 1)[1]
            token = request.headers["authorization"]
            mail["threadId"] = token  # Test evidence: which account's token handled the read.
            return httpx.Response(200, json=mail)
        if path == "/revoke":
            return httpx.Response(503 if self.revoke_fail else 200, json={})
        raise AssertionError(str(request.url))


@pytest.fixture
def google_client(settings):
    settings.app_mode = "google"
    settings.google_client_id = "fake-client"
    settings.google_client_secret = "fake-secret"
    fake = FakeGoogle()
    app = create_app(settings, httpx.MockTransport(fake))
    with TestClient(app, base_url=BASE) as client:
        # Settings assignment doesn't validate/coerce SecretStr by default.
        from pydantic import SecretStr

        settings.google_client_secret = SecretStr("fake-secret")
        yield client, fake


def test_anonymous_and_session_cookie(client):
    assert client.get("/api/mails").status_code == 401
    response = client.get("/api/session")
    assert response.json()["authenticated"] is False
    assert len(response.json()["csrf_token"]) == 64
    assert "httponly" in response.headers["set-cookie"].lower()
    assert "samesite=lax" in response.headers["set-cookie"].lower()
    assert response.headers["cache-control"] == "no-store"
    assert "frame-ancestors 'none'" in response.headers["content-security-policy"]


@pytest.mark.parametrize(
    "headers", [{}, {"Origin": "https://evil.invalid"}, {"Origin": BASE, "X-CSRF-Token": "bad"}]
)
def test_mutations_require_origin_and_csrf(client, headers):
    client.get("/api/session")
    response = client.post("/api/demo/connect", headers=headers)
    assert response.status_code == 403


def test_dns_rebinding_host_rejected(client):
    assert client.get("/api/session", headers={"Host": "evil.invalid"}).status_code == 400


def test_non_ascii_csrf_is_rejected_without_server_error(client):
    client.get("/api/session")
    response = client.post(
        "/api/demo/connect",
        headers=[(b"Origin", BASE.encode()), (b"X-CSRF-Token", b"\xff" * 64)],
    )
    assert response.status_code == 403


def test_demo_lifecycle_rotation_pagination_body_not_stored(client, settings):
    client.get("/api/session")
    before = client.cookies.get(COOKIE)
    result = connect_demo(client)
    assert result["authenticated"] and result["email"] == "demo@prodog.invalid"
    assert client.cookies.get(COOKIE) != before
    assert client.app.state.store.session(before) is None
    response = client.get("/api/mails?limit=2").json()
    assert len(response["messages"]) == 2
    assert response["next_page_token"] == "2"
    assert "text_plain" not in response["messages"][0]
    assert len(client.get("/api/mails?limit=2&page_token=2").json()["messages"]) == 1
    mail_id = response["messages"][0]["id"]
    mail = client.get("/api/mails/" + mail_id).json()
    assert mail["trust"] == "UNTRUSTED"
    assert mail["analysis_text"]
    client.get("/api/mails?limit=2")  # Idempotent metadata upsert.
    with sqlite3.connect(settings.database_path) as conn:
        assert conn.execute("SELECT COUNT(*) FROM mails").fetchone()[0] == 3
        metadata = json.loads(conn.execute("SELECT metadata_json FROM mails LIMIT 1").fetchone()[0])
        assert not ({"text_plain", "text_html", "analysis_text", "raw"} & metadata.keys())
    assert post(client, "/api/disconnect").json() == {"disconnected": True}
    assert client.get("/api/mails").status_code == 401
    with sqlite3.connect(settings.database_path) as conn:
        assert conn.execute("SELECT COUNT(*) FROM accounts").fetchone()[0] == 0
        assert conn.execute("SELECT COUNT(*) FROM mails").fetchone()[0] == 0


@pytest.mark.parametrize("query", ["limit=0", "limit=51", "page_token=-1", "page_token=oops"])
def test_invalid_pagination(client, query):
    connect_demo(client)
    assert client.get("/api/mails?" + query).status_code in {400, 422}


def test_local_logout_invalidates_session(client):
    connect_demo(client)
    old = client.cookies.get(COOKIE)
    assert post(client, "/api/logout").status_code == 200
    assert client.app.state.store.session(old) is None
    assert client.get("/api/mails").status_code == 401


def test_oauth_disabled_in_demo(client):
    assert post(client, "/api/oauth/google/start").status_code == 503


def test_google_flow_pkce_encrypts_tokens_and_rotates_session(google_client, settings):
    client, fake = google_client
    params = oauth_start(client)
    old = client.cookies.get(COOKIE)
    assert set(params["scope"][0].split()) == {"openid", "email", GMAIL_SCOPE}
    assert params["access_type"] == ["offline"]
    assert params["redirect_uri"] == [BASE + "/oauth/google/callback"]
    assert params["code_challenge_method"] == ["S256"]
    response = callback(client, params["state"][0])
    assert response.status_code == 303 and response.headers["location"] == "/?connected=1"
    assert client.cookies.get(COOKIE) != old
    token_request = fake.calls[0]
    form = parse_qs(token_request.content.decode())
    challenge = (
        base64.urlsafe_b64encode(hashlib.sha256(form["code_verifier"][0].encode()).digest())
        .rstrip(b"=")
        .decode()
    )
    assert challenge == params["code_challenge"][0]
    assert client.get("/api/session").json()["email"] == "good-code@example.invalid"
    db_bytes = settings.database_path.read_bytes()
    assert b"refresh-good-code" not in db_bytes
    assert b"access-good-code" not in db_bytes
    assert b"fake-secret" not in db_bytes


def test_callback_wrong_browser_state_replay_and_expiry(google_client):
    client, fake = google_client
    params = oauth_start(client)
    secret = client.cookies.get(COOKIE)
    client.cookies.clear()
    wrong = callback(client, params["state"][0])
    assert wrong.headers["location"] == "/?error=invalid_state"
    assert not fake.calls
    client.cookies.set(COOKIE, secret)
    assert callback(client, params["state"][0]).headers["location"] == "/?connected=1"
    assert callback(client, params["state"][0]).headers["location"] == "/?error=invalid_state"
    params = oauth_start(client)
    with client.app.state.store.connection() as conn:
        conn.execute("UPDATE oauth_flows SET expires_at=?", (time.time() - 1,))
    assert callback(client, params["state"][0]).headers["location"] == "/?error=invalid_state"


def test_denied_oauth_consumes_state_without_provider_call(google_client):
    client, fake = google_client
    state = oauth_start(client)["state"][0]
    response = client.get(
        "/oauth/google/callback",
        params={"state": state, "error": "access_denied"},
        follow_redirects=False,
    )
    assert response.headers["location"] == "/?error=oauth_denied"
    assert not fake.calls
    assert callback(client, state).headers["location"] == "/?error=invalid_state"


def test_new_oauth_request_invalidates_previous_flow(google_client):
    client, fake = google_client
    old = oauth_start(client)["state"][0]
    new = oauth_start(client)["state"][0]
    assert callback(client, old).headers["location"] == "/?error=invalid_state"
    assert callback(client, new).headers["location"] == "/?connected=1"


def test_scope_denial_never_authenticates(google_client):
    client, fake = google_client
    fake.scope = "openid email"
    state = oauth_start(client)["state"][0]
    assert callback(client, state).headers["location"] == "/?error=missing_scope"
    assert client.get("/api/session").json()["authenticated"] is False


def test_refresh_preserved_on_reconnect_and_mail_use(google_client):
    client, fake = google_client
    assert callback(client, oauth_start(client)["state"][0]).status_code == 303
    fake.omit_refresh = True
    assert callback(client, oauth_start(client)["state"][0]).headers["location"] == "/?connected=1"
    account_id = client.app.state.store.session(client.cookies.get(COOKIE))["account_id"]
    bundle = client.app.state.store.tokens(account_id)
    assert bundle["refresh_token"] == "refresh-good-code"
    bundle["expires_at"] = 0
    client.app.state.store.save_tokens(account_id, bundle)
    response = client.get("/api/mails")
    assert response.status_code == 200
    assert fake.refresh_calls == 1
    assert client.app.state.store.tokens(account_id)["refresh_token"] == "refresh-good-code"


def test_reconnect_cannot_reuse_known_invalid_refresh_token(google_client):
    client, fake = google_client
    callback(client, oauth_start(client)["state"][0])
    account = client.app.state.store.session(client.cookies.get(COOKIE))["account_id"]
    client.app.state.store.invalidate_tokens(account)
    info = client.get("/api/session").json()
    assert info["authenticated"] and info["needs_reconnect"]
    fake.omit_refresh = True
    response = callback(client, oauth_start(client)["state"][0])
    assert response.headers["location"] == "/?error=refresh_token_missing"
    assert client.app.state.store.tokens(account)["needs_reconnect"] is True
    fake.omit_refresh = False
    assert callback(client, oauth_start(client)["state"][0]).headers["location"] == "/?connected=1"
    assert client.get("/api/session").json()["needs_reconnect"] is False


def test_account_isolation_same_message_id_and_invalidated_session(google_client):
    client, fake = google_client
    callback(client, oauth_start(client)["state"][0], "alice")
    alice_secret = client.cookies.get(COOKIE)
    mail_id = demo_messages()[0]["id"]
    alice = client.get("/api/mails/" + mail_id).json()
    assert alice["thread_id"] == "Bearer access-alice"
    # New browser session, then connect Bob.
    client.cookies.clear()
    callback(client, oauth_start(client)["state"][0], "bob")
    bob = client.get("/api/mails/" + mail_id).json()
    assert bob["thread_id"] == "Bearer access-bob"
    with client.app.state.store.connection() as conn:
        assert (
            conn.execute(
                "SELECT COUNT(*) FROM mails WHERE gmail_message_id=?", (mail_id,)
            ).fetchone()[0]
            == 2
        )
    post(client, "/api/disconnect")
    client.cookies.set(COOKIE, alice_secret)
    assert client.get("/api/mails/" + mail_id).json()["thread_id"] == "Bearer access-alice"


def test_revoke_failure_keeps_tokens_for_retry(google_client):
    client, fake = google_client
    callback(client, oauth_start(client)["state"][0])
    account = client.app.state.store.session(client.cookies.get(COOKIE))["account_id"]
    fake.revoke_fail = True
    assert post(client, "/api/disconnect").status_code == 503
    assert client.app.state.store.tokens(account)
    fake.revoke_fail = False
    assert post(client, "/api/disconnect").status_code == 200
    assert client.app.state.store.tokens(account) is None
    revoke = next(req for req in reversed(fake.calls) if req.url.path == "/revoke")
    assert not revoke.url.query
    assert parse_qs(revoke.content.decode())["token"] == ["refresh-good-code"]


def test_expired_session_rejects_reads(google_client):
    client, fake = google_client
    callback(client, oauth_start(client)["state"][0])
    with client.app.state.store.connection() as conn:
        conn.execute(
            "UPDATE sessions SET expires_at=0 WHERE id_hash=?",
            (digest(client.cookies.get(COOKIE)),),
        )
    assert client.get("/api/mails").status_code == 401


def test_token_ciphertext_bound_to_account(client):
    store = client.app.state.store
    alice, bob = (
        store.account("alice@example.invalid", "google"),
        store.account("bob@example.invalid", "google"),
    )
    store.save_tokens(alice, {"refresh_token": "secret-refresh"})
    with store.connection() as conn:
        encrypted = conn.execute(
            "SELECT encrypted FROM tokens WHERE account_id=?", (alice,)
        ).fetchone()[0]
        conn.execute("INSERT INTO tokens VALUES (?, ?)", (bob, encrypted))
    from prodog_gmail.errors import ConnectorError

    with pytest.raises(ConnectorError, match="token_store_error"):
        store.tokens(bob)


def test_invalid_config_does_not_print_supplied_secrets(tmp_path):
    with pytest.raises(ValueError) as caught:
        Settings(
            _env_file=None,
            token_encryption_key="bad-private-key",
            google_client_secret="do-not-print-this-secret",
            database_path=tmp_path / "db",
        )
    assert "do-not-print-this-secret" not in str(caught.value)
    assert "bad-private-key" not in str(caught.value)


@pytest.mark.parametrize(
    "url",
    [
        "https://example.com",
        "http://evil.invalid:8765",
        "http://user@127.0.0.1:8765",
        "http://127.0.0.1:8765/path",
    ],
)
def test_config_refuses_public_or_ambiguous_origin(tmp_path, url):
    with pytest.raises(ValueError):
        Settings(
            _env_file=None,
            app_base_url=url,
            token_encryption_key=Fernet.generate_key().decode(),
            database_path=tmp_path / "db",
        )


def test_callback_returns_to_configured_dashboard(google_client, settings):
    client, _ = google_client
    settings.dashboard_url = "http://127.0.0.1:5173"
    response = callback(client, oauth_start(client)["state"][0])
    assert response.headers["location"] == "http://127.0.0.1:5173/?connected=1"
    assert callback(client, "stale").headers["location"] == (
        "http://127.0.0.1:5173/?error=invalid_state"
    )


def test_config_refuses_public_dashboard_url(tmp_path):
    with pytest.raises(ValueError):
        Settings(
            _env_file=None,
            dashboard_url="https://evil.example",
            token_encryption_key=Fernet.generate_key().decode(),
            database_path=tmp_path / "db",
        )


def test_list_keeps_other_mails_when_one_is_throttled(google_client, monkeypatch):
    client, _ = google_client

    async def no_sleep(_):
        return None

    monkeypatch.setattr("prodog_gmail.google.asyncio.sleep", no_sleep)
    original = FakeGoogle.__call__

    def throttled(self, request):
        if request.url.path.endswith("/messages/demo-2"):
            return httpx.Response(
                403, json={"error": {"errors": [{"reason": "userRateLimitExceeded"}]}}
            )
        return original(self, request)

    monkeypatch.setattr(FakeGoogle, "__call__", throttled)
    callback(client, oauth_start(client)["state"][0])
    messages = client.get("/api/mails").json()["messages"]
    assert [m["warnings"] for m in messages if m["id"] == "demo-2"] == [["rate_limited"]]
    assert sum(m["body_hash"] is not None for m in messages) == 2


def message_reads(fake):
    return sum("/messages/" in request.url.path for request in fake.calls)


def test_inbox_reuses_saved_results_and_rescans_on_model_change(google_client):
    client, fake = google_client
    callback(client, oauth_start(client)["state"][0])
    first = client.get("/api/mails").json()["messages"]
    reads = message_reads(fake)
    assert reads == len(first) > 0
    second = client.get("/api/mails").json()["messages"]
    assert message_reads(fake) == reads  # Already-seen mails skip the Gmail body fetch.
    assert second == first
    # A new detector invalidates saved verdicts.
    client.app.state.detector = {"created_at": "new-model"}
    client.get("/api/mails")
    assert message_reads(fake) == reads * 2


def test_disconnect_forgets_saved_results(google_client):
    client, fake = google_client
    callback(client, oauth_start(client)["state"][0])
    client.get("/api/mails")
    account = client.app.state.store.session(client.cookies.get(COOKIE))["account_id"]
    assert client.app.state.store.cached_scans(
        account, [m["id"] for m in demo_messages()], model_key(None)
    )
    assert post(client, "/api/disconnect").status_code == 200
    with client.app.state.store.connection() as db:
        assert db.execute("SELECT count(*) FROM mail_scans").fetchone()[0] == 0
