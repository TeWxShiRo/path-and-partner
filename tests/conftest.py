import os
import tempfile

_fd, _DB_PATH = tempfile.mkstemp(suffix=".db")
os.close(_fd)

os.environ["DATABASE_URL"] = f"sqlite:///{_DB_PATH}"
os.environ["SECRET_KEY"] = "unit-test-secret-key-please-change"
os.environ["ENVIRONMENT"] = "test"
os.environ["THROTTLE_STORE"] = os.path.join(tempfile.gettempdir(), "path-partner-test-throttle.json")
os.environ["CORS_ORIGINS"] = "*"
for _key in (
    "ALGOLIA_APP_ID",
    "ALGOLIA_ADMIN_API_KEY",
    "ALGOLIA_SEARCH_API_KEY",
    "OPENAI_API_KEY",
    "ANTHROPIC_API_KEY",
    "SENTRY_DSN",
    "RESEND_API_KEY",
    "POSTMARK_API_KEY",
    "S3_BUCKET",
    "CURSOR_APP_ID",
    "CURSOR_APP_IDENTITY_ISSUER",
):
    os.environ.pop(_key, None)

import pytest
from fastapi.testclient import TestClient
from sqlmodel import SQLModel

import path_partner
import security  # noqa: F401
import two_factor  # noqa: F401
from path_partner import engine

app = path_partner.app
import discovery  # noqa: F401
import search
import social  # noqa: F401
import recommendations  # noqa: F401


@pytest.fixture
def client():
    SQLModel.metadata.drop_all(engine)
    SQLModel.metadata.create_all(engine)
    search.set_search_client(None)
    search._indexes_configured = False
    with TestClient(app) as test_client:
        yield test_client
    search.set_search_client(None)


def register_user(client, email, password="Password123", full_name="Test User", date_of_birth=None):
    payload = {"email": email, "password": password, "full_name": full_name}
    if date_of_birth:
        payload["date_of_birth"] = date_of_birth
    response = client.post("/auth/register", json=payload, headers=_csrf_headers(client))
    assert response.status_code == 200, response.text
    return response.json()


def _csrf_headers(client):
    token = client.cookies.get("pp_csrf")
    return {"X-CSRF-Token": token} if token else {}


def login(client, email, password="Password123"):
    response = client.post("/auth/token", data={"username": email, "password": password}, headers=_csrf_headers(client))
    return response


def auth_header(client, email, password="Password123"):
    response = login(client, email, password)
    assert response.status_code == 200, response.text
    token = response.json()["access_token"]
    return {"Authorization": f"Bearer {token}"}, token


def adult_profile(**overrides):
    data = {
        "display_name": "Alex",
        "bio": "Trail runs and long conversations.",
        "values": ["honesty", "growth"],
        "interests": ["hiking", "cooking"],
        "relationship_intent": "long_term",
        "city_id": "ann_arbor_mi",
        "location_opt_in": True,
        "discovery_opt_in": True,
        "visibility": "discoverable",
        "preferred_age_min": 21,
        "preferred_age_max": 40,
        "date_of_birth": "1996-04-12",
    }
    data.update(overrides)
    return data
