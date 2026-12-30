from pathlib import Path

from sqlalchemy import inspect
from sqlmodel import SQLModel

from path_partner import engine, ensure_schema
from tests.conftest import _csrf_headers


def test_secret_column_migration_is_postgres_safe():
    source = Path("path_partner.py").read_text()
    assert "BOOLEAN DEFAULT FALSE" in source
    assert "BOOLEAN DEFAULT 0" not in source.split("def ensure_secret_columns", 1)[1].split("def protect_existing_users", 1)[0]
    SQLModel.metadata.create_all(engine)
    ensure_schema()
    columns = {column["name"] for column in inspect(engine).get_columns("user")}
    assert {"email_lookup", "dob_secret", "totp_secret", "totp_enabled"} <= columns


def test_demo_login_works_after_schema_ensure(client):
    response = client.post("/api/auth/demo")
    assert response.status_code == 200, response.text
    me = client.get("/api/auth/me")
    assert me.status_code == 200
    assert me.json()["email"] == "alex@example.com"


def test_signup_signin_and_demo_regression(client):
    created = client.post(
        "/api/auth/register",
        json={"email": "mobile-reg@example.com", "password": "Password123", "full_name": "Mobile", "date_of_birth": "1992-02-02"},
    )
    assert created.status_code == 200, created.text
    login = client.post("/api/auth/token", data={"username": "mobile-reg@example.com", "password": "Password123"})
    assert login.status_code == 200, login.text
    me = client.get("/api/auth/me")
    assert me.status_code == 200
    assert me.json()["email"] == "mobile-reg@example.com"
    client.post("/api/auth/logout", json={}, headers=_csrf_headers(client))
    demo = client.post("/api/auth/demo", headers=_csrf_headers(client))
    assert demo.status_code == 200, demo.text
    demo_me = client.get("/api/auth/me")
    assert demo_me.status_code == 200
    assert demo_me.json()["date_of_birth"]
