import pyotp

from tests.conftest import auth_header, register_user


def _enable(client, email):
    headers, _ = auth_header(client, email)
    setup = client.post("/auth/2fa/setup", headers=headers, json={})
    assert setup.status_code == 200, setup.text
    secret = setup.json()["secret"]
    code = pyotp.TOTP(secret).now()
    confirmed = client.post("/auth/2fa/confirm", headers=headers, json={"code": code})
    assert confirmed.status_code == 200, confirmed.text
    return secret, confirmed.json()["recovery_codes"]


def test_totp_challenge_and_recovery_code(client):
    register_user(client, "totp@example.com", date_of_birth="1990-01-01")
    secret, codes = _enable(client, "totp@example.com")
    client.cookies.clear()
    challenged = client.post("/auth/token", data={"username": "totp@example.com", "password": "Password123"})
    assert challenged.status_code == 200
    assert challenged.json()["two_factor_required"] is True
    assert "access_token" not in challenged.json()
    bad = client.post("/auth/2fa/verify", json={"challenge_token": challenged.json()["challenge_token"], "code": "000000"})
    assert bad.status_code == 400
    ok = client.post("/auth/2fa/verify", json={
        "challenge_token": challenged.json()["challenge_token"],
        "code": pyotp.TOTP(secret).now(),
        "remember_device": True,
    })
    assert ok.status_code == 200
    assert ok.json()["access_token"]
    assert "pp_device=" in ok.headers.get("set-cookie", "")
    client.cookies.clear()
    again = client.post("/auth/token", data={"username": "totp@example.com", "password": "Password123"})
    recovered = client.post("/auth/2fa/verify", json={"challenge_token": again.json()["challenge_token"], "code": codes[0]})
    assert recovered.status_code == 200
    client.cookies.clear()
    reused = client.post("/auth/token", data={"username": "totp@example.com", "password": "Password123"})
    replay = client.post("/auth/2fa/verify", json={"challenge_token": reused.json()["challenge_token"], "code": codes[0]})
    assert replay.status_code == 400


def test_remembered_device_skips_challenge(client):
    register_user(client, "device@example.com", date_of_birth="1990-01-01")
    secret, _ = _enable(client, "device@example.com")
    client.cookies.clear()
    challenged = client.post("/auth/token", data={"username": "device@example.com", "password": "Password123"})
    verified = client.post("/auth/2fa/verify", json={
        "challenge_token": challenged.json()["challenge_token"],
        "code": pyotp.TOTP(secret).now(),
        "remember_device": True,
    })
    assert verified.status_code == 200
    client.cookies.delete("pp_access")
    client.cookies.delete("pp_refresh")
    again = client.post("/auth/token", data={"username": "device@example.com", "password": "Password123"})
    assert again.status_code == 200
    assert again.json().get("access_token")


def test_admin_must_set_up_two_factor(client):
    register_user(client, "admin-2fa@example.com", date_of_birth="1988-01-01")
    from path_partner import engine, find_user_by_email
    from sqlmodel import Session
    with Session(engine) as session:
        admin = find_user_by_email(session, "admin-2fa@example.com")
        admin.is_admin = True
        session.add(admin)
        session.commit()
    login = client.post("/auth/token", data={"username": "admin-2fa@example.com", "password": "Password123"})
    assert login.status_code == 200
    assert login.json()["two_factor_setup_required"] is True
    assert "access_token" not in login.json()


def test_disable_requires_password_and_code(client):
    register_user(client, "disable-2fa@example.com", date_of_birth="1990-01-01")
    secret, _ = _enable(client, "disable-2fa@example.com")
    client.cookies.clear()
    challenged = client.post("/auth/token", data={"username": "disable-2fa@example.com", "password": "Password123"})
    verified = client.post("/auth/2fa/verify", json={"challenge_token": challenged.json()["challenge_token"], "code": pyotp.TOTP(secret).now()})
    headers = {"Authorization": f"Bearer {verified.json()['access_token']}"}
    denied = client.post("/auth/2fa/disable", headers=headers, json={"password": "wrong", "code": pyotp.TOTP(secret).now()})
    assert denied.status_code == 401
    ok = client.post("/auth/2fa/disable", headers=headers, json={"password": "Password123", "code": pyotp.TOTP(secret).now()})
    assert ok.status_code == 200
    assert ok.json()["enabled"] is False


def test_email_codes_stay_disabled(client):
    response = client.post("/auth/2fa/email")
    assert response.status_code == 503
