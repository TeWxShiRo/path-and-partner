import pyotp

from tests.conftest import adult_profile, auth_header, register_user


def _admin_header(client, email):
    client.cookies.clear()
    login = client.post("/auth/token", data={"username": email, "password": "Password123"})
    assert login.status_code == 200, login.text
    challenge = login.json()["challenge_token"]
    setup = client.post("/auth/2fa/setup", json={"challenge_token": challenge})
    confirmed = client.post("/auth/2fa/confirm", json={"challenge_token": challenge, "code": pyotp.TOTP(setup.json()["secret"]).now()})
    token = confirmed.json()["access_token"]
    return {"Authorization": f"Bearer {token}"}, token


def test_verification_coming_soon_without_persona_keys(client):
    register_user(client, "soon@example.com", date_of_birth="1990-01-01")
    headers, _ = auth_header(client, "soon@example.com")
    started = client.post("/verification/start", headers=headers)
    assert started.status_code == 200
    assert started.json()["coming_soon"] is True
    assert client.get("/auth/me", headers=headers).json()["verification_status"] == "unverified"


def test_verified_only_filter_and_badge(client):
    register_user(client, "viewer-v@example.com", date_of_birth="1990-01-01")
    register_user(client, "plain-v@example.com", date_of_birth="1991-01-01")
    register_user(client, "checked-v@example.com", date_of_birth="1992-01-01")
    viewer, _ = auth_header(client, "viewer-v@example.com")
    plain, _ = auth_header(client, "plain-v@example.com")
    checked, _ = auth_header(client, "checked-v@example.com")
    client.put("/discovery/profile", headers=viewer, json=adult_profile(display_name="Viewer"))
    client.put("/discovery/profile", headers=plain, json=adult_profile(display_name="Plain"))
    client.put("/discovery/profile", headers=checked, json=adult_profile(display_name="Checked"))
    from path_partner import engine, find_user_by_email
    from sqlmodel import Session
    with Session(engine) as session:
        user = find_user_by_email(session, "checked-v@example.com")
        user.verification_status = "verified"
        session.add(user)
        session.commit()
    all_hits = client.post("/discovery/search/members", headers=viewer, json={"query": ""}).json()["hits"]
    assert any(hit["display_name"] == "Checked" and hit["verified"] for hit in all_hits)
    verified_hits = client.post("/discovery/search/members", headers=viewer, json={"query": "", "verified_only": True}).json()["hits"]
    assert verified_hits
    assert all(hit["verified"] for hit in verified_hits)
    assert all(hit["display_name"] != "Plain" for hit in verified_hits)


def test_admin_can_list_verification_status(client):
    register_user(client, "admin-v@example.com", date_of_birth="1988-01-01")
    register_user(client, "member-v@example.com", date_of_birth="1990-01-01")
    member_headers, _ = auth_header(client, "member-v@example.com")
    denied = client.get("/admin/verifications", headers=member_headers)
    assert denied.status_code == 403
    from path_partner import engine, find_user_by_email
    from sqlmodel import Session
    with Session(engine) as session:
        admin = find_user_by_email(session, "admin-v@example.com")
        admin.is_admin = True
        session.add(admin)
        session.commit()
    admin_headers, _ = _admin_header(client, "admin-v@example.com")
    rows = client.get("/admin/verifications", headers=admin_headers)
    assert rows.status_code == 200
    assert any(row["verification_status"] == "unverified" for row in rows.json())
