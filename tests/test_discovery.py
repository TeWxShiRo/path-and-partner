from tests.conftest import adult_profile, auth_header, register_user


def _adult(client, email, display_name, **overrides):
    register_user(client, email, date_of_birth=overrides.pop("date_of_birth", "1995-05-05"))
    headers, _ = auth_header(client, email)
    profile = adult_profile(display_name=display_name, **overrides)
    response = client.put("/discovery/profile", headers=headers, json=profile)
    assert response.status_code == 200, response.text
    me = client.get("/auth/me", headers=headers).json()
    return headers, me, response.json()


def test_age_gate_blocks_underage_and_missing_dob(client):
    register_user(client, "nodob@example.com")
    headers, _ = auth_header(client, "nodob@example.com")
    payload = adult_profile()
    payload.pop("date_of_birth")
    missing = client.put("/discovery/profile", headers=headers, json=payload)
    assert missing.status_code == 403

    blocked_register = client.post(
        "/auth/register",
        json={"email": "teen@example.com", "password": "password123", "date_of_birth": "2012-01-01"},
    )
    assert blocked_register.status_code == 403
    register_user(client, "teen@example.com")
    teen_headers, _ = auth_header(client, "teen@example.com")
    underage = client.put("/auth/me", headers=teen_headers, json={"date_of_birth": "2012-01-01"})
    assert underage.status_code == 403
    search = client.post("/discovery/search/members", headers=teen_headers, json={"query": ""})
    assert search.status_code == 403


def test_hidden_and_opted_out_profiles_are_not_searchable(client):
    viewer_headers, _, _ = _adult(client, "viewer@example.com", "Viewer")
    hidden_headers, hidden_me, _ = _adult(
        client,
        "hidden@example.com",
        "Hidden",
        discovery_opt_in=False,
        visibility="hidden",
    )
    visible_headers, visible_me, _ = _adult(client, "visible@example.com", "Visible")

    results = client.post("/discovery/search/members", headers=viewer_headers, json={"query": ""})
    assert results.status_code == 200
    names = [hit["display_name"] for hit in results.json()["hits"]]
    assert "Visible" in names
    assert "Hidden" not in names
    assert "Viewer" not in names

    hidden_view = client.get(f"/discovery/members/{hidden_me['public_id']}", headers=viewer_headers)
    assert hidden_view.status_code == 404
    visible_view = client.get(f"/discovery/members/{visible_me['public_id']}", headers=viewer_headers)
    assert visible_view.status_code == 200
    assert "email" not in visible_view.json()
    assert visible_headers


def test_blocking_hides_members_in_both_directions(client):
    a_headers, a_me, _ = _adult(client, "block-a@example.com", "Alex")
    b_headers, b_me, _ = _adult(client, "block-b@example.com", "Blair")

    before = client.post("/discovery/search/members", headers=a_headers, json={"query": ""})
    assert any(hit["display_name"] == "Blair" for hit in before.json()["hits"])

    blocked = client.post("/discovery/blocks", headers=a_headers, json={"public_id": b_me["public_id"]})
    assert blocked.status_code == 200

    a_results = client.post("/discovery/search/members", headers=a_headers, json={"query": ""})
    b_results = client.post("/discovery/search/members", headers=b_headers, json={"query": ""})
    assert all(hit["display_name"] != "Blair" for hit in a_results.json()["hits"])
    assert all(hit["display_name"] != "Alex" for hit in b_results.json()["hits"])
    assert client.get(f"/discovery/members/{b_me['public_id']}", headers=a_headers).status_code == 404
    assert client.get(f"/discovery/members/{a_me['public_id']}", headers=b_headers).status_code == 404


def test_exact_location_is_rejected_and_city_list_is_coarse(client):
    headers, _, _ = _adult(client, "city@example.com", "Casey")
    rejected = client.put(
        "/discovery/profile",
        headers=headers,
        json={**adult_profile(display_name="Casey"), "lat": 42.28, "lng": -83.74, "address": "123 Main"},
    )
    assert rejected.status_code == 422
    cities = client.get("/discovery/cities")
    assert cities.status_code == 200
    assert all("lat" not in city and "lng" not in city for city in cities.json())


def test_communities_create_join_and_list(client):
    owner_headers, _, _ = _adult(client, "owner@example.com", "Owner")
    member_headers, _, _ = _adult(client, "joiner@example.com", "Joiner")
    created = client.post(
        "/communities",
        headers=owner_headers,
        json={
            "name": "Ann Arbor Mindful Hikers",
            "description": "Weekend walks",
            "values": ["growth"],
            "topics": ["hiking"],
            "category": "outdoors",
            "city_id": "ann_arbor_mi",
            "visibility": "public",
        },
    )
    assert created.status_code == 200, created.text
    public_id = created.json()["public_id"]
    joined = client.post(f"/communities/{public_id}/join", headers=member_headers)
    assert joined.status_code == 200
    assert joined.json()["member_count"] == 2
    listed = client.get("/communities", headers=member_headers)
    assert any(item["public_id"] == public_id for item in listed.json())

    private = client.post(
        "/communities",
        headers=owner_headers,
        json={"name": "Private circle", "visibility": "private", "is_online": True},
    )
    private_id = private.json()["public_id"]
    outsider = client.get(f"/communities/{private_id}", headers=member_headers)
    assert outsider.status_code == 404
    search = client.post("/discovery/search/communities", headers=member_headers, json={"query": "Hikers"})
    names = [hit["name"] for hit in search.json()["hits"]]
    assert "Ann Arbor Mindful Hikers" in names
    assert "Private circle" not in names
