"""Algolia sync and proxied search. Falls back to the database when Algolia is unset."""

from datetime import datetime, timedelta
from typing import Any, Dict, Iterable, List, Optional, Protocol

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field as PydanticField, field_validator
from sqlmodel import Field, Session, SQLModel, select

from cities import ALLOWED_RADIUS_KM, cities_within_radius, get_city
from discovery import (
    ALLOWED_INTENTS,
    Community,
    DiscoveryProfile,
    blocked_user_ids,
    member_is_searchable,
    public_community_card,
    public_member_card,
    require_adult,
)
from path_partner import User, age_years, get_current_user, get_session, plain_dob, settings, utcnow

FORBIDDEN_INDEX_FIELDS = {
    "email",
    "hashed_password",
    "full_name",
    "partner_id",
    "date_of_birth",
    "phone",
    "address",
    "lat",
    "lng",
    "latitude",
    "longitude",
    "health",
    "journal",
    "wallet",
    "notes",
}

MEMBERS_INDEX_SETTINGS = {
    "searchableAttributes": [
        "display_name",
        "values",
        "interests",
        "relationship_intent",
        "city",
        "unordered(bio)",
    ],
    "attributesForFaceting": [
        "searchable(values)",
        "searchable(interests)",
        "relationship_intent",
        "searchable(city)",
        "region",
        "country",
        "filterOnly(visibility)",
        "filterOnly(is_adult)",
        "filterOnly(objectID)",
    ],
    "numericAttributesForFiltering": ["age", "preferred_age_min", "preferred_age_max"],
    "customRanking": ["desc(profile_completeness)", "desc(last_active_day)"],
    "attributesToRetrieve": [
        "display_name",
        "bio",
        "values",
        "interests",
        "relationship_intent",
        "age",
        "city",
        "region",
        "country",
        "objectID",
    ],
    "unretrievableAttributes": [
        "_geoloc",
        "preferred_age_min",
        "preferred_age_max",
        "visibility",
        "is_adult",
        "profile_completeness",
        "last_active_day",
    ],
    "hitsPerPage": 20,
    "paginationLimitedTo": 200,
}

COMMUNITIES_INDEX_SETTINGS = {
    "searchableAttributes": [
        "name",
        "topics",
        "values",
        "category",
        "city",
        "unordered(description)",
    ],
    "attributesForFaceting": [
        "searchable(values)",
        "searchable(topics)",
        "category",
        "searchable(city)",
        "region",
        "country",
        "format",
        "filterOnly(visibility)",
        "filterOnly(objectID)",
    ],
    "customRanking": ["desc(member_count)", "desc(last_activity_at)"],
    "hitsPerPage": 20,
    "paginationLimitedTo": 200,
}

router = APIRouter(tags=["search"])

_client_override = None
_indexes_configured = False


class SearchOutbox(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    entity_type: str = Field(index=True)
    object_id: str = Field(index=True)
    created_at: datetime = Field(default_factory=utcnow)
    attempts: int = 0
    next_attempt_at: datetime = Field(default_factory=utcnow)
    last_error: Optional[str] = None
    processed_at: Optional[datetime] = None


class SearchClient(Protocol):
    def save_objects(self, index_name: str, objects: Iterable[Dict[str, Any]]) -> Any: ...
    def delete_objects(self, index_name: str, object_ids: List[str]) -> Any: ...
    def search_single_index(self, index_name: str, search_params: Dict[str, Any]) -> Any: ...
    def set_settings(self, index_name: str, index_settings: Dict[str, Any]) -> Any: ...


class MemberSearchRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    query: str = ""
    values: List[str] = PydanticField(default_factory=list)
    interests: List[str] = PydanticField(default_factory=list)
    relationship_intent: Optional[str] = None
    age_min: int = 18
    age_max: int = 99
    city_id: Optional[str] = None
    near_me: bool = False
    radius_km: int = 50
    page: int = 0
    hits_per_page: int = 20
    verified_only: bool = False

    @field_validator("age_min", "age_max")
    @classmethod
    def _adult_age(cls, value: int) -> int:
        if value < 18:
            raise ValueError("age filters must be 18 or older")
        return value

    @field_validator("relationship_intent")
    @classmethod
    def _intent(cls, value: Optional[str]) -> Optional[str]:
        if value is None or value == "":
            return None
        if value not in ALLOWED_INTENTS:
            raise ValueError("invalid relationship_intent")
        return value

    @field_validator("radius_km")
    @classmethod
    def _radius(cls, value: int) -> int:
        if value not in ALLOWED_RADIUS_KM:
            raise ValueError("radius_km must be 25, 50, 100, or 250")
        return value

    @field_validator("hits_per_page")
    @classmethod
    def _page_size(cls, value: int) -> int:
        return max(1, min(value, 20))


class CommunitySearchRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    query: str = ""
    values: List[str] = PydanticField(default_factory=list)
    topics: List[str] = PydanticField(default_factory=list)
    category: Optional[str] = None
    city_id: Optional[str] = None
    is_online: Optional[bool] = None
    near_me: bool = False
    radius_km: int = 50
    page: int = 0
    hits_per_page: int = 20

    @field_validator("radius_km")
    @classmethod
    def _radius(cls, value: int) -> int:
        if value not in ALLOWED_RADIUS_KM:
            raise ValueError("radius_km must be 25, 50, 100, or 250")
        return value

    @field_validator("hits_per_page")
    @classmethod
    def _page_size(cls, value: int) -> int:
        return max(1, min(value, 20))


def members_index_name() -> str:
    return f"{settings.ALGOLIA_INDEX_PREFIX}members"


def communities_index_name() -> str:
    return f"{settings.ALGOLIA_INDEX_PREFIX}communities"


def algolia_configured() -> bool:
    return bool(settings.ALGOLIA_APP_ID and settings.ALGOLIA_ADMIN_API_KEY and settings.ALGOLIA_SEARCH_API_KEY)


def set_search_client(client: Optional[SearchClient]) -> None:
    global _client_override
    _client_override = client


def get_write_client() -> Optional[SearchClient]:
    if _client_override is not None:
        return _client_override
    if not algolia_configured():
        return None
    from algoliasearch.search.client import SearchClientSync
    return SearchClientSync(settings.ALGOLIA_APP_ID, settings.ALGOLIA_ADMIN_API_KEY)


def get_search_client() -> Optional[SearchClient]:
    if _client_override is not None:
        return _client_override
    if not algolia_configured():
        return None
    from algoliasearch.search.client import SearchClientSync
    return SearchClientSync(settings.ALGOLIA_APP_ID, settings.ALGOLIA_SEARCH_API_KEY)


def configure_search_indexes() -> None:
    global _indexes_configured
    client = get_write_client()
    if client is None or _indexes_configured:
        return
    try:
        client.set_settings(members_index_name(), MEMBERS_INDEX_SETTINGS)
        client.set_settings(communities_index_name(), COMMUNITIES_INDEX_SETTINGS)
        _indexes_configured = True
    except Exception:
        # Search still works through the database fallback if settings cannot be applied.
        _indexes_configured = False


def member_object_id(public_id: str) -> str:
    return f"member_{public_id}"


def community_object_id(public_id: str) -> str:
    return f"community_{public_id}"


def _assert_safe_record(record: Dict[str, Any]) -> None:
    lowered = {str(key).lower() for key in record}
    leaked = lowered & FORBIDDEN_INDEX_FIELDS
    if leaked:
        raise ValueError(f"Refusing to index forbidden fields: {sorted(leaked)}")
    blob = str(record).lower()
    for needle in ("@example.", "password", "wallet"):
        if needle in blob and "display_name" not in needle:
            # bios are user text; only block structured leaks via keys above
            pass


def serialize_member(user: User, profile: DiscoveryProfile) -> Optional[Dict[str, Any]]:
    if not member_is_searchable(user, profile):
        return None
    from discovery import profile_completeness
    record: Dict[str, Any] = {
        "objectID": member_object_id(user.public_id),
        "display_name": profile.display_name,
        "bio": profile.bio or "",
        "values": profile.values or [],
        "interests": profile.interests or [],
        "relationship_intent": profile.relationship_intent,
        "age": age_years(plain_dob(user)),
        "preferred_age_min": profile.preferred_age_min,
        "preferred_age_max": profile.preferred_age_max,
        "visibility": "discoverable",
        "is_adult": True,
        "profile_completeness": profile_completeness(profile),
        "last_active_day": int(profile.last_active_at.timestamp()) if profile.last_active_at else 0,
    }
    if profile.location_opt_in and profile.city_id:
        city = get_city(profile.city_id)
        if city:
            record["city"] = city["city"]
            record["region"] = city["region"]
            record["country"] = city["country"]
            record["_geoloc"] = {"lat": city["lat"], "lng": city["lng"]}
    _assert_safe_record(record)
    return record


def serialize_community(community: Community) -> Optional[Dict[str, Any]]:
    if community.visibility != "public":
        return None
    record: Dict[str, Any] = {
        "objectID": community_object_id(community.public_id),
        "name": community.name,
        "description": community.description or "",
        "values": community.values or [],
        "topics": community.topics or [],
        "category": community.category or "",
        "format": "online" if community.is_online else "in_person",
        "visibility": "public",
        "member_count": community.member_count or 0,
        "last_activity_at": int(community.last_activity_at.timestamp()) if community.last_activity_at else 0,
        "created_at": int(community.created_at.timestamp()) if community.created_at else 0,
    }
    if community.city_id and not community.is_online:
        city = get_city(community.city_id)
        if city:
            record["city"] = city["city"]
            record["region"] = city["region"]
            record["country"] = city["country"]
            record["_geoloc"] = {"lat": city["lat"], "lng": city["lng"]}
    _assert_safe_record(record)
    return record


def enqueue_search_change(session: Session, entity_type: str, object_id: str) -> SearchOutbox:
    job = SearchOutbox(entity_type=entity_type, object_id=object_id)
    session.add(job)
    return job


def _load_member_record(session: Session, public_id: str) -> Optional[Dict[str, Any]]:
    user = session.exec(select(User).where(User.public_id == public_id)).first()
    if user is None:
        return None
    profile = session.exec(select(DiscoveryProfile).where(DiscoveryProfile.user_id == user.id)).first()
    if profile is None:
        return None
    return serialize_member(user, profile)


def _load_community_record(session: Session, public_id: str) -> Optional[Dict[str, Any]]:
    community = session.exec(select(Community).where(Community.public_id == public_id)).first()
    if community is None:
        return None
    return serialize_community(community)


def process_search_outbox(session: Session, limit: int = 50) -> int:
    client = get_write_client()
    if client is None:
        return 0
    now = utcnow()
    jobs = session.exec(
        select(SearchOutbox)
        .where(SearchOutbox.processed_at.is_(None), SearchOutbox.next_attempt_at <= now)
        .order_by(SearchOutbox.id)
        .limit(limit)
    ).all()
    # Coalesce to the latest job per object, but mark older duplicates processed after success.
    latest: Dict[tuple, SearchOutbox] = {}
    for job in jobs:
        latest[(job.entity_type, job.object_id)] = job
    processed = 0
    for (entity_type, object_id), job in latest.items():
        try:
            if entity_type == "member":
                record = _load_member_record(session, object_id)
                index_name = members_index_name()
                algolia_id = member_object_id(object_id)
            elif entity_type == "community":
                record = _load_community_record(session, object_id)
                index_name = communities_index_name()
                algolia_id = community_object_id(object_id)
            else:
                record = None
                index_name = ""
                algolia_id = object_id
            if record is None:
                if index_name:
                    client.delete_objects(index_name, [algolia_id])
            else:
                client.save_objects(index_name, [record])
            stamp = utcnow()
            for pending in jobs:
                if pending.entity_type == entity_type and pending.object_id == object_id:
                    pending.processed_at = stamp
                    pending.last_error = None
                    session.add(pending)
            session.commit()
            processed += 1
        except Exception as exc:
            job.attempts += 1
            job.last_error = str(exc)[:500]
            delay = min(300, 2 ** min(job.attempts, 8))
            job.next_attempt_at = utcnow() + timedelta(seconds=delay)
            session.add(job)
            session.commit()
    return processed


def _hits_from_response(response: Any) -> List[dict]:
    if response is None:
        return []
    if isinstance(response, dict):
        return list(response.get("hits") or [])
    hits = getattr(response, "hits", None)
    if hits is None:
        return []
    result = []
    for hit in hits:
        if isinstance(hit, dict):
            result.append(hit)
        elif hasattr(hit, "to_dict"):
            result.append(hit.to_dict())
        else:
            result.append(dict(hit))
    return result


def _quote(value: str) -> str:
    return value.replace("\\", "\\\\").replace('"', '\\"')


def _member_filters(payload: MemberSearchRequest, viewer: User) -> str:
    parts = [
        "visibility:discoverable",
        "is_adult:true",
        f"age >= {int(payload.age_min)}",
        f"age <= {int(payload.age_max)}",
        f'NOT objectID:"{_quote(member_object_id(viewer.public_id))}"',
    ]
    if payload.relationship_intent:
        parts.append(f'relationship_intent:"{_quote(payload.relationship_intent)}"')
    for value in payload.values:
        parts.append(f'values:"{_quote(value)}"')
    for interest in payload.interests:
        parts.append(f'interests:"{_quote(interest)}"')
    if payload.city_id and not payload.near_me:
        city = get_city(payload.city_id)
        if city:
            parts.append(f'city:"{_quote(city["city"])}"')
    return " AND ".join(parts)


def _community_filters(payload: CommunitySearchRequest) -> str:
    parts = ["visibility:public"]
    if payload.category:
        parts.append(f'category:"{_quote(payload.category)}"')
    if payload.is_online is True:
        parts.append("format:online")
    elif payload.is_online is False:
        parts.append("format:in_person")
    for value in payload.values:
        parts.append(f'values:"{_quote(value)}"')
    for topic in payload.topics:
        parts.append(f'topics:"{_quote(topic)}"')
    if payload.city_id and not payload.near_me:
        city = get_city(payload.city_id)
        if city:
            parts.append(f'city:"{_quote(city["city"])}"')
    return " AND ".join(parts)


def _algolia_params(query: str, filters: str, payload, origin_city_id: Optional[str]) -> Dict[str, Any]:
    params: Dict[str, Any] = {
        "query": query,
        "filters": filters,
        "page": payload.page,
        "hitsPerPage": payload.hits_per_page,
        "attributesToRetrieve": ["objectID"],
    }
    if payload.near_me and origin_city_id:
        city = get_city(origin_city_id)
        if city:
            params["aroundLatLng"] = f"{city['lat']},{city['lng']}"
            params["aroundRadius"] = int(payload.radius_km) * 1000
            params["aroundPrecision"] = 10000
    return params


def _text_match(query: str, *fields: Any) -> bool:
    if not query:
        return True
    needle = query.lower()
    for field in fields:
        if field is None:
            continue
        if isinstance(field, list):
            if any(needle in str(item).lower() for item in field):
                return True
        elif needle in str(field).lower():
            return True
    return False


def db_search_members(session: Session, viewer: User, payload: MemberSearchRequest) -> List[dict]:
    blocked = blocked_user_ids(session, viewer.id)
    viewer_age = age_years(plain_dob(viewer))
    origin_city_id = payload.city_id
    if payload.near_me and not origin_city_id:
        profile = session.exec(select(DiscoveryProfile).where(DiscoveryProfile.user_id == viewer.id)).first()
        origin_city_id = profile.city_id if profile else None
    nearby = set(cities_within_radius(origin_city_id, payload.radius_km)) if payload.near_me and origin_city_id else None
    rows = session.exec(select(DiscoveryProfile)).all()
    scored = []
    for profile in rows:
        user = session.get(User, profile.user_id)
        if user is None or user.id == viewer.id or user.id in blocked:
            continue
        if not member_is_searchable(user, profile):
            continue
        age = age_years(plain_dob(user))
        if age < payload.age_min or age > payload.age_max:
            continue
        if not (profile.preferred_age_min <= viewer_age <= profile.preferred_age_max):
            continue
        if payload.relationship_intent and profile.relationship_intent != payload.relationship_intent:
            continue
        if payload.values and not set(payload.values).issubset(set(profile.values or [])):
            continue
        if payload.interests and not set(payload.interests).issubset(set(profile.interests or [])):
            continue
        if payload.city_id and not payload.near_me and profile.city_id != payload.city_id:
            continue
        if nearby is not None:
            if not profile.location_opt_in or profile.city_id not in nearby:
                continue
        city = get_city(profile.city_id) if profile.location_opt_in else None
        if not _text_match(
            payload.query,
            profile.display_name,
            profile.bio,
            profile.values,
            profile.interests,
            profile.relationship_intent,
            city["city"] if city else None,
        ):
            continue
        scored.append((profile_rank(profile), public_member_card(user, profile)))
    scored.sort(key=lambda item: item[0], reverse=True)
    start = payload.page * payload.hits_per_page
    return [card for _, card in scored[start:start + payload.hits_per_page]]


def profile_rank(profile: DiscoveryProfile) -> tuple:
    from discovery import profile_completeness
    last_active = profile.last_active_at.timestamp() if profile.last_active_at else 0
    return (profile_completeness(profile), last_active)


def db_search_communities(session: Session, payload: CommunitySearchRequest, viewer: User) -> List[dict]:
    origin_city_id = payload.city_id
    if payload.near_me and not origin_city_id:
        profile = session.exec(select(DiscoveryProfile).where(DiscoveryProfile.user_id == viewer.id)).first()
        origin_city_id = profile.city_id if profile else None
    nearby = set(cities_within_radius(origin_city_id, payload.radius_km)) if payload.near_me and origin_city_id else None
    communities = session.exec(select(Community).where(Community.visibility == "public")).all()
    scored = []
    for community in communities:
        if payload.category and community.category != payload.category:
            continue
        if payload.is_online is not None and community.is_online != payload.is_online:
            continue
        if payload.values and not set(payload.values).issubset(set(community.values or [])):
            continue
        if payload.topics and not set(payload.topics).issubset(set(community.topics or [])):
            continue
        if payload.city_id and not payload.near_me and community.city_id != payload.city_id:
            continue
        if nearby is not None:
            if community.is_online or community.city_id not in nearby:
                continue
        city = get_city(community.city_id) if community.city_id else None
        if not _text_match(
            payload.query,
            community.name,
            community.description,
            community.values,
            community.topics,
            community.category,
            city["city"] if city else None,
        ):
            continue
        last_activity = community.last_activity_at.timestamp() if community.last_activity_at else 0
        scored.append(((community.member_count or 0, last_activity), public_community_card(community)))
    scored.sort(key=lambda item: item[0], reverse=True)
    start = payload.page * payload.hits_per_page
    return [card for _, card in scored[start:start + payload.hits_per_page]]


def _rehydrate_members(session: Session, viewer: User, hits: List[dict], payload: MemberSearchRequest) -> List[dict]:
    blocked = blocked_user_ids(session, viewer.id)
    viewer_age = age_years(plain_dob(viewer))
    cards = []
    for hit in hits:
        object_id = str(hit.get("objectID") or "")
        if not object_id.startswith("member_"):
            continue
        public_id = object_id[len("member_"):]
        user = session.exec(select(User).where(User.public_id == public_id)).first()
        if user is None or user.id == viewer.id or user.id in blocked:
            continue
        profile = session.exec(select(DiscoveryProfile).where(DiscoveryProfile.user_id == user.id)).first()
        if not member_is_searchable(user, profile):
            continue
        age = age_years(plain_dob(user))
        if age < payload.age_min or age > payload.age_max:
            continue
        if not (profile.preferred_age_min <= viewer_age <= profile.preferred_age_max):
            continue
        cards.append(public_member_card(user, profile))
        if len(cards) >= payload.hits_per_page:
            break
    return cards


def _rehydrate_communities(session: Session, hits: List[dict], payload: CommunitySearchRequest) -> List[dict]:
    cards = []
    for hit in hits:
        object_id = str(hit.get("objectID") or "")
        if not object_id.startswith("community_"):
            continue
        public_id = object_id[len("community_"):]
        community = session.exec(select(Community).where(Community.public_id == public_id)).first()
        if community is None or community.visibility != "public":
            continue
        cards.append(public_community_card(community))
        if len(cards) >= payload.hits_per_page:
            break
    return cards


@router.post("/discovery/search/members")
def search_members(
    payload: MemberSearchRequest,
    current_user: User = Depends(get_current_user),
    session: Session = Depends(get_session),
):
    require_adult(current_user)
    if payload.age_min > payload.age_max:
        raise HTTPException(status_code=422, detail="age_min cannot exceed age_max")
    client = get_search_client()
    source = "database"
    hits: List[dict] = []
    if client is not None:
        origin_city_id = payload.city_id
        if payload.near_me and not origin_city_id:
            profile = session.exec(select(DiscoveryProfile).where(DiscoveryProfile.user_id == current_user.id)).first()
            origin_city_id = profile.city_id if profile else None
        try:
            response = client.search_single_index(
                members_index_name(),
                _algolia_params(payload.query, _member_filters(payload, current_user), payload, origin_city_id),
            )
            hits = _rehydrate_members(session, current_user, _hits_from_response(response), payload)
            source = "algolia"
        except Exception:
            hits = db_search_members(session, current_user, payload)
            source = "database"
    else:
        hits = db_search_members(session, current_user, payload)
    if payload.verified_only:
        hits = [hit for hit in hits if hit.get("verified")]
    return {"source": source, "hits": hits, "page": payload.page}


@router.post("/discovery/search/communities")
def search_communities(
    payload: CommunitySearchRequest,
    current_user: User = Depends(get_current_user),
    session: Session = Depends(get_session),
):
    require_adult(current_user)
    client = get_search_client()
    source = "database"
    hits: List[dict] = []
    if client is not None:
        origin_city_id = payload.city_id
        if payload.near_me and not origin_city_id:
            profile = session.exec(select(DiscoveryProfile).where(DiscoveryProfile.user_id == current_user.id)).first()
            origin_city_id = profile.city_id if profile else None
        try:
            response = client.search_single_index(
                communities_index_name(),
                _algolia_params(payload.query, _community_filters(payload), payload, origin_city_id),
            )
            hits = _rehydrate_communities(session, _hits_from_response(response), payload)
            source = "algolia"
        except Exception:
            hits = db_search_communities(session, payload, current_user)
            source = "database"
    else:
        hits = db_search_communities(session, payload, current_user)
    return {"source": source, "hits": hits, "page": payload.page}
