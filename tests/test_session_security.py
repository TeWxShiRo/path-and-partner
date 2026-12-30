from tests.conftest import register_user


def test_login_sets_httponly_cookies_and_cookie_auth_works(client):
    register_user(client, "cookie@example.com", date_of_birth="1990-01-01")
    login = client.post("/auth/token", data={"username": "cookie@example.com", "password": "Password123"})
    assert login.status_code == 200
    cookie = login.headers.get("set-cookie", "")
    assert "pp_access=" in cookie
    assert "HttpOnly" in cookie
    assert "pp_refresh=" in cookie
    me = client.get("/auth/me")
    assert me.status_code == 200
    assert me.json()["email"] == "cookie@example.com"


def test_cookie_write_requires_csrf_header(client):
    register_user(client, "csrf@example.com", date_of_birth="1990-01-01")
    client.post("/auth/token", data={"username": "csrf@example.com", "password": "Password123"})
    denied = client.put("/auth/me", json={"full_name": "No CSRF"})
    assert denied.status_code == 403
    csrf = client.cookies.get("pp_csrf")
    allowed = client.put("/auth/me", json={"full_name": "With CSRF"}, headers={"X-CSRF-Token": csrf})
    assert allowed.status_code == 200
    assert allowed.json()["full_name"] == "With CSRF"


def test_profile_photo_requires_sign_in(client):
    blocked = client.get("/uploads/missing.jpg")
    assert blocked.status_code == 404
    denied = client.get("/media/photos/missing.jpg")
    assert denied.status_code == 401


def test_field_key_rotation_reads_previous_key(monkeypatch):
    monkeypatch.setenv("FIELD_ENCRYPTION_KEY", "old-field-key")
    monkeypatch.delenv("FIELD_ENCRYPTION_KEY_PREVIOUS", raising=False)
    from security import decrypt_text, encrypt_text
    sealed = encrypt_text("private note")
    monkeypatch.setenv("FIELD_ENCRYPTION_KEY_PREVIOUS", "old-field-key")
    monkeypatch.setenv("FIELD_ENCRYPTION_KEY", "new-field-key")
    assert decrypt_text(sealed) == "private note"
    resealed = encrypt_text(decrypt_text(sealed))
    assert decrypt_text(resealed) == "private note"
    assert resealed != sealed
