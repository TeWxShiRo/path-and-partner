from sqlmodel import Session, select

from integrations import set_text_moderator
from path_partner import User, engine
from tests.conftest import adult_profile, auth_header, register_user
from tests.test_discovery import _adult


def test_like_creates_match_and_lists(client):
    a_headers, a_me, _ = _adult(client, "like-a@example.com", "Alex")
    b_headers, b_me, _ = _adult(client, "like-b@example.com", "Blair")
    first = client.post("/discovery/likes", headers=a_headers, json={"public_id": b_me["public_id"]})
    assert first.status_code == 200
    assert first.json()["matched"] is False
    second = client.post("/discovery/likes", headers=b_headers, json={"public_id": a_me["public_id"]})
    assert second.status_code == 200
    assert second.json()["matched"] is True
    matches = client.get("/discovery/matches", headers=a_headers)
    assert any(item["display_name"] == "Blair" for item in matches.json())


def test_report_block_and_admin_queue(client):
    reporter_headers, _, _ = _adult(client, "reporter@example.com", "Riley")
    _, target, _ = _adult(client, "target@example.com", "Target")
    register_user(client, "admin@example.com", date_of_birth="1985-01-01")
    with Session(engine) as session:
        from path_partner import find_user_by_email
        admin = find_user_by_email(session, "admin@example.com")
        admin.is_admin = True
        session.add(admin)
        session.commit()
    from tests.test_persona_flow import _admin_header
    admin_headers, _ = _admin_header(client, "admin@example.com")

    created = client.post(
        "/reports",
        headers=reporter_headers,
        json={"target_type": "member", "target_id": target["public_id"], "reason": "spam", "also_block": True},
    )
    assert created.status_code == 200
    hidden = client.get(f"/discovery/members/{target['public_id']}", headers=reporter_headers)
    assert hidden.status_code == 404

    denied = client.get("/admin/reports", headers=reporter_headers)
    assert denied.status_code == 403
    queue = client.get("/admin/reports", headers=admin_headers)
    assert queue.status_code == 200
    assert any(item["reason"] == "spam" for item in queue.json())
    report_id = queue.json()[0]["id"]
    resolved = client.post(
        f"/admin/reports/{report_id}",
        headers=admin_headers,
        json={"status": "resolved", "hide_target": True},
    )
    assert resolved.status_code == 200
    assert resolved.json()["status"] == "resolved"


def test_community_posts_and_flagged_moderation(client):
    headers, _, _ = _adult(client, "poster@example.com", "Poster")
    community = client.post(
        "/communities",
        headers=headers,
        json={"name": "Walk Club", "description": "Easy walks", "visibility": "public", "is_online": True},
    ).json()
    post = client.post(
        f"/communities/{community['public_id']}/posts",
        headers=headers,
        json={"title": "Sunday loop", "body": "Join if you like easy miles."},
    )
    assert post.status_code == 200
    listed = client.get(f"/communities/{community['public_id']}/posts", headers=headers)
    assert any(item["title"] == "Sunday loop" for item in listed.json())

    set_text_moderator(lambda text: {"flagged": "flagme" in text, "provider": "test", "categories": ["violence"]})
    flagged = client.post(
        f"/communities/{community['public_id']}/posts",
        headers=headers,
        json={"title": "flagme", "body": "this should be queued"},
    )
    assert flagged.status_code == 200
    assert flagged.json()["moderation_status"] == "flagged"
    set_text_moderator(None)

    with Session(engine) as session:
        from path_partner import find_user_by_email
        admin_user = find_user_by_email(session, "poster@example.com")
        admin_user.is_admin = True
        session.add(admin_user)
        session.commit()
    queue = client.get("/admin/reports", headers=headers)
    assert any(item["source"] == "moderation" for item in queue.json())


def test_recommendations_and_ai_fallbacks(client):
    headers, _, _ = _adult(client, "recs@example.com", "Recs", values=["honesty"], interests=["hiking"])
    _adult(client, "recs-match@example.com", "Hiker", values=["honesty"], interests=["hiking"])
    members = client.get("/discovery/recommendations/members", headers=headers)
    assert members.status_code == 200
    assert any(item["display_name"] == "Hiker" for item in members.json())
    communities = client.get("/discovery/recommendations/communities", headers=headers)
    assert communities.status_code == 200
    prompt = client.get("/ai/checkin-prompt", headers=headers)
    assert prompt.status_code == 200
    assert prompt.json()["prompt"]
    ice = client.post(
        "/ai/icebreaker",
        headers=headers,
        json={"public_id": members.json()[0]["public_id"]},
    )
    assert ice.status_code == 200
    assert ice.json()["icebreaker"]


def test_verification_stub_and_console_email(client, capsys):
    created = register_user(client, "verify@example.com", date_of_birth="1991-02-02")
    headers, _ = auth_header(client, "verify@example.com")
    status = client.get("/verification/status", headers=headers)
    assert status.json()["provider"] == "coming_soon"
    started = client.post("/verification/start", headers=headers)
    assert started.json()["coming_soon"] is True
    assert started.json()["detail"] == "ID verification is coming soon."
    assert client.get("/verification/status", headers=headers).json()["status"] == "unverified"
    captured = capsys.readouterr()
    assert "Welcome to Path & Partner" in captured.out
    assert created["email"] == "verify@example.com"


def test_underage_registration_is_rejected(client):
    response = client.post(
        "/auth/register",
        json={"email": "minor@example.com", "password": "Password123", "date_of_birth": "2015-01-01"},
    )
    assert response.status_code == 403


def test_integrations_degrade_without_keys(client):
    from integrations import get_image_moderator, moderate_text, send_email, store_image

    assert moderate_text("hello")["flagged"] is False
    assert get_image_moderator().moderate("/tmp/x.jpg")["provider"] == "noop"
    assert send_email("a@example.com", "Hi", "Body")["provider"] == "console"
    url = store_image("avatar.jpg", b"fake-image", "image/jpeg")
    assert url.startswith("/media/photos/")
