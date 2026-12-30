from sqlmodel import Session, select

from path_partner import HealthLog, SpiritualEntry, User, WalletConnection, engine
from search import (
    COMMUNITIES_INDEX_SETTINGS,
    FORBIDDEN_INDEX_FIELDS,
    MEMBERS_INDEX_SETTINGS,
    SearchOutbox,
    process_search_outbox,
    serialize_community,
    serialize_member,
    set_search_client,
)
from discovery import Community, DiscoveryProfile
from tests.conftest import adult_profile, auth_header, register_user
from tests.test_discovery import _adult


class FakeAlgolia:
    def __init__(self):
        self.saved = []
        self.deleted = []
        self.settings = {}
        self.searches = []
        self.next_hits = []

    def save_objects(self, index_name, objects):
        self.saved.append((index_name, list(objects)))
        return [{"ok": True}]

    def delete_objects(self, index_name, object_ids):
        self.deleted.append((index_name, list(object_ids)))
        return [{"ok": True}]

    def search_single_index(self, index_name, search_params):
        self.searches.append((index_name, search_params))
        return {"hits": list(self.next_hits)}

    def set_settings(self, index_name, index_settings):
        self.settings[index_name] = index_settings
        return {"ok": True}


def test_index_settings_cover_facets_ranking_and_geo():
    assert "values" in " ".join(MEMBERS_INDEX_SETTINGS["searchableAttributes"])
    assert "searchable(values)" in MEMBERS_INDEX_SETTINGS["attributesForFaceting"]
    assert "age" in MEMBERS_INDEX_SETTINGS["numericAttributesForFiltering"]
    assert MEMBERS_INDEX_SETTINGS["customRanking"][0].startswith("desc(profile_completeness)")
    assert "searchable(topics)" in COMMUNITIES_INDEX_SETTINGS["attributesForFaceting"]
    assert COMMUNITIES_INDEX_SETTINGS["customRanking"][0].startswith("desc(member_count)")


def test_serializers_never_include_private_or_exact_location_fields(client):
    headers, me, _ = _adult(client, "safe@example.com", "Safe")
    client.post("/health/logs", headers=headers, json={"metric_type": "sleep", "value": "8", "notes": "secret"})
    client.post("/spiritual/entries", headers=headers, json={"title": "Journal", "content": "private"})
    client.post("/crypto/wallets", headers=headers, json={"address": "0xabc", "label": "main"})

    with Session(engine) as session:
        from path_partner import find_user_by_email
        user = find_user_by_email(session, "safe@example.com")
        profile = session.exec(select(DiscoveryProfile).where(DiscoveryProfile.user_id == user.id)).first()
        record = serialize_member(user, profile)
        assert record is not None
        keys = {key.lower() for key in record}
        assert keys.isdisjoint(FORBIDDEN_INDEX_FIELDS)
        blob = str(record)
        assert user.email not in blob
        assert "secret" not in blob
        assert "private" not in blob
        assert "0xabc" not in blob
        assert record["_geoloc"]["lat"] == 42.2808
        assert "address" not in record
        assert me["email"] not in blob

        community = Community(
            public_id="comm-1",
            name="Hikers",
            description="Walks",
            values=["growth"],
            topics=["hiking"],
            city_id="ann_arbor_mi",
            owner_id=user.id,
        )
        community_record = serialize_community(community)
        assert community_record["_geoloc"]["lng"] == -83.7430
        assert "owner_id" not in community_record


def test_outbox_syncs_and_deletes_with_mocked_algolia(client):
    fake = FakeAlgolia()
    set_search_client(fake)
    headers, me, _ = _adult(client, "sync@example.com", "SyncMe")
    process_search_outbox  # imported for readability
    with Session(engine) as session:
        process_search_outbox(session)
        jobs = session.exec(select(SearchOutbox)).all()
        assert jobs
        assert all(job.processed_at is not None for job in jobs)

    saved_records = [record for _, objects in fake.saved for record in objects]
    assert any(record["display_name"] == "SyncMe" for record in saved_records)
    member_record = next(record for record in saved_records if record["display_name"] == "SyncMe")
    assert member_record["objectID"] == f"member_{me['public_id']}"
    assert "email" not in member_record

    hidden = client.put(
        "/discovery/profile",
        headers=headers,
        json=adult_profile(display_name="SyncMe", discovery_opt_in=False, visibility="hidden"),
    )
    assert hidden.status_code == 200
    deleted_ids = [object_id for _, ids in fake.deleted for object_id in ids]
    assert f"member_{me['public_id']}" in deleted_ids


def test_search_uses_mocked_algolia_then_enforces_blocks_and_visibility(client):
    fake = FakeAlgolia()
    set_search_client(fake)
    viewer_headers, viewer, _ = _adult(client, "search-viewer@example.com", "Viewer")
    _, visible, _ = _adult(client, "search-visible@example.com", "Visible")
    hidden_headers, hidden, _ = _adult(
        client,
        "search-hidden@example.com",
        "Hidden",
        discovery_opt_in=False,
        visibility="hidden",
    )
    fake.next_hits = [
        {"objectID": f"member_{visible['public_id']}"},
        {"objectID": f"member_{hidden['public_id']}"},
        {"objectID": f"member_{viewer['public_id']}"},
    ]
    response = client.post(
        "/discovery/search/members",
        headers=viewer_headers,
        json={"query": "Visible", "values": ["honesty"], "age_min": 21, "age_max": 40},
    )
    assert response.status_code == 200
    body = response.json()
    assert body["source"] == "algolia"
    names = [hit["display_name"] for hit in body["hits"]]
    assert names == ["Visible"]
    assert fake.searches
    filters = fake.searches[-1][1]["filters"]
    assert "visibility:discoverable" in filters
    assert "is_adult:true" in filters
    assert hidden_headers

    client.post("/discovery/blocks", headers=viewer_headers, json={"public_id": visible["public_id"]})
    blocked = client.post("/discovery/search/members", headers=viewer_headers, json={"query": ""})
    assert blocked.json()["hits"] == []


def test_database_fallback_without_algolia_keys(client):
    set_search_client(None)
    viewer_headers, _, _ = _adult(client, "fallback-viewer@example.com", "Viewer")
    _adult(client, "fallback-match@example.com", "Hiker", interests=["hiking"], city_id="ann_arbor_mi")
    response = client.post(
        "/discovery/search/members",
        headers=viewer_headers,
        json={"query": "hiking", "near_me": True, "city_id": "ann_arbor_mi", "radius_km": 50},
    )
    assert response.status_code == 200
    assert response.json()["source"] == "database"
    assert any(hit["display_name"] == "Hiker" for hit in response.json()["hits"])


def test_near_me_search_sends_city_center_geo_params(client):
    fake = FakeAlgolia()
    set_search_client(fake)
    headers, _, _ = _adult(client, "geo@example.com", "Geo")
    fake.next_hits = []
    client.post(
        "/discovery/search/members",
        headers=headers,
        json={"query": "", "near_me": True, "city_id": "chicago_il", "radius_km": 100},
    )
    params = fake.searches[-1][1]
    assert params["aroundLatLng"] == "41.8781,-87.6298"
    assert params["aroundRadius"] == 100000
    assert params["aroundPrecision"] == 10000
