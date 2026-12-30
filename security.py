"""Security helpers: hashing, lockout, token sessions, encryption, uploads, audit."""

from __future__ import annotations

import base64
import hashlib
import hmac
import io
import logging
import os
import secrets
from datetime import date, datetime, timedelta, timezone
from typing import Optional

from argon2 import PasswordHasher
from argon2.exceptions import VerifyMismatchError
from cryptography.fernet import Fernet, InvalidToken
from fastapi import HTTPException, Request
from passlib.context import CryptContext
from sqlmodel import Field, Session, SQLModel, select

logger = logging.getLogger("path_partner.audit")
_password_hasher = PasswordHasher()
_bcrypt = CryptContext(schemes=["bcrypt"], deprecated="auto")

MAX_FAILED_LOGINS = 5
LOCKOUT_MINUTES = 15
AUTH_WINDOW_MINUTES = 15
AUTH_WINDOW_LIMIT = 30
ACCESS_TOKEN_MINUTES = 15
REFRESH_TOKEN_DAYS = 7
ENC_PREFIX = "enc:"


class AuthThrottle(SQLModel, table=True):
    key: str = Field(primary_key=True)
    failures: int = 0
    window_count: int = 0
    window_started: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    locked_until: Optional[datetime] = None


class RefreshToken(SQLModel, table=True):
    token_hash: str = Field(primary_key=True)
    user_id: int = Field(foreign_key="user.id", index=True)
    expires_at: datetime
    revoked: bool = False
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))


class RevokedAccess(SQLModel, table=True):
    jti: str = Field(primary_key=True)
    expires_at: datetime


class AuditEvent(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    action: str = Field(index=True)
    actor_public_id: Optional[str] = None
    outcome: str = "ok"
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def audit(session: Session, action: str, actor_public_id: Optional[str] = None, outcome: str = "ok") -> None:
    session.add(AuditEvent(action=action, actor_public_id=actor_public_id, outcome=outcome))
    session.commit()
    logger.info("audit action=%s outcome=%s", action, outcome)


def password_policy_error(password: str) -> Optional[str]:
    if len(password) < 10:
        return "Password must be at least 10 characters"
    if len(password.encode("utf-8")) > 72:
        return "Password must be 72 bytes or fewer"
    if not any(ch.islower() for ch in password) or not any(ch.isupper() for ch in password) or not any(ch.isdigit() for ch in password):
        return "Password must include upper and lower case letters and a number"
    return None


def hash_password(password: str) -> str:
    return _password_hasher.hash(password)


def verify_password(password: str, hashed: str) -> bool:
    if hashed.startswith("$argon2"):
        try:
            return _password_hasher.verify(hashed, password)
        except VerifyMismatchError:
            return False
        except Exception:
            return False
    try:
        return _bcrypt.verify(password, hashed)
    except Exception:
        return False


def password_needs_rehash(hashed: str) -> bool:
    return not hashed.startswith("$argon2")


def _fernet() -> Fernet:
    raw = (os.environ.get("FIELD_ENCRYPTION_KEY") or os.environ.get("SECRET_KEY") or "path-partner-dev-field-key").encode()
    digest = hashlib.sha256(raw).digest()
    return Fernet(base64.urlsafe_b64encode(digest))


def encrypt_text(value: Optional[str]) -> Optional[str]:
    if value is None or value == "":
        return value
    if value.startswith(ENC_PREFIX):
        return value
    return ENC_PREFIX + _fernet().encrypt(value.encode()).decode()


def decrypt_text(value: Optional[str]) -> Optional[str]:
    if value is None or not str(value).startswith(ENC_PREFIX):
        return value
    try:
        return _fernet().decrypt(str(value)[len(ENC_PREFIX):].encode()).decode()
    except InvalidToken:
        return None


def email_lookup(email: str) -> str:
    key = (os.environ.get("FIELD_ENCRYPTION_KEY") or os.environ.get("SECRET_KEY") or "path-partner-dev-field-key").encode()
    return hmac.new(key, email.strip().lower().encode(), hashlib.sha256).hexdigest()


def encrypt_dob(value: Optional[date]) -> Optional[str]:
    if value is None:
        return None
    return encrypt_text(value.isoformat())


def decrypt_dob(secret: Optional[str], fallback: Optional[date] = None) -> Optional[date]:
    if secret:
        plain = decrypt_text(secret)
        if plain:
            return date.fromisoformat(plain)
    return fallback


def client_ip(request: Request) -> str:
    forwarded = request.headers.get("x-forwarded-for", "")
    if forwarded:
        return forwarded.split(",")[0].strip()[:64]
    return (request.client.host if request.client else "unknown")[:64]


def _aware(value: Optional[datetime]) -> Optional[datetime]:
    if value is None:
        return None
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value


def check_auth_throttle(session: Session, key: str) -> None:
    row = session.get(AuthThrottle, key)
    if row is None:
        return
    locked_until = _aware(row.locked_until)
    if locked_until and locked_until > utcnow():
        raise HTTPException(status_code=429, detail="Too many attempts. Try again later.")
    started = _aware(row.window_started) or utcnow()
    if utcnow() - started > timedelta(minutes=AUTH_WINDOW_MINUTES):
        return
    if row.window_count >= AUTH_WINDOW_LIMIT:
        raise HTTPException(status_code=429, detail="Too many attempts. Try again later.")


def record_auth_attempt(session: Session, key: str, success: bool) -> None:
    row = session.get(AuthThrottle, key)
    now = utcnow()
    if row is None:
        row = AuthThrottle(key=key, window_started=now)
    started = _aware(row.window_started) or now
    if now - started > timedelta(minutes=AUTH_WINDOW_MINUTES):
        row.window_count = 0
        row.window_started = now
        row.failures = 0
        row.locked_until = None
    row.window_count += 1
    if success:
        row.failures = 0
        row.locked_until = None
    else:
        row.failures += 1
        if row.failures >= MAX_FAILED_LOGINS:
            row.locked_until = now + timedelta(minutes=LOCKOUT_MINUTES)
    session.add(row)
    session.commit()


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def issue_refresh_token(session: Session, user_id: int) -> str:
    token = secrets.token_urlsafe(48)
    session.add(RefreshToken(
        token_hash=hash_token(token),
        user_id=user_id,
        expires_at=utcnow() + timedelta(days=REFRESH_TOKEN_DAYS),
    ))
    session.commit()
    return token


def rotate_refresh_token(session: Session, token: str) -> RefreshToken:
    row = session.get(RefreshToken, hash_token(token))
    if row is None or row.revoked or (_aware(row.expires_at) or utcnow()) <= utcnow():
        raise HTTPException(status_code=401, detail="Refresh token is invalid")
    row.revoked = True
    session.add(row)
    session.commit()
    return row


def revoke_refresh_token(session: Session, token: str) -> None:
    row = session.get(RefreshToken, hash_token(token))
    if row is not None:
        row.revoked = True
        session.add(row)
        session.commit()


def revoke_access_jti(session: Session, jti: str, expires_at: datetime) -> None:
    if session.get(RevokedAccess, jti) is None:
        session.add(RevokedAccess(jti=jti, expires_at=expires_at))
        session.commit()


def access_revoked(session: Session, jti: Optional[str]) -> bool:
    if not jti:
        return False
    row = session.get(RevokedAccess, jti)
    return row is not None


def sniff_image(content: bytes) -> str:
    if content.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if content.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if len(content) >= 12 and content[:4] == b"RIFF" and content[8:12] == b"WEBP":
        return "image/webp"
    raise HTTPException(status_code=422, detail="Upload must be a JPEG, PNG, or WebP image")


def sanitize_image(content: bytes) -> tuple[bytes, str]:
    if len(content) > 5_000_000:
        raise HTTPException(status_code=413, detail="Image too large")
    kind = sniff_image(content)
    from PIL import Image
    image = Image.open(io.BytesIO(content))
    image.load()
    clean = Image.new(image.mode, image.size)
    clean.putdata(list(image.getdata()))
    out = io.BytesIO()
    fmt = {"image/jpeg": "JPEG", "image/png": "PNG", "image/webp": "WEBP"}[kind]
    if fmt == "JPEG" and clean.mode not in {"RGB", "L"}:
        clean = clean.convert("RGB")
    clean.save(out, format=fmt)
    return out.getvalue(), kind


SECURITY_HEADERS = {
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "no-referrer",
    "Permissions-Policy": "camera=(), microphone=(), geolocation=()",
    "Strict-Transport-Security": "max-age=31536000; includeSubDomains",
    "Content-Security-Policy": (
        "default-src 'self'; "
        "script-src 'self' https://browser.sentry-cdn.com; "
        "style-src 'self' 'unsafe-inline'; "
        "img-src 'self' data: https:; "
        "connect-src 'self' https://browser.sentry-cdn.com; "
        "frame-ancestors 'none'; "
        "base-uri 'self'; "
        "form-action 'self'"
    ),
}
