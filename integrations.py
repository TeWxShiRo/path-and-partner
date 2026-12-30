"""Optional third-party integrations. Every provider degrades when keys are unset."""

from __future__ import annotations

import logging
import os
import uuid
from pathlib import Path
from typing import Optional, Protocol

import httpx

from path_partner import settings

logger = logging.getLogger("path_partner")

def _upload_dir() -> Path:
    preferred = Path(os.environ.get("UPLOAD_DIR", "uploads"))
    for candidate in (preferred, Path("/tmp/path-partner-uploads")):  # nosec B108
        try:
            candidate.mkdir(parents=True, exist_ok=True)
            return candidate
        except OSError:
            continue
    return Path("/tmp")  # nosec B108

UPLOAD_DIR = _upload_dir()


def init_sentry() -> None:
    dsn = settings.SENTRY_DSN
    if not dsn:
        return
    try:
        import sentry_sdk
        from sentry_sdk.integrations.fastapi import FastApiIntegration

        sentry_sdk.init(dsn=dsn, environment=settings.ENVIRONMENT, integrations=[FastApiIntegration()])
    except Exception as exc:
        logger.warning("Sentry init skipped: %s", exc)


def send_email(to_email: str, subject: str, body: str) -> dict:
    """Send transactional email, or log it when no provider key is set."""
    if settings.RESEND_API_KEY:
        try:
            response = httpx.post(
                "https://api.resend.com/emails",
                headers={"Authorization": f"Bearer {settings.RESEND_API_KEY}"},
                json={
                    "from": settings.EMAIL_FROM or "Path & Partner <noreply@localhost>",
                    "to": [to_email],
                    "subject": subject,
                    "text": body,
                },
                timeout=10,
            )
            response.raise_for_status()
            return {"provider": "resend", "ok": True}
        except Exception as exc:
            logger.warning("Resend send failed, logging instead: %s", exc)
    if settings.POSTMARK_API_KEY:
        try:
            response = httpx.post(
                "https://api.postmarkapp.com/email",
                headers={"X-Postmark-Server-Token": settings.POSTMARK_API_KEY},
                json={
                    "From": settings.EMAIL_FROM or "noreply@localhost",
                    "To": to_email,
                    "Subject": subject,
                    "TextBody": body,
                },
                timeout=10,
            )
            response.raise_for_status()
            return {"provider": "postmark", "ok": True}
        except Exception as exc:
            logger.warning("Postmark send failed, logging instead: %s", exc)
    logger.info("EMAIL to=%s subject=%s body=%s", to_email, subject, body)
    print(f"[email] to={to_email} subject={subject}\n{body}")
    return {"provider": "console", "ok": True}


def store_image(filename: str, content: bytes, content_type: str) -> str:
    """Upload to S3/R2 when configured, otherwise write to local disk."""
    safe_name = Path(filename or "photo").name.replace("..", "")
    extension = {"image/jpeg": ".jpg", "image/png": ".png", "image/webp": ".webp"}.get(content_type, ".img")
    key = f"profiles/{uuid.uuid4().hex}{extension}"
    if ".." in key or safe_name.startswith("/"):
        raise ValueError("Invalid upload name")
    bucket = settings.S3_BUCKET
    if bucket and settings.S3_ACCESS_KEY_ID and settings.S3_SECRET_ACCESS_KEY:
        try:
            import boto3

            client = boto3.client(
                "s3",
                endpoint_url=settings.S3_ENDPOINT_URL or None,
                aws_access_key_id=settings.S3_ACCESS_KEY_ID,
                aws_secret_access_key=settings.S3_SECRET_ACCESS_KEY,
                region_name=settings.S3_REGION or "auto",
            )
            client.put_object(Bucket=bucket, Key=key, Body=content, ContentType=content_type)
            public_base = settings.S3_PUBLIC_BASE_URL
            if public_base:
                return f"{public_base.rstrip('/')}/{key}"
            return f"s3://{bucket}/{key}"
        except Exception as exc:
            logger.warning("Object storage upload failed, using local disk: %s", exc)
    upload_dir = _upload_dir()
    path = upload_dir / Path(key).name
    path.write_bytes(content)
    return f"/media/photos/{path.name}"


class ImageModerator(Protocol):
    def moderate(self, url_or_path: str) -> dict: ...


class NoOpImageModerator:
    def moderate(self, url_or_path: str) -> dict:
        return {"flagged": False, "provider": "noop", "reason": None}


def get_image_moderator() -> ImageModerator:
    # Paid image providers can be plugged in later. Without keys this is a no-op.
    if settings.IMAGE_MODERATION_API_KEY and settings.IMAGE_MODERATION_PROVIDER:
        return NoOpImageModerator()
    return NoOpImageModerator()


_text_moderator_override = None


def set_text_moderator(moderator) -> None:
    global _text_moderator_override
    _text_moderator_override = moderator


def moderate_text(text: str) -> dict:
    if _text_moderator_override is not None:
        return _text_moderator_override(text)
    if not text or not text.strip():
        return {"flagged": False, "provider": "none", "categories": []}
    if not settings.OPENAI_API_KEY:
        return {"flagged": False, "provider": "disabled", "categories": []}
    try:
        response = httpx.post(
            "https://api.openai.com/v1/moderations",
            headers={"Authorization": f"Bearer {settings.OPENAI_API_KEY}"},
            json={"model": "omni-moderation-latest", "input": text},
            timeout=15,
        )
        response.raise_for_status()
        result = (response.json().get("results") or [{}])[0]
        categories = [name for name, flagged in (result.get("categories") or {}).items() if flagged]
        return {
            "flagged": bool(result.get("flagged")),
            "provider": "openai",
            "categories": categories,
        }
    except Exception as exc:
        logger.warning("OpenAI moderation unavailable: %s", exc)
        return {"flagged": False, "provider": "error", "categories": []}


def llm_complete(system: str, user: str, fallback: str) -> str:
    if not settings.ANTHROPIC_API_KEY:
        return fallback
    try:
        response = httpx.post(
            "https://api.anthropic.com/v1/messages",
            headers={
                "x-api-key": settings.ANTHROPIC_API_KEY,
                "anthropic-version": "2023-06-01",
                "content-type": "application/json",
            },
            json={
                "model": settings.ANTHROPIC_MODEL or "claude-3-5-haiku-latest",
                "max_tokens": 300,
                "system": system,
                "messages": [{"role": "user", "content": user}],
            },
            timeout=20,
        )
        response.raise_for_status()
        blocks = response.json().get("content") or []
        text = "".join(block.get("text", "") for block in blocks if block.get("type") == "text")
        return text.strip() or fallback
    except Exception as exc:
        logger.warning("Anthropic request failed, using fallback: %s", exc)
        return fallback


class IdentityProvider(Protocol):
    name: str

    def start(self, user_public_id: str) -> dict: ...

    def status(self, user_public_id: str) -> dict: ...


class ManualIdentityProvider:
    name = "coming_soon"

    def start(self, user_public_id: str) -> dict:
        return {
            "provider": self.name,
            "status": "coming_soon",
            "detail": "ID verification is coming soon.",
        }

    def status(self, user_public_id: str) -> dict:
        return {"provider": self.name, "status": "pending"}


class PersonaSandboxProvider:
    name = "persona"

    def start(self, user_public_id: str) -> dict:
        key = settings.PERSONA_API_KEY or ""
        if not key.startswith("persona_sandbox"):
            return ManualIdentityProvider().start(user_public_id)
        if (settings.PERSONA_ENVIRONMENT or "sandbox").lower() != "sandbox":
            raise RuntimeError("Only Persona sandbox mode is enabled")
        response = httpx.post(
            "https://api.withpersona.com/api/v1/inquiries",
            headers={
                "Authorization": f"Bearer {key}",
                "Persona-Version": "2023-01-05",
                "Content-Type": "application/json",
            },
            json={
                "data": {
                    "attributes": {
                        "inquiry-template-id": settings.PERSONA_TEMPLATE_ID,
                        "reference-id": user_public_id,
                    }
                }
            },
            timeout=20,
        )
        response.raise_for_status()
        body = response.json()
        inquiry_id = body["data"]["id"]
        session_token = ((body.get("meta") or {}).get("session-token")) or ((body.get("meta") or {}).get("session_token"))
        hosted = (
            "https://inquiry.withpersona.com/verify"
            f"?inquiry-id={inquiry_id}&reference-id={user_public_id}"
        )
        return {
            "provider": self.name,
            "status": "pending",
            "inquiry_id": inquiry_id,
            "session_token": session_token,
            "template_id": settings.PERSONA_TEMPLATE_ID,
            "hosted_flow_url": hosted,
            "environment": "sandbox",
            "embedded": True,
        }

    def status(self, user_public_id: str) -> dict:
        return {"provider": self.name, "status": "pending"}


def get_identity_provider() -> IdentityProvider:
    key = settings.PERSONA_API_KEY or ""
    if key.startswith("persona_sandbox") and settings.PERSONA_TEMPLATE_ID:
        return PersonaSandboxProvider()
    return ManualIdentityProvider()


def verify_persona_signature(raw_body: bytes, header: str) -> bool:
    secret = settings.PERSONA_WEBHOOK_SECRET
    if not secret or not header:
        return False
    import hashlib
    import hmac
    parts = dict(item.split("=", 1) for item in header.split(",") if "=" in item)
    timestamp = parts.get("t")
    signature = parts.get("v1")
    if not timestamp or not signature:
        return False
    expected = hmac.new(secret.encode(), f"{timestamp}.".encode() + raw_body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, signature)
