"""Load sample adults, communities, posts, and a match for local demo use."""

import sys
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


from sqlmodel import Session, SQLModel, select

from path_partner import User, engine, get_password_hash, new_public_id
from discovery import Community, CommunityMembership, DiscoveryProfile
from social import CommunityPost, Like, Match

PASSWORD = "password123"

MEMBERS = [
    ("alex@example.com", "Alex Rivera", date(1994, 3, 12), "Alex", "Trail runs and long conversations.", ["honesty", "growth"], ["hiking", "cooking"], "long_term", "ann_arbor_mi"),
    ("blair@example.com", "Blair Chen", date(1992, 8, 2), "Blair", "Community gardens and jazz nights.", ["family", "curiosity"], ["gardening", "jazz"], "dating", "ann_arbor_mi"),
    ("casey@example.com", "Casey Okonkwo", date(1990, 11, 21), "Casey", "Board games, baking, and slow Sundays.", ["kindness", "growth"], ["baking", "games"], "friendship", "detroit_mi"),
    ("devon@example.com", "Devon Patel", date(1988, 1, 9), "Devon", "Cycling the river path after work.", ["honesty", "adventure"], ["cycling", "hiking"], "long_term", "chicago_il"),
    ("admin@example.com", "Admin", date(1985, 6, 1), "Admin", "Care for the community.", ["care", "honesty"], ["moderation"], "community", "ann_arbor_mi"),
]


def upsert_user(session: Session, email: str, full_name: str, dob: date, admin: bool = False) -> User:
    user = session.exec(select(User).where(User.email == email)).first()
    if user is None:
        user = User(
            email=email,
            hashed_password=get_password_hash(PASSWORD),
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


def main() -> None:
    SQLModel.metadata.create_all(engine)
    with Session(engine) as session:
        users = {}
        for email, full_name, dob, display, bio, values, interests, intent, city in MEMBERS:
            user = upsert_user(session, email, full_name, dob, admin=email.startswith("admin@"))
            upsert_profile(session, user, display, bio, values, interests, intent, city)
            if email.startswith("admin@"):
                profile = session.exec(select(DiscoveryProfile).where(DiscoveryProfile.user_id == user.id)).first()
                profile.discovery_opt_in = False
                profile.visibility = "hidden"
                session.add(profile)
                session.commit()
            users[email] = user

        community = session.exec(select(Community).where(Community.name == "Ann Arbor Mindful Hikers")).first()
        if community is None:
            community = Community(
                public_id=new_public_id(),
                name="Ann Arbor Mindful Hikers",
                description="Weekend walks and easy conversation.",
                values=["growth", "community"],
                topics=["hiking"],
                category="outdoors",
                city_id="ann_arbor_mi",
                owner_id=users["alex@example.com"].id,
                member_count=2,
            )
            session.add(community)
            session.commit()
            session.refresh(community)
            session.add(CommunityMembership(user_id=users["alex@example.com"].id, community_id=community.id, role="owner"))
            session.add(CommunityMembership(user_id=users["blair@example.com"].id, community_id=community.id, role="member"))
            session.add(CommunityPost(
                public_id=new_public_id(),
                community_id=community.id,
                author_id=users["alex@example.com"].id,
                title="Saturday river loop",
                body="Meet at 9am for a beginner-friendly walk.",
            ))
            session.commit()

        alex = users["alex@example.com"]
        blair = users["blair@example.com"]
        if session.exec(select(Like).where(Like.sender_id == alex.id, Like.receiver_id == blair.id)).first() is None:
            session.add(Like(sender_id=alex.id, receiver_id=blair.id))
            session.add(Like(sender_id=blair.id, receiver_id=alex.id))
            low, high = (alex.id, blair.id) if alex.id < blair.id else (blair.id, alex.id)
            session.add(Match(user_low_id=low, user_high_id=high))
            session.commit()

    print("Seeded demo users. Password for every account: password123")
    print("Try alex@example.com, blair@example.com, or admin@example.com")


if __name__ == "__main__":
    main()
