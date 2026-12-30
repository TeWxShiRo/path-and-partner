"""In-app recommendations and optional LLM copy. No Algolia Recommend required."""

from collections import Counter
from math import sqrt
from typing import List

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlmodel import Session, select

from discovery import (
    Community,
    DiscoveryProfile,
    blocked_user_ids,
    member_is_searchable,
    public_community_card,
    public_member_card,
    require_adult,
)
from integrations import llm_complete
from path_partner import User, get_current_user, get_session
from social import matched_user_ids

router = APIRouter(tags=["recommendations"])


class IcebreakerRequest(BaseModel):
    public_id: str


def _tokens(values: List[str], interests: List[str], intent: str = "") -> Counter:
    counts: Counter = Counter()
    for item in values or []:
        counts[f"v:{item.lower()}"] += 2
    for item in interests or []:
        counts[f"i:{item.lower()}"] += 1
    if intent:
        counts[f"r:{intent.lower()}"] += 1
    return counts


def _cosine(a: Counter, b: Counter) -> float:
    if not a or not b:
        return 0.0
    dot = sum(a[k] * b[k] for k in a if k in b)
    na = sqrt(sum(v * v for v in a.values()))
    nb = sqrt(sum(v * v for v in b.values()))
    if not na or not nb:
        return 0.0
    return dot / (na * nb)


@router.get("/discovery/recommendations/members")
def recommend_members(verified_only: bool = False, current_user: User = Depends(get_current_user), session: Session = Depends(get_session)):
    require_adult(current_user)
    mine = session.exec(select(DiscoveryProfile).where(DiscoveryProfile.user_id == current_user.id)).first()
    if mine is None:
        return []
    blocked = blocked_user_ids(session, current_user.id)
    matched = matched_user_ids(session, current_user.id)
    mine_vec = _tokens(mine.values, mine.interests, mine.relationship_intent)
    scored = []
    for profile in session.exec(select(DiscoveryProfile)).all():
        user = session.get(User, profile.user_id)
        if user is None or user.id == current_user.id or user.id in blocked or user.id in matched:
            continue
        if not member_is_searchable(user, profile):
            continue
        if verified_only and user.verification_status != "verified":
            continue
        score = _cosine(mine_vec, _tokens(profile.values, profile.interests, profile.relationship_intent))
        if mine.city_id and profile.city_id == mine.city_id:
            score += 0.05
        card = public_member_card(user, profile)
        card["user_id"] = user.id
        card["score"] = round(score, 3)
        scored.append((score, card))
    scored.sort(key=lambda item: item[0], reverse=True)
    return [card for _, card in scored[:20]]


@router.get("/discovery/recommendations/communities")
def recommend_communities(current_user: User = Depends(get_current_user), session: Session = Depends(get_session)):
    require_adult(current_user)
    mine = session.exec(select(DiscoveryProfile).where(DiscoveryProfile.user_id == current_user.id)).first()
    mine_vec = _tokens(mine.values if mine else [], mine.interests if mine else [])
    scored = []
    for community in session.exec(select(Community).where(Community.visibility == "public")).all():
        score = _cosine(mine_vec, _tokens(community.values, community.topics, community.category or ""))
        card = public_community_card(community)
        card["score"] = round(score, 3)
        scored.append((score, card))
    scored.sort(key=lambda item: item[0], reverse=True)
    return [card for _, card in scored[:20]]


@router.post("/ai/icebreaker")
def icebreaker(
    payload: IcebreakerRequest,
    current_user: User = Depends(get_current_user),
    session: Session = Depends(get_session),
):
    require_adult(current_user)
    from security import check_auth_throttle, record_auth_attempt
    throttle_key = f"ai:{current_user.public_id}"
    check_auth_throttle(session, throttle_key)
    record_auth_attempt(session, throttle_key, True)
    target = session.exec(select(User).where(User.public_id == payload.public_id)).first()
    if target is None or target.id in blocked_user_ids(session, current_user.id):
        raise HTTPException(status_code=404, detail="Profile not found")
    mine = session.exec(select(DiscoveryProfile).where(DiscoveryProfile.user_id == current_user.id)).first()
    theirs = session.exec(select(DiscoveryProfile).where(DiscoveryProfile.user_id == target.id)).first()
    if mine is None or theirs is None or not member_is_searchable(target, theirs):
        raise HTTPException(status_code=404, detail="Profile not found")
    shared_values = sorted(set(mine.values or []) & set(theirs.values or []))
    shared_interests = sorted(set(mine.interests or []) & set(theirs.interests or []))
    fallback = (
        f"Ask {theirs.display_name} about "
        + (", ".join(shared_interests[:2]) if shared_interests else "what a good week looks like")
        + "."
    )
    # Only public discovery fields go to the LLM.
    prompt = (
        f"Viewer values: {', '.join(mine.values or [])}. Interests: {', '.join(mine.interests or [])}. "
        f"Other person display name: {theirs.display_name}. Bio: {theirs.bio or ''}. "
        f"Values: {', '.join(theirs.values or [])}. Interests: {', '.join(theirs.interests or [])}. "
        f"Shared values: {', '.join(shared_values)}. Shared interests: {', '.join(shared_interests)}. "
        "Write one short, warm icebreaker question. No pickup lines."
    )
    text = llm_complete(
        "You write brief, respectful conversation starters for a values-based dating app.",
        prompt,
        fallback,
    )
    return {"icebreaker": text, "source": "anthropic" if text != fallback else "fallback"}


@router.get("/ai/checkin-prompt")
def checkin_prompt(current_user: User = Depends(get_current_user)):
    fallback = "What is one small way your partner helped you feel supported this week?"
    text = llm_complete(
        "You write gentle relationship check-in prompts for an existing couple.",
        "Write one short check-in prompt. Do not ask for health details or private journal content.",
        fallback,
    )
    return {"prompt": text, "source": "anthropic" if text != fallback else "fallback"}
