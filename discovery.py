"""Opt-in discovery profiles, communities, visibility, and blocking."""

from datetime import date, datetime
from typing import List, Optional, Set

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field as PydanticField, field_validator
from sqlalchemy import Column, JSON, UniqueConstraint
from sqlmodel import Field, Session, SQLModel, select

from cities import CITIES, city_public, get_city
from path_partner import User, age_years, get_current_user, get_session, utcnow

ALLOWED_INTENTS = {"long_term", "dating", "friendship", "community"}
ALLOWED_VISIBILITY = {"discoverable", "hidden"}
MIN_ADULT_AGE = 18

router = APIRouter(tags=["discovery"])


class DiscoveryProfile(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    user_id: int = Field(foreign_key="user.id", unique=True, index=True)
    display_name: str
    bio: Optional[str] = None
    values: List[str] = Field(default_factory=list, sa_column=Column(JSON))
    interests: List[str] = Field(default_factory=list, sa_column=Column(JSON))
    relationship_intent: str = "community"
    city_id: Optional[str] = None
    location_opt_in: bool = False
    discovery_opt_in: bool = False
    visibility: str = "hidden"
    preferred_age_min: int = 18
    preferred_age_max: int = 99
    last_active_at: datetime = Field(default_factory=utcnow)
    updated_at: datetime = Field(default_factory=utcnow)
    photo_url: Optional[str] = None
    moderation_status: str = "approved"


class Community(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    public_id: str = Field(index=True, unique=True)
    name: str
    description: Optional[str] = None
    values: List[str] = Field(default_factory=list, sa_column=Column(JSON))
    topics: List[str] = Field(default_factory=list, sa_column=Column(JSON))
    category: Optional[str] = None
    city_id: Optional[str] = None
    is_online: bool = False
    visibility: str = "public"  # public, private
    owner_id: int = Field(foreign_key="user.id")
    member_count: int = 1
    created_at: datetime = Field(default_factory=utcnow)
    last_activity_at: datetime = Field(default_factory=utcnow)


class CommunityMembership(SQLModel, table=True):
    __table_args__ = (UniqueConstraint("user_id", "community_id"),)
    id: Optional[int] = Field(default=None, primary_key=True)
    user_id: int = Field(foreign_key="user.id", index=True)
    community_id: int = Field(foreign_key="community.id", index=True)
    role: str = "member"
    created_at: datetime = Field(default_factory=utcnow)


class Block(SQLModel, table=True):
    __table_args__ = (UniqueConstraint("blocker_id", "blocked_id"),)
    id: Optional[int] = Field(default=None, primary_key=True)
    blocker_id: int = Field(foreign_key="user.id", index=True)
    blocked_id: int = Field(foreign_key="user.id", index=True)
    created_at: datetime = Field(default_factory=utcnow)


class DiscoveryProfileUpsert(BaseModel):
    model_config = ConfigDict(extra="forbid")
    display_name: str
    bio: Optional[str] = None
    values: List[str] = PydanticField(default_factory=list)
    interests: List[str] = PydanticField(default_factory=list)
    relationship_intent: str = "community"
    city_id: Optional[str] = None
    location_opt_in: bool = False
    discovery_opt_in: bool = False
    visibility: str = "hidden"
    preferred_age_min: int = 18
    preferred_age_max: int = 99
    date_of_birth: Optional[date] = None

    @field_validator("relationship_intent")
    @classmethod
    def _intent(cls, value: str) -> str:
        if value not in ALLOWED_INTENTS:
            raise ValueError(f"relationship_intent must be one of {sorted(ALLOWED_INTENTS)}")
        return value

    @field_validator("visibility")
    @classmethod
    def _visibility(cls, value: str) -> str:
        if value not in ALLOWED_VISIBILITY:
            raise ValueError("visibility must be discoverable or hidden")
        return value

    @field_validator("city_id")
    @classmethod
    def _city(cls, value: Optional[str]) -> Optional[str]:
        if value is None or value == "":
            return None
        if value not in CITIES:
            raise ValueError("city_id must be chosen from the city list")
        return value

    @field_validator("preferred_age_min", "preferred_age_max")
    @classmethod
    def _ages(cls, value: int) -> int:
        if value < MIN_ADULT_AGE:
            raise ValueError("age preferences must be 18 or older")
        return value


class CommunityCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str
    description: Optional[str] = None
    values: List[str] = PydanticField(default_factory=list)
    topics: List[str] = PydanticField(default_factory=list)
    category: Optional[str] = None
    city_id: Optional[str] = None
    is_online: bool = False
    visibility: str = "public"

    @field_validator("visibility")
    @classmethod
    def _visibility(cls, value: str) -> str:
        if value not in {"public", "private"}:
            raise ValueError("visibility must be public or private")
        return value

    @field_validator("city_id")
    @classmethod
    def _city(cls, value: Optional[str]) -> Optional[str]:
        if value is None or value == "":
            return None
        if value not in CITIES:
            raise ValueError("city_id must be chosen from the city list")
        return value


class BlockCreate(BaseModel):
    user_id: Optional[int] = None
    public_id: Optional[str] = None


def blocked_user_ids(session: Session, user_id: int) -> Set[int]:
    rows = session.exec(
        select(Block).where((Block.blocker_id == user_id) | (Block.blocked_id == user_id))
    ).all()
    ids: Set[int] = set()
    for row in rows:
        ids.add(row.blocked_id if row.blocker_id == user_id else row.blocker_id)
    return ids


def require_adult(user: User) -> int:
    from path_partner import plain_dob
    dob = plain_dob(user)
    if dob is None:
        raise HTTPException(status_code=403, detail="Date of birth is required for discovery")
    age = age_years(dob)
    if age < MIN_ADULT_AGE:
        raise HTTPException(status_code=403, detail="Discovery is limited to adults 18+")
    from path_partner import settings
    if settings.DISCOVERY_REQUIRE_VERIFICATION and user.verification_status != "verified":
        raise HTTPException(status_code=403, detail="Identity verification is required for discovery")
    return age


def profile_completeness(profile: DiscoveryProfile) -> int:
    score = 0
    if profile.display_name:
        score += 20
    if profile.bio:
        score += 20
    if profile.values:
        score += 20
    if profile.interests:
        score += 20
    if profile.relationship_intent:
        score += 10
    if profile.city_id:
        score += 10
    return score


def member_is_searchable(user: User, profile: Optional[DiscoveryProfile]) -> bool:
    from path_partner import plain_dob
    if profile is None or plain_dob(user) is None:
        return False
    if not user.is_active:
        return False
    if not profile.discovery_opt_in or profile.visibility != "discoverable":
        return False
    if getattr(profile, "moderation_status", "approved") != "approved":
        return False
    from path_partner import plain_dob
    return age_years(plain_dob(user)) >= MIN_ADULT_AGE


def public_member_card(user: User, profile: DiscoveryProfile) -> dict:
    from path_partner import plain_dob
    city = city_public(profile.city_id) if profile.location_opt_in else None
    return {
        "user_id": user.id,
        "public_id": user.public_id,
        "display_name": profile.display_name,
        "photo_url": __import__("path_partner").public_photo_url(profile.photo_url or user.photo_url),
        "bio": profile.bio,
        "values": profile.values or [],
        "interests": profile.interests or [],
        "relationship_intent": profile.relationship_intent,
        "age": age_years(plain_dob(user)) if plain_dob(user) else None,
        "city": city["city"] if city else None,
        "region": city["region"] if city else None,
        "country": city["country"] if city else None,
        "verification_status": user.verification_status,
        "verified": user.verification_status == "verified",
    }


def public_community_card(community: Community) -> dict:
    city = city_public(community.city_id) if community.city_id and not community.is_online else None
    return {
        "public_id": community.public_id,
        "name": community.name,
        "description": community.description,
        "values": community.values or [],
        "topics": community.topics or [],
        "category": community.category,
        "visibility": community.visibility,
        "is_online": community.is_online,
        "member_count": community.member_count,
        "city": city["city"] if city else None,
        "region": city["region"] if city else None,
        "country": city["country"] if city else None,
    }


def _sync_member(session: Session, user: User) -> None:
    from search import enqueue_search_change, process_search_outbox
    enqueue_search_change(session, "member", user.public_id)
    session.commit()
    process_search_outbox(session)


def _sync_community(session: Session, community: Community) -> None:
    from search import enqueue_search_change, process_search_outbox
    enqueue_search_change(session, "community", community.public_id)
    session.commit()
    process_search_outbox(session)


@router.get("/discovery/cities")
def list_cities():
    return [
        {"city_id": city_id, "city": data["city"], "region": data["region"], "country": data["country"]}
        for city_id, data in CITIES.items()
    ]


@router.get("/discovery/profile")
def get_my_profile(current_user: User = Depends(get_current_user), session: Session = Depends(get_session)):
    profile = session.exec(select(DiscoveryProfile).where(DiscoveryProfile.user_id == current_user.id)).first()
    if profile is None:
        raise HTTPException(status_code=404, detail="Discovery profile not found")
    return {
        "display_name": profile.display_name,
        "bio": profile.bio,
        "values": profile.values or [],
        "interests": profile.interests or [],
        "relationship_intent": profile.relationship_intent,
        "city_id": profile.city_id,
        "location_opt_in": profile.location_opt_in,
        "discovery_opt_in": profile.discovery_opt_in,
        "visibility": profile.visibility,
        "preferred_age_min": profile.preferred_age_min,
        "preferred_age_max": profile.preferred_age_max,
        "city": city_public(profile.city_id),
        "photo_url": __import__("path_partner").public_photo_url(profile.photo_url),
        "moderation_status": profile.moderation_status,
    }


@router.put("/discovery/profile")
def upsert_profile(
    payload: DiscoveryProfileUpsert,
    current_user: User = Depends(get_current_user),
    session: Session = Depends(get_session),
):
    if payload.date_of_birth is not None:
        current_user.date_of_birth = payload.date_of_birth
        current_user.dob_secret = None
        from path_partner import protect_user_secrets
        protect_user_secrets(current_user)
        session.add(current_user)
    require_adult(current_user)
    if payload.preferred_age_min > payload.preferred_age_max:
        raise HTTPException(status_code=422, detail="preferred_age_min cannot exceed preferred_age_max")
    if payload.location_opt_in and not payload.city_id:
        raise HTTPException(status_code=422, detail="city_id is required when location_opt_in is true")
    visibility = payload.visibility
    if payload.discovery_opt_in and visibility == "hidden":
        visibility = "discoverable"
    if not payload.discovery_opt_in:
        visibility = "hidden"
    profile = session.exec(select(DiscoveryProfile).where(DiscoveryProfile.user_id == current_user.id)).first()
    data = payload.model_dump(exclude={"date_of_birth"})
    data["visibility"] = visibility
    data["values"] = [v.strip() for v in payload.values if v and v.strip()]
    data["interests"] = [v.strip() for v in payload.interests if v and v.strip()]
    data["updated_at"] = utcnow()
    data["last_active_at"] = utcnow()
    if profile is None:
        profile = DiscoveryProfile(user_id=current_user.id, **data)
    else:
        for key, value in data.items():
            setattr(profile, key, value)
    session.add(profile)
    session.commit()
    session.refresh(profile)
    from social import screen_or_flag
    screened = screen_or_flag(
        session,
        f"{profile.display_name}\n{profile.bio or ''}",
        "member",
        current_user.public_id,
    )
    if screened.get("flagged"):
        profile.moderation_status = "flagged"
        profile.visibility = "hidden"
        session.add(profile)
        session.commit()
    _sync_member(session, current_user)
    return get_my_profile(current_user, session)


@router.get("/discovery/members/{public_id}")
def get_member_profile(
    public_id: str,
    current_user: User = Depends(get_current_user),
    session: Session = Depends(get_session),
):
    require_adult(current_user)
    user = session.exec(select(User).where(User.public_id == public_id)).first()
    if user is None:
        raise HTTPException(status_code=404, detail="Profile not found")
    if user.id in blocked_user_ids(session, current_user.id) and user.id != current_user.id:
        raise HTTPException(status_code=404, detail="Profile not found")
    profile = session.exec(select(DiscoveryProfile).where(DiscoveryProfile.user_id == user.id)).first()
    if user.id != current_user.id and not member_is_searchable(user, profile):
        raise HTTPException(status_code=404, detail="Profile not found")
    if profile is None:
        raise HTTPException(status_code=404, detail="Profile not found")
    return public_member_card(user, profile)


@router.post("/discovery/blocks")
def create_block(
    payload: BlockCreate,
    current_user: User = Depends(get_current_user),
    session: Session = Depends(get_session),
):
    target = None
    if payload.user_id is not None:
        target = session.get(User, payload.user_id)
    elif payload.public_id:
        target = session.exec(select(User).where(User.public_id == payload.public_id)).first()
    if target is None:
        raise HTTPException(status_code=404, detail="User not found")
    if target.id == current_user.id:
        raise HTTPException(status_code=400, detail="Cannot block yourself")
    existing = session.exec(
        select(Block).where(Block.blocker_id == current_user.id, Block.blocked_id == target.id)
    ).first()
    if existing is None:
        session.add(Block(blocker_id=current_user.id, blocked_id=target.id))
        session.commit()
    return {"ok": True, "blocked_public_id": target.public_id}


@router.get("/discovery/blocks")
def list_blocks(current_user: User = Depends(get_current_user), session: Session = Depends(get_session)):
    rows = session.exec(select(Block).where(Block.blocker_id == current_user.id)).all()
    result = []
    for row in rows:
        user = session.get(User, row.blocked_id)
        if user:
            result.append({"public_id": user.public_id, "user_id": user.id})
    return result


@router.delete("/discovery/blocks/{public_id}")
def delete_block(
    public_id: str,
    current_user: User = Depends(get_current_user),
    session: Session = Depends(get_session),
):
    target = session.exec(select(User).where(User.public_id == public_id)).first()
    if target is None:
        raise HTTPException(status_code=404, detail="User not found")
    row = session.exec(
        select(Block).where(Block.blocker_id == current_user.id, Block.blocked_id == target.id)
    ).first()
    if row:
        session.delete(row)
        session.commit()
    return {"ok": True}


@router.post("/communities")
def create_community(
    payload: CommunityCreate,
    current_user: User = Depends(get_current_user),
    session: Session = Depends(get_session),
):
    require_adult(current_user)
    from path_partner import new_public_id
    community = Community(
        public_id=new_public_id(),
        name=payload.name.strip(),
        description=payload.description,
        values=[v.strip() for v in payload.values if v and v.strip()],
        topics=[v.strip() for v in payload.topics if v and v.strip()],
        category=payload.category,
        city_id=None if payload.is_online else payload.city_id,
        is_online=payload.is_online,
        visibility=payload.visibility,
        owner_id=current_user.id,
        member_count=1,
    )
    session.add(community)
    session.commit()
    session.refresh(community)
    session.add(CommunityMembership(user_id=current_user.id, community_id=community.id, role="owner"))
    session.commit()
    from social import screen_or_flag
    screened = screen_or_flag(
        session,
        f"{community.name}\n{community.description or ''}",
        "community",
        community.public_id,
    )
    if screened.get("flagged"):
        community.visibility = "private"
        session.add(community)
        session.commit()
    _sync_community(session, community)
    return public_community_card(community)


@router.get("/communities")
def list_communities(current_user: User = Depends(get_current_user), session: Session = Depends(get_session)):
    require_adult(current_user)
    memberships = session.exec(
        select(CommunityMembership).where(CommunityMembership.user_id == current_user.id)
    ).all()
    member_ids = {m.community_id for m in memberships}
    communities = session.exec(select(Community)).all()
    visible = [
        public_community_card(c)
        for c in communities
        if c.visibility == "public" or c.id in member_ids
    ]
    return visible


@router.get("/communities/{public_id}")
def get_community(
    public_id: str,
    current_user: User = Depends(get_current_user),
    session: Session = Depends(get_session),
):
    require_adult(current_user)
    community = session.exec(select(Community).where(Community.public_id == public_id)).first()
    if community is None:
        raise HTTPException(status_code=404, detail="Community not found")
    membership = session.exec(
        select(CommunityMembership).where(
            CommunityMembership.user_id == current_user.id,
            CommunityMembership.community_id == community.id,
        )
    ).first()
    if community.visibility != "public" and membership is None:
        raise HTTPException(status_code=404, detail="Community not found")
    return public_community_card(community)


@router.post("/communities/{public_id}/join")
def join_community(
    public_id: str,
    current_user: User = Depends(get_current_user),
    session: Session = Depends(get_session),
):
    require_adult(current_user)
    community = session.exec(select(Community).where(Community.public_id == public_id)).first()
    if community is None:
        raise HTTPException(status_code=404, detail="Community not found")
    membership = session.exec(
        select(CommunityMembership).where(
            CommunityMembership.user_id == current_user.id,
            CommunityMembership.community_id == community.id,
        )
    ).first()
    if community.visibility != "public" and membership is None:
        raise HTTPException(status_code=404, detail="Community not found")
    if membership is None:
        session.add(CommunityMembership(user_id=current_user.id, community_id=community.id, role="member"))
        community.member_count = (community.member_count or 0) + 1
        community.last_activity_at = utcnow()
        session.add(community)
        session.commit()
        session.refresh(community)
        _sync_community(session, community)
    return public_community_card(community)
