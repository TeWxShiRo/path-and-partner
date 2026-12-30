"""Load sample adults, communities, posts, a match, and a chat for local demo use."""

import secrets
import sys
from datetime import date
from typing import Optional
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sqlmodel import Session, SQLModel, select

from path_partner import ChatMessage, RelationshipCheckIn, User, engine, get_password_hash, new_public_id
from discovery import Community, CommunityMembership, DiscoveryProfile
from social import CommunityPost, Like, Match

MEMBERS = [
    ("alex@example.com", "Alex Rivera", date(1994, 3, 12), "Alex", "Trail runs and long conversations.", ["honesty", "growth"], ["hiking", "cooking"], "long_term", "ann_arbor_mi"),
    ("blair@example.com", "Blair Chen", date(1992, 8, 2), "Blair", "Community gardens and jazz nights.", ["family", "curiosity"], ["gardening", "jazz"], "dating", "ann_arbor_mi"),
    ("casey@example.com", "Casey Okonkwo", date(1990, 11, 21), "Casey", "Board games, baking, and slow Sundays.", ["kindness", "growth"], ["baking", "games"], "friendship", "detroit_mi"),
    ("devon@example.com", "Devon Patel", date(1988, 1, 9), "Devon", "Cycling the river path after work.", ["honesty", "adventure"], ["cycling", "hiking"], "long_term", "chicago_il"),
    ("eden@example.com", "Eden Walsh", date(1993, 5, 18), "Eden", "Choir practice, soup nights, and handwritten notes.", ["faith", "kindness"], ["singing", "cooking"], "long_term", "ann_arbor_mi"),
    ("farah@example.com", "Farah Haddad", date(1991, 9, 4), "Farah", "Museum afternoons and neighborhood walks.", ["curiosity", "growth"], ["art", "walking"], "dating", "detroit_mi"),
    ("gio@example.com", "Gio Alvarez", date(1989, 12, 1), "Gio", "Pickup soccer and Sunday breakfast.", ["family", "honesty"], ["soccer", "cooking"], "friendship", "chicago_il"),
]


def upsert_user(session: Session, email: str, full_name: str, dob: date, admin: bool = False) -> User:
    from path_partner import find_user_by_email
    user = find_user_by_email(session, email)
    if user is None:
        user = User(
            email=email,
            hashed_password=get_password_hash(secrets.token_urlsafe(24)),
            full_name=full_name,
            date_of_birth=dob,
            public_id=new_public_id(),
            is_admin=admin,
        )
        session.add(user)
        session.commit()
        session.refresh(user)
    return user


def upsert_profile(session: Session, user: User, display_name, bio, values, interests, intent, city_id) -> None:
    profile = session.exec(select(DiscoveryProfile).where(DiscoveryProfile.user_id == user.id)).first()
    data = dict(
        display_name=display_name,
        bio=bio,
        values=values,
        interests=interests,
        relationship_intent=intent,
        city_id=city_id,
        location_opt_in=True,
        discovery_opt_in=True,
        visibility="discoverable",
        preferred_age_min=21,
        preferred_age_max=45,
        moderation_status="approved",
    )
    if profile is None:
        session.add(DiscoveryProfile(user_id=user.id, **data))
    else:
        for key, value in data.items():
            setattr(profile, key, value)
        session.add(profile)
    session.commit()


def ensure_community(session: Session, name: str, description: str, owner: User, members: list[User], city_id: str, topics: list[str]) -> Community:
    community = session.exec(select(Community).where(Community.name == name)).first()
    if community is None:
        community = Community(
            public_id=new_public_id(),
            name=name,
            description=description,
            values=["growth", "community"],
            topics=topics,
            category="community",
            city_id=city_id,
            owner_id=owner.id,
            member_count=1,
        )
        session.add(community)
        session.commit()
        session.refresh(community)
        session.add(CommunityMembership(user_id=owner.id, community_id=community.id, role="owner"))
        session.commit()
    for member in members:
        existing = session.exec(
            select(CommunityMembership).where(
                CommunityMembership.user_id == member.id,
                CommunityMembership.community_id == community.id,
            )
        ).first()
        if existing is None:
            session.add(CommunityMembership(user_id=member.id, community_id=community.id, role="member"))
            community.member_count = (community.member_count or 1) + 1
            session.add(community)
            session.commit()
    return community


def ensure_post(session: Session, community: Community, author: User, title: str, body: str) -> None:
    existing = session.exec(
        select(CommunityPost).where(CommunityPost.community_id == community.id, CommunityPost.title == title)
    ).first()
    if existing is None:
        session.add(CommunityPost(
            public_id=new_public_id(),
            community_id=community.id,
            author_id=author.id,
            title=title,
            body=body,
        ))
        session.commit()


def main() -> None:
    from path_partner import ensure_schema
    ensure_schema()
    with Session(engine) as session:
        users = {}
        for email, full_name, dob, display, bio, values, interests, intent, city in MEMBERS:
            user = upsert_user(session, email, full_name, dob, admin=False)
            upsert_profile(session, user, display, bio, values, interests, intent, city)
            users[email] = user

        hikers = ensure_community(
            session,
            "Ann Arbor Mindful Hikers",
            "Weekend walks and easy conversation.",
            users["alex@example.com"],
            [users["blair@example.com"], users["eden@example.com"]],
            "ann_arbor_mi",
            ["hiking"],
        )
        table = ensure_community(
            session,
            "Sunday Table",
            "Shared meals for people who like to cook and listen.",
            users["eden@example.com"],
            [users["alex@example.com"], users["casey@example.com"]],
            "ann_arbor_mi",
            ["cooking"],
        )
        ensure_post(session, hikers, users["alex@example.com"], "Saturday river loop", "Meet at 9am for a beginner-friendly walk.")
        ensure_post(session, hikers, users["blair@example.com"], "After-walk tea", "If the weather holds, we can sit by the garden beds.")
        ensure_post(session, table, users["eden@example.com"], "Soup swap", "Bring a pot and a story. Extra bowls welcome.")

        alex = users["alex@example.com"]
        blair = users["blair@example.com"]
        if session.exec(select(Like).where(Like.sender_id == alex.id, Like.receiver_id == blair.id)).first() is None:
            session.add(Like(sender_id=alex.id, receiver_id=blair.id))
            session.add(Like(sender_id=blair.id, receiver_id=alex.id))
            low, high = (alex.id, blair.id) if alex.id < blair.id else (blair.id, alex.id)
            session.add(Match(user_low_id=low, user_high_id=high))
            session.commit()
        if session.exec(select(ChatMessage).where(ChatMessage.content == "Want to join Saturday's river loop?")).first() is None:
            session.add(ChatMessage(sender_id=alex.id, recipient_id=blair.id, content="Want to join Saturday's river loop?"))
            session.add(ChatMessage(sender_id=blair.id, recipient_id=alex.id, content="Yes. I'll bring tea for after."))
            session.commit()
        if session.exec(select(RelationshipCheckIn).where(RelationshipCheckIn.content == "Grateful for a slow morning and an honest talk.")).first() is None:
            session.add(RelationshipCheckIn(user_id=alex.id, content="Grateful for a slow morning and an honest talk.", type="gratitude"))
            session.commit()

        clean_leftover_test_content(session)

    print("Seeded sample members, communities, a match, and a chat.")


SEED_POST_TITLES = {"Saturday river loop", "After-walk tea", "Soup swap"}
SEED_MESSAGES = {"Want to join Saturday's river loop?", "Yes. I'll bring tea for after."}
SEED_CHECKINS = {"Grateful for a slow morning and an honest talk."}


LEFTOVER_MARKERS = ("QA ", "Reverify", "Re-verify", "Verify msg", "Fresh check-in", "Hub check", "SW test", "Check-in d-", "Check-in m-", "QA check-in")


def _is_leftover(text: Optional[str]) -> bool:
    value = text or ""
    return any(marker in value for marker in LEFTOVER_MARKERS)


def clean_leftover_test_content(session: Session) -> None:
    """Remove leftover test posts, messages, and check-ins without touching member content."""
    for post in session.exec(select(CommunityPost)).all():
        if post.title not in SEED_POST_TITLES and (_is_leftover(post.title) or _is_leftover(post.body)):
            session.delete(post)
    for message in session.exec(select(ChatMessage)).all():
        if message.content not in SEED_MESSAGES and _is_leftover(message.content):
            session.delete(message)
    for checkin in session.exec(select(RelationshipCheckIn)).all():
        if checkin.content not in SEED_CHECKINS and _is_leftover(checkin.content):
            session.delete(checkin)
    session.commit()


if __name__ == "__main__":
    main()
