from tests.conftest import adult_profile, auth_header, register_user


def test_weak_password_is_rejected(client):
    response = client.post(
        "/auth/register",
        json={"email": "weak@example.com", "password": "password123", "date_of_birth": "1990-01-01"},
    )
    assert response.status_code == 400
    assert "Password" in response.json()["detail"]


def test_login_lockout_after_repeated_failures(client):
    register_user(client, "lock@example.com", date_of_birth="1990-01-01")
    for _ in range(5):
        failed = client.post("/auth/token", data={"username": "lock@example.com", "password": "WrongPass1"})
        assert failed.status_code == 400
    locked = client.post("/auth/token", data={"username": "lock@example.com", "password": "Password123"})
    assert locked.status_code == 429


def test_refresh_rotates_and_logout_revokes(client):
    register_user(client, "rotate@example.com", date_of_birth="1990-01-01")
    login = client.post("/auth/token", data={"username": "rotate@example.com", "password": "Password123"})
    assert login.status_code == 200
    refresh = login.json()["refresh_token"]
    csrf = client.cookies.get("pp_csrf")
    rotated = client.post("/auth/refresh", json={"refresh_token": refresh}, headers={"X-CSRF-Token": csrf} if csrf else {})
    assert rotated.status_code == 200
    csrf = client.cookies.get("pp_csrf")
    headers = {"X-CSRF-Token": csrf} if csrf else {}
    reused = client.post("/auth/refresh", json={"refresh_token": refresh}, headers=headers)
    assert reused.status_code == 401
    client.post("/auth/logout", json={"refresh_token": rotated.json()["refresh_token"]}, headers=headers)
    after = client.post("/auth/refresh", json={"refresh_token": rotated.json()["refresh_token"]}, headers=headers)
    assert after.status_code == 401


def test_chat_idor_is_rejected(client):
    register_user(client, "idor-a@example.com", date_of_birth="1990-01-01")
    register_user(client, "idor-b@example.com", date_of_birth="1991-01-01")
    register_user(client, "idor-c@example.com", date_of_birth="1992-01-01")
    headers_a, _ = auth_header(client, "idor-a@example.com")
    headers_b, _ = auth_header(client, "idor-b@example.com")
    user_b = client.get("/auth/me", headers=headers_b).json()
    blocked = client.get(f"/chat/messages?with_user_id={user_b['id']}", headers=headers_a)
    assert blocked.status_code == 403
    profile = client.put("/discovery/profile", headers=headers_b, json=adult_profile())
    assert profile.status_code == 200
    stolen = client.get("/discovery/profile", headers=headers_a)
    assert stolen.status_code == 404


def test_admin_route_rejects_member(client):
    register_user(client, "member-admin@example.com", date_of_birth="1990-01-01")
    headers, _ = auth_header(client, "member-admin@example.com")
    response = client.get("/admin/reports", headers=headers)
    assert response.status_code == 403


def test_search_injection_payload_does_not_error(client):
    register_user(client, "searcher@example.com", date_of_birth="1990-01-01")
    headers, _ = auth_header(client, "searcher@example.com")
    client.put("/discovery/profile", headers=headers, json=adult_profile())
    response = client.post(
        "/discovery/search/members",
        headers=headers,
        json={"query": "'; DROP TABLE user; --"},
    )
    assert response.status_code == 200
    assert "hits" in response.json()


def test_security_headers_are_set(client):
    response = client.get("/api")
    assert response.headers["x-content-type-options"] == "nosniff"
    assert response.headers["x-frame-options"] == "DENY"
    assert "frame-ancestors 'none'" in response.headers["content-security-policy"]


def test_sensitive_fields_are_encrypted_at_rest(client):
    register_user(client, "secret@example.com", full_name="Secret Name", date_of_birth="1990-01-01")
    headers, _ = auth_header(client, "secret@example.com")
    saved = client.post("/health/logs", headers=headers, json={"metric_type": "sleep", "value": "7h", "notes": "private"})
    assert saved.status_code == 200
    assert saved.json()["value"] == "7h"
    from path_partner import HealthLog, User, engine, find_user_by_email
    from sqlmodel import Session, select
    with Session(engine) as session:
        user = find_user_by_email(session, "secret@example.com")
        assert user.email.startswith("enc:")
        assert user.date_of_birth is None
        assert user.dob_secret.startswith("enc:")
        log = session.exec(select(HealthLog).where(HealthLog.user_id == user.id)).first()
        assert log.value.startswith("enc:")
        assert log.notes.startswith("enc:")
    me = client.get("/auth/me", headers=headers).json()
    assert me["email"] == "secret@example.com"
    assert me["date_of_birth"] == "1990-01-01"
