import hashlib
import hmac
import json

from path_partner import settings
from tests.conftest import adult_profile, auth_header, register_user


def test_public_config_reports_integrations_without_secrets(client):
    data = client.get("/config/public").json()
    assert "integrations" in data
    blob = json.dumps(data)
    assert "password" not in blob
    assert data["integrations"]["algolia"] is False


def test_persona_webhook_updates_status(client, monkeypatch):
    register_user(client, "verify-hook@example.com", date_of_birth="1990-01-01")
    headers, _ = auth_header(client, "verify-hook@example.com")
    public_id = client.get("/auth/me", headers=headers).json()["public_id"]
    monkeypatch.setattr(settings, "PERSONA_WEBHOOK_SECRET", "whsec_test")
    body = json.dumps({
        "data": {"attributes": {"status": "approved", "reference-id": public_id}}
    }).encode()
    timestamp = "1710000000"
    signature = hmac.new(b"whsec_test", f"{timestamp}.".encode() + body, hashlib.sha256).hexdigest()
    denied = client.post("/verification/webhook", content=body, headers={"Persona-Signature": "t=1,v1=nope"})
    assert denied.status_code == 401
    ok = client.post(
        "/verification/webhook",
        content=body,
        headers={"Persona-Signature": f"t={timestamp},v1={signature}", "Content-Type": "application/json"},
    )
    assert ok.status_code == 200
    assert client.get("/verification/status", headers=headers).json()["status"] == "verified"


def test_discovery_verification_flag(client, monkeypatch):
    register_user(client, "gate@example.com", date_of_birth="1991-01-01")
    headers, _ = auth_header(client, "gate@example.com")
    monkeypatch.setattr(settings, "DISCOVERY_REQUIRE_VERIFICATION", True)
    blocked = client.put("/discovery/profile", headers=headers, json=adult_profile())
    assert blocked.status_code == 403
    monkeypatch.setattr(settings, "DISCOVERY_REQUIRE_VERIFICATION", False)
    allowed = client.put("/discovery/profile", headers=headers, json=adult_profile())
    assert allowed.status_code == 200


def test_push_token_registration(client):
    register_user(client, "push@example.com")
    headers, _ = auth_header(client, "push@example.com")
    response = client.post("/notifications/token", headers=headers, json={"token": "ExponentPushToken[test]"})
    assert response.status_code == 200
