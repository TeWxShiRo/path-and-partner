"""TOTP two-factor authentication, recovery codes, and remembered devices."""

from __future__ import annotations

import hashlib
import hmac
import io
import secrets
from datetime import datetime, timedelta, timezone
from typing import Optional

import pyotp
import qrcode
from fastapi import HTTPException
from sqlmodel import Field, Session, SQLModel, select

from security import decrypt_text, encrypt_text, hash_password, verify_password

DEVICE_COOKIE = "pp_device"
DEVICE_DAYS = 30
RECOVERY_COUNT = 8


class RecoveryCode(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    user_id: int = Field(foreign_key="user.id", index=True)
    code_hash: str
    used: bool = False
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))


def new_totp_secret() -> str:
    return pyotp.random_base32()


def provisioning_uri(email: str, secret: str) -> str:
    return pyotp.TOTP(secret).provisioning_uri(name=email, issuer_name="Path and Partner")


def qr_data_url(uri: str) -> str:
    image = qrcode.make(uri)
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    import base64
    return "data:image/png;base64," + base64.b64encode(buffer.getvalue()).decode()


def verify_totp(secret: str, code: str) -> bool:
    if not secret or not code:
        return False
    return pyotp.TOTP(secret).verify(code.strip().replace(" ", ""), valid_window=1)


def store_secret(secret: str) -> str:
    return encrypt_text(secret) or secret


def read_secret(stored: Optional[str]) -> Optional[str]:
    return decrypt_text(stored) if stored else None


def hash_recovery(code: str) -> str:
    return hash_password(code)


def new_recovery_codes() -> list[str]:
    return [secrets.token_hex(4) for _ in range(RECOVERY_COUNT)]


def replace_recovery_codes(session: Session, user_id: int) -> list[str]:
    for row in session.exec(select(RecoveryCode).where(RecoveryCode.user_id == user_id)).all():
        session.delete(row)
    codes = new_recovery_codes()
    for code in codes:
        session.add(RecoveryCode(user_id=user_id, code_hash=hash_recovery(code)))
    session.commit()
    return codes


def consume_recovery_code(session: Session, user_id: int, code: str) -> bool:
    rows = session.exec(select(RecoveryCode).where(RecoveryCode.user_id == user_id, RecoveryCode.used == False)).all()  # noqa: E712
    for row in rows:
        if verify_password(code.strip().lower(), row.code_hash):
            row.used = True
            session.add(row)
            session.commit()
            return True
    return False


def device_cookie_value(user_id: int, secret: str) -> str:
    expires = int((datetime.now(timezone.utc) + timedelta(days=DEVICE_DAYS)).timestamp())
    payload = f"{user_id}.{expires}"
    signature = hmac.new(secret.encode(), payload.encode(), hashlib.sha256).hexdigest()
    return f"{payload}.{signature}"


def device_cookie_ok(value: Optional[str], user_id: int, secret: str) -> bool:
    if not value:
        return False
    parts = value.split(".")
    if len(parts) != 3:
        return False
    raw_id, raw_exp, signature = parts
    payload = f"{raw_id}.{raw_exp}"
    expected = hmac.new(secret.encode(), payload.encode(), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(signature, expected):
        return False
    try:
        return int(raw_id) == user_id and int(raw_exp) > int(datetime.now(timezone.utc).timestamp())
    except ValueError:
        return False


def require_second_factor(user) -> bool:
    return bool(user.totp_enabled or user.is_admin)
