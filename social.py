"""Likes, matches, reports, community posts, admin review, and verification."""

from datetime import datetime
from typing import List, Optional

import json

from fastapi import APIRouter, Depends, File, HTTPException, Request, UploadFile
from pydantic import BaseModel, ConfigDict, Field as PydanticField
from sqlalchemy import UniqueConstraint
from sqlmodel import Field, Session, SQLModel, select

from discovery import (
    Community,
    CommunityMembership,
    DiscoveryProfile,
    blocked_user_ids,
    member_is_searchable,
    public_member_card,
    require_adult,
)
from integrations import (
    get_identity_provider,
    get_image_moderator,
    moderate_text,
    send_email,
    store_image,
)
from path_partner import User, get_current_user, get_session, new_public_id, utcnow

router = APIRouter(tags=["social"])


class Like(SQLModel, table=True):
    __table_args__ = (UniqueConstraint("sender_id", "receiver_id"),)
    id: Optional[int] = Field(default=None, primary_key=True)
    sender_id: int = Field(foreign_key="user.id", index=True)
    receiver_id: int = Field(foreign_key="user.id", index=True)
    created_at: datetime = Field(default_factory=utcnow)


class Match(SQLModel, table=True):
    __table_args__ = (UniqueConstraint("user_low_id", "user_high_id"),)
    id: Optional[int] = Field(default=None, primary_key=True)
    user_low_id: int = Field(foreign_key="user.id", index=True)
    user_high_id: int = Field(foreign_key="user.id", index=True)
    created_at: datetime = Field(default_factory=utcnow)


class Report(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    reporter_id: Optional[int] = Field(default=None, foreign_key="user.id", index=True)
    target_type: str
    target_id: str
    reason: str
    details: Optional[str] = None
    source: str = "user"  # user, moderation
    status: str = "open"  # open, reviewing, resolved, dismissed
    created_at: datetime = Field(default_factory=utcnow)
    resolved_at: Optional[datetime] = None
    resolver_id: Optional[int] = None


class PushToken(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    user_id: int = Field(foreign_key="user.id", index=True)
    token: str = Field(index=True)
    created_at: datetime = Field(default_factory=utcnow)


class PushTokenCreate(BaseModel):
    token: str


class CommunityPost(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    public_id: str = Field(unique=True, index=True)
    community_id: int = Field(foreign_key="community.id", index=True)
    author_id: int = Field(foreign_key="user.id", index=True)
    title: str
    body: str
    moderation_status: str = "approved"
    created_at: datetime = Field(default_factory=utcnow)
    deleted_at: Optional[datetime] = None


class LikeCreate(BaseModel):
    public_id: str


class ReportCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    target_type: str
    target_id: str
    reason: str
    details: Optional[str] = None
    also_block: bool = False


class ReportResolve(BaseModel):
    status: str
    hide_target: bool = False


class PostCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    title: str
    body: str
    tags: List[str] = PydanticField(default_factory=list)


def require_admin(user: User) -> None:
    if not user.is_admin:
        raise HTTPException(status_code=403, detail="Admin only")


def pair_ids(a: int, b: int) -> tuple[int, int]:
    return (a, b) if a < b else (b, a)


def enqueue_moderation_report(session: Session, target_type: str, target_id: str, reason: str) -> Report:
    report = Report(
        reporter_id=None,
        target_type=target_type,
        target_id=target_id,
        reason=reason,
        source="moderation",
        status="open",
    )
    session.add(report)
    return report


def screen_or_flag(session: Session, text: str, target_type: str, target_id: str) -> dict:
    result = moderate_text(text)
    if result.get("flagged"):
        enqueue_moderation_report(session, target_type, target_id, "Automated moderation flag")
    return result


def matched_user_ids(session: Session, user_id: int) -> set[int]:
    rows = session.exec(
        select(Match).where((Match.user_low_id == user_id) | (Match.user_high_id == user_id))
    ).all()
    ids = set()
    for row in rows:
        ids.add(row.user_high_id if row.user_low_id == user_id else row.user_low_id)
    return ids


def _user_by_public_id(session: Session, public_id: str) -> User:
    user = session.exec(select(User).where(User.public_id == public_id)).first()
    if user is None:
        raise HTTPException(status_code=404, detail="User not found")
    return user


def _visible_member(session: Session, viewer: User, public_id: str) -> tuple[User, DiscoveryProfile]:
    target = _user_by_public_id(session, public_id)
    if target.id in blocked_user_ids(session, viewer.id):
        raise HTTPException(status_code=404, detail="Profile not found")
    profile = session.exec(select(DiscoveryProfile).where(DiscoveryProfile.user_id == target.id)).first()
    if not member_is_searchable(target, profile):
        raise HTTPException(status_code=404, detail="Profile not found")
    return target, profile


@router.post("/discovery/likes")
def like_member(
    payload: LikeCreate,
    current_user: User = Depends(get_current_user),
    session: Session = Depends(get_session),
):
    require_adult(current_user)
    target, profile = _visible_member(session, current_user, payload.public_id)
    if target.id == current_user.id:
        raise HTTPException(status_code=400, detail="Cannot like yourself")
    existing = session.exec(
        select(Like).where(Like.sender_id == current_user.id, Like.receiver_id == target.id)
    ).first()
    if existing is None:
        session.add(Like(sender_id=current_user.id, receiver_id=target.id))
        session.commit()
    reciprocal = session.exec(
        select(Like).where(Like.sender_id == target.id, Like.receiver_id == current_user.id)
    ).first()
    matched = False
    if reciprocal:
        low, high = pair_ids(current_user.id, target.id)
        match = session.exec(select(Match).where(Match.user_low_id == low, Match.user_high_id == high)).first()
        if match is None:
            session.add(Match(user_low_id=low, user_high_id=high))
            session.commit()
            send_email(
                __import__("path_partner").plain_email(target),
                "You have a new match on Path & Partner",
                "Someone you liked also liked you. Open the app to start a conversation.",
            )
        matched = True
    card = public_member_card(target, profile)
    card["user_id"] = target.id
    return {"ok": True, "matched": matched, "member": card}


@router.get("/discovery/likes")
def list_likes(current_user: User = Depends(get_current_user), session: Session = Depends(get_session)):
    require_adult(current_user)
    outgoing = session.exec(select(Like).where(Like.sender_id == current_user.id)).all()
    incoming = session.exec(select(Like).where(Like.receiver_id == current_user.id)).all()
    blocked = blocked_user_ids(session, current_user.id)

    def cards(rows, attr):
        result = []
        for row in rows:
            other_id = getattr(row, attr)
            if other_id in blocked:
                continue
            user = session.get(User, other_id)
            profile = session.exec(select(DiscoveryProfile).where(DiscoveryProfile.user_id == other_id)).first()
            if user and profile:
                card = public_member_card(user, profile)
                card["user_id"] = user.id
                result.append(card)
        return result

    return {"outgoing": cards(outgoing, "receiver_id"), "incoming": cards(incoming, "sender_id")}


@router.get("/discovery/matches")
def list_matches(verified_only: bool = False, current_user: User = Depends(get_current_user), session: Session = Depends(get_session)):
    require_adult(current_user)
    blocked = blocked_user_ids(session, current_user.id)
    result = []
    for other_id in matched_user_ids(session, current_user.id):
        if other_id in blocked:
            continue
        user = session.get(User, other_id)
        profile = session.exec(select(DiscoveryProfile).where(DiscoveryProfile.user_id == other_id)).first()
        if user and user.is_active and profile:
            if verified_only and user.verification_status != "verified":
                continue
            card = public_member_card(user, profile)
            card["user_id"] = user.id
            result.append(card)
    return result


@router.post("/reports")
def create_report(
    payload: ReportCreate,
    current_user: User = Depends(get_current_user),
    session: Session = Depends(get_session),
):
    if payload.target_type not in {"member", "community", "post", "message"}:
        raise HTTPException(status_code=422, detail="Invalid target_type")
    report = Report(
        reporter_id=current_user.id,
        target_type=payload.target_type,
        target_id=payload.target_id,
        reason=payload.reason,
        details=payload.details,
        source="user",
    )
    session.add(report)
    if payload.also_block and payload.target_type == "member":
        target = session.exec(select(User).where(User.public_id == payload.target_id)).first()
        if target and target.id != current_user.id:
            from discovery import Block
            existing = session.exec(
                select(Block).where(Block.blocker_id == current_user.id, Block.blocked_id == target.id)
            ).first()
            if existing is None:
                session.add(Block(blocker_id=current_user.id, blocked_id=target.id))
    session.commit()
    session.refresh(report)
    return {"id": report.id, "status": report.status}


@router.get("/admin/reports")
def admin_reports(current_user: User = Depends(get_current_user), session: Session = Depends(get_session)):
    require_admin(current_user)
    rows = session.exec(select(Report).order_by(Report.id.desc())).all()
    return rows


@router.post("/admin/reports/{report_id}")
def resolve_report(
    report_id: int,
    payload: ReportResolve,
    current_user: User = Depends(get_current_user),
    session: Session = Depends(get_session),
):
    require_admin(current_user)
    from security import audit
    audit(session, "admin_resolve_report", current_user.public_id)
    if payload.status not in {"reviewing", "resolved", "dismissed"}:
        raise HTTPException(status_code=422, detail="Invalid status")
    report = session.get(Report, report_id)
    if report is None:
        raise HTTPException(status_code=404, detail="Report not found")
    report.status = payload.status
    report.resolver_id = current_user.id
    report.resolved_at = utcnow()
    if payload.hide_target and report.target_type == "member":
        user = session.exec(select(User).where(User.public_id == report.target_id)).first()
        if user:
            profile = session.exec(select(DiscoveryProfile).where(DiscoveryProfile.user_id == user.id)).first()
            if profile:
                profile.visibility = "hidden"
                profile.discovery_opt_in = False
                profile.moderation_status = "hidden"
                session.add(profile)
                from search import enqueue_search_change, process_search_outbox
                enqueue_search_change(session, "member", user.public_id)
                session.add(report)
                session.commit()
                session.refresh(report)
                process_search_outbox(session)
                return {
                    "id": report.id,
                    "status": report.status,
                    "target_type": report.target_type,
                    "target_id": report.target_id,
                }
    if payload.hide_target and report.target_type == "post":
        post = session.exec(select(CommunityPost).where(CommunityPost.public_id == report.target_id)).first()
        if post:
            post.moderation_status = "hidden"
            session.add(post)
    session.add(report)
    session.commit()
    session.refresh(report)
    return {
        "id": report.id,
        "status": report.status,
        "target_type": report.target_type,
        "target_id": report.target_id,
    }


def _community_for_member(session: Session, user: User, public_id: str) -> Community:
    community = session.exec(select(Community).where(Community.public_id == public_id)).first()
    if community is None:
        raise HTTPException(status_code=404, detail="Community not found")
    membership = session.exec(
        select(CommunityMembership).where(
            CommunityMembership.user_id == user.id,
            CommunityMembership.community_id == community.id,
        )
    ).first()
    if community.visibility != "public" and membership is None:
        raise HTTPException(status_code=404, detail="Community not found")
    return community


@router.post("/communities/{public_id}/posts")
def create_post(
    public_id: str,
    payload: PostCreate,
    current_user: User = Depends(get_current_user),
    session: Session = Depends(get_session),
):
    require_adult(current_user)
    community = _community_for_member(session, current_user, public_id)
    membership = session.exec(
        select(CommunityMembership).where(
            CommunityMembership.user_id == current_user.id,
            CommunityMembership.community_id == community.id,
        )
    ).first()
    if membership is None:
        raise HTTPException(status_code=403, detail="Join the community before posting")
    post = CommunityPost(
        public_id=new_public_id(),
        community_id=community.id,
        author_id=current_user.id,
        title=payload.title.strip(),
        body=payload.body.strip(),
    )
    session.add(post)
    session.commit()
    session.refresh(post)
    result = screen_or_flag(session, f"{post.title}\n{post.body}", "post", post.public_id)
    if result.get("flagged"):
        post.moderation_status = "flagged"
        session.add(post)
    community.last_activity_at = utcnow()
    session.add(community)
    session.commit()
    session.refresh(post)
    return _post_card(session, post)


@router.get("/communities/{public_id}/posts")
def list_posts(
    public_id: str,
    current_user: User = Depends(get_current_user),
    session: Session = Depends(get_session),
):
    require_adult(current_user)
    community = _community_for_member(session, current_user, public_id)
    blocked = blocked_user_ids(session, current_user.id)
    posts = session.exec(
        select(CommunityPost).where(
            CommunityPost.community_id == community.id,
            CommunityPost.deleted_at.is_(None),
        )
    ).all()
    visible = []
    for post in posts:
        if post.author_id in blocked:
            continue
        if post.moderation_status != "approved" and post.author_id != current_user.id and not current_user.is_admin:
            continue
        visible.append(_post_card(session, post))
    return visible


@router.delete("/communities/posts/{public_id}")
def delete_post(
    public_id: str,
    current_user: User = Depends(get_current_user),
    session: Session = Depends(get_session),
):
    post = session.exec(select(CommunityPost).where(CommunityPost.public_id == public_id)).first()
    if post is None:
        raise HTTPException(status_code=404, detail="Post not found")
    if post.author_id != current_user.id and not current_user.is_admin:
        raise HTTPException(status_code=403, detail="Cannot delete this post")
    post.deleted_at = utcnow()
    session.add(post)
    session.commit()
    return {"ok": True}


def _post_card(session: Session, post: CommunityPost) -> dict:
    author = session.get(User, post.author_id)
    profile = session.exec(select(DiscoveryProfile).where(DiscoveryProfile.user_id == post.author_id)).first()
    return {
        "public_id": post.public_id,
        "title": post.title,
        "body": post.body,
        "moderation_status": post.moderation_status,
        "created_at": post.created_at.isoformat(),
        "author_public_id": author.public_id if author else None,
        "author_display_name": profile.display_name if profile else "Member",
    }


@router.post("/media/profile-photo")
async def upload_profile_photo(
    file: UploadFile = File(...),
    current_user: User = Depends(get_current_user),
    session: Session = Depends(get_session),
):
    content = await file.read()
    from security import sanitize_image
    content, sniffed = sanitize_image(content)
    url = store_image("photo", content, sniffed)
    image_result = get_image_moderator().moderate(url)
    current_user.photo_url = url
    session.add(current_user)
    profile = session.exec(select(DiscoveryProfile).where(DiscoveryProfile.user_id == current_user.id)).first()
    if profile:
        profile.photo_url = url
        if image_result.get("flagged"):
            profile.moderation_status = "flagged"
            enqueue_moderation_report(session, "member", current_user.public_id, "Image moderation flag")
        session.add(profile)
    session.commit()
    return {"photo_url": url, "moderation": image_result}


@router.post("/notifications/token")
def register_push_token(
    payload: PushTokenCreate,
    current_user: User = Depends(get_current_user),
    session: Session = Depends(get_session),
):
    existing = session.exec(select(PushToken).where(PushToken.token == payload.token)).first()
    if existing is None:
        session.add(PushToken(user_id=current_user.id, token=payload.token))
        session.commit()
    return {"ok": True}


@router.get("/verification/status")
def verification_status(current_user: User = Depends(get_current_user)):
    provider = get_identity_provider()
    return {
        "status": current_user.verification_status,
        "provider": provider.name,
        "discovery_requires_verification": __import__("path_partner").settings.DISCOVERY_REQUIRE_VERIFICATION,
    }


@router.post("/verification/start")
def start_verification(current_user: User = Depends(get_current_user), session: Session = Depends(get_session)):
    provider = get_identity_provider()
    try:
        result = provider.start(current_user.public_id)
    except Exception:
        result = {
            "provider": "manual",
            "status": "pending",
            "detail": "Verification provider unavailable; manual review remains available.",
        }
    if result.get("status") == "coming_soon":
        result["status"] = current_user.verification_status or "unverified"
        result["coming_soon"] = True
        return result
    current_user.verification_status = "pending"
    session.add(current_user)
    session.commit()
    return result


@router.post("/verification/webhook")
async def verification_webhook(request: Request, session: Session = Depends(get_session)):
    from fastapi import Request
    from integrations import verify_persona_signature
    raw = await request.body()
    signature = request.headers.get("Persona-Signature", "")
    if not verify_persona_signature(raw, signature):
        raise HTTPException(status_code=401, detail="Invalid webhook signature")
    payload = json.loads(raw.decode() or "{}")
    attributes = (((payload.get("data") or {}).get("attributes") or {}))
    nested = (((attributes.get("payload") or {}).get("data") or {}).get("attributes") or {})
    status_value = (nested.get("status") or attributes.get("status") or "").lower()
    reference = (
        nested.get("reference-id")
        or nested.get("reference_id")
        or attributes.get("reference-id")
        or attributes.get("reference_id")
    )
    if not reference:
        included = payload.get("included") or []
        for item in included:
            reference = ((item.get("attributes") or {}).get("reference-id")) or reference
    user = session.exec(select(User).where(User.public_id == reference)).first() if reference else None
    if user is None:
        return {"ok": True, "matched": False}
    if status_value in {"approved", "completed", "passed"}:
        user.verification_status = "verified"
    elif status_value in {"declined", "failed", "expired"}:
        user.verification_status = "rejected"
    else:
        user.verification_status = "pending"
    session.add(user)
    session.commit()
    return {"ok": True, "status": user.verification_status}


@router.get("/admin/verifications")
def admin_verifications(current_user: User = Depends(get_current_user), session: Session = Depends(get_session)):
    require_admin(current_user)
    rows = session.exec(select(User).order_by(User.id.desc())).all()
    return [
        {
            "public_id": user.public_id,
            "verification_status": user.verification_status,
        }
        for user in rows
    ]

@router.post("/admin/verification/{public_id}")
def admin_verify(
    public_id: str,
    current_user: User = Depends(get_current_user),
    session: Session = Depends(get_session),
):
    require_admin(current_user)
    user = _user_by_public_id(session, public_id)
    user.verification_status = "verified"
    session.add(user)
    session.commit()
    return {"public_id": user.public_id, "status": user.verification_status}
