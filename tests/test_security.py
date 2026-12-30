from datetime import date

from sqlmodel import Session, select

from path_partner import Settings, User, engine, validate_runtime_settings
from tests.conftest import auth_header, login, register_user


def test_field_encryption_requires_configured_secret(monkeypatch):
    from pathlib import Path
    import security

    source = Path("security.py").read_text()
    assert "path-partner-dev-field-key" not in source
    monkeypatch.delenv("FIELD_ENCRYPTION_KEY", raising=False)
    monkeypatch.delenv("SECRET_KEY", raising=False)
    try:
        security.encrypt_text("private note")
        assert False, "expected missing field key to fail"
    except RuntimeError as exc:
        assert "SECRET_KEY" in str(exc)
    monkeypatch.setenv("SECRET_KEY", "unit-test-secret-key-please-change")
    sealed = security.encrypt_text("private note")
    assert security.decrypt_text(sealed) == "private note"


def test_production_rejects_missing_or_default_secret():
    missing = Settings(ENVIRONMENT="production", SECRET_KEY="")
    try:
        validate_runtime_settings(missing)
        assert False, "expected missing production secret to fail"
    except RuntimeError as exc:
        assert "SECRET_KEY" in str(exc)

    validate_runtime_settings(Settings(ENVIRONMENT="development", SECRET_KEY=None))
    validate_runtime_settings(Settings(ENVIRONMENT="production", SECRET_KEY="a-unique-production-secret"))


def test_inactive_users_cannot_login_or_use_tokens(client):
    register_user(client, "active@example.com")
    headers, token = auth_header(client, "active@example.com")
    assert client.get("/relationships/checkins", headers=headers).status_code == 200

    with Session(engine) as session:
        from path_partner import find_user_by_email
        user = find_user_by_email(session, "active@example.com")
        user.is_active = False
        session.add(user)
        session.commit()

    denied_login = login(client, "active@example.com")
    assert denied_login.status_code == 403

    denied_api = client.get("/relationships/checkins", headers={"Authorization": f"Bearer {token}"})
    assert denied_api.status_code == 401


def test_existing_couples_features_still_work(client):
    register_user(client, "couple@example.com")
    headers, _ = auth_header(client, "couple@example.com")
    created = client.post(
        "/relationships/checkins",
        headers=headers,
        json={"content": "Grateful for today", "type": "gratitude"},
    )
    assert created.status_code == 200
    listed = client.get("/relationships/checkins", headers=headers)
    assert listed.status_code == 200
    assert listed.json()[0]["content"] == "Grateful for today"

    journal = client.post(
        "/spiritual/entries",
        headers=headers,
        json={"title": "Evening", "content": "Quiet reflection"},
    )
    assert journal.status_code == 200
    health = client.post(
        "/health/logs",
        headers=headers,
        json={"metric_type": "sleep", "value": "7.5"},
    )
    assert health.status_code == 200


def test_chat_websocket_requires_auth_and_is_private(client):
    register_user(client, "a@example.com")
    register_user(client, "b@example.com")
    register_user(client, "c@example.com")
    headers_a, token_a = auth_header(client, "a@example.com")
    _, token_b = auth_header(client, "b@example.com")
    _, token_c = auth_header(client, "c@example.com")

    user_a = client.get("/auth/me", headers=headers_a).json()
    user_b = client.get("/auth/me", headers=auth_header(client, "b@example.com")[0]).json()
    with Session(engine) as session:
        a = session.get(User, user_a["id"])
        b = session.get(User, user_b["id"])
        a.partner_id = b.id
        b.partner_id = a.id
        session.add(a)
        session.add(b)
        session.commit()

    try:
        with client.websocket_connect("/ws/chat"):
            assert False, "unauthenticated websocket should close"
    except Exception:
        pass

    with client.websocket_connect(f"/ws/chat?token={token_a}") as ws_a:
        with client.websocket_connect(f"/ws/chat?token={token_b}") as ws_b:
            with client.websocket_connect(f"/ws/chat?token={token_c}") as ws_c:
                ws_a.send_json({"recipient_id": user_b["id"], "content": "hello partner"})
                received_a = ws_a.receive_json()
                received_b = ws_b.receive_json()
                assert received_a["content"] == "hello partner"
                assert received_b["content"] == "hello partner"
                ws_c.send_json({"recipient_id": user_b["id"], "content": "from c"})
                denied = ws_c.receive_json()
                assert denied.get("error")

    history = client.get(f"/chat/messages?with_user_id={user_b['id']}", headers=headers_a)
    assert history.status_code == 200
    contents = [row["content"] for row in history.json()]
    assert "hello partner" in contents
    assert "from c" not in contents
    unmatched = client.post(
        "/chat/messages",
        headers=auth_header(client, "c@example.com")[0],
        json={"recipient_id": user_b["id"], "content": "should fail"},
    )
    assert unmatched.status_code == 403


def test_published_demo_login_requires_viewer(client, monkeypatch):
    monkeypatch.setenv("CURSOR_APP_ID", "app_test")
    monkeypatch.setenv("CURSOR_APP_IDENTITY_ISSUER", "https://identity.example")
    denied = client.post("/api/auth/demo")
    assert denied.status_code == 401
    assert denied.json()["detail"] == "Sign in to explore the demo"


def test_api_prefix_register_and_demo_login(client):
    created = client.post(
        "/api/auth/register",
        json={"email": "prefix@example.com", "password": "Password123", "full_name": "Prefix", "date_of_birth": "1991-01-01"},
    )
    assert created.status_code == 200, created.text
    demo = client.post("/api/auth/demo")
    assert demo.status_code == 200, demo.text
    me = client.get("/api/auth/me", headers={"Authorization": f"Bearer {demo.json()['access_token']}"})
    assert me.status_code == 200
    assert me.json()["email"] == "alex@example.com"
    assert me.json()["date_of_birth"]


def test_register_accepts_optional_date_of_birth(client):
    created = register_user(client, "dob@example.com", date_of_birth="1990-01-01")
    headers, _ = auth_header(client, "dob@example.com")
    me = client.get("/auth/me", headers=headers).json()
    assert me["date_of_birth"] == "1990-01-01"
    assert created["public_id"]
    assert date.fromisoformat(me["date_of_birth"]).year == 1990
