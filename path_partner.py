# path_partner.py
# Path & Partner — FastAPI backend
# Couples hub plus opt-in discovery, communities, and search.
# Python 3.11+ | Run: uvicorn path_partner:app --reload

from fastapi import FastAPI, Depends, HTTPException, Request, status, WebSocket, WebSocketDisconnect, Body, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.security import OAuth2PasswordBearer, OAuth2PasswordRequestForm
from sqlmodel import SQLModel, Field, create_engine, Session, select
from pydantic import BaseModel, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict
from passlib.context import CryptContext
import jwt
from jwt import InvalidTokenError as JWTError
from typing import Optional, List, Dict
from datetime import datetime, date, timedelta, timezone
from contextlib import asynccontextmanager
import json
import os
from pathlib import Path
import secrets
import sys
import types
import uuid

# ====================== CONFIG ======================
class Settings(BaseSettings):
    PROJECT_NAME: str = "Path & Partner"
    ENVIRONMENT: str = "development"
    SECRET_KEY: Optional[str] = None
    ALGORITHM: str = "HS256"
    ACCESS_TOKEN_EXPIRE_MINUTES: int = 60 * 24 * 7
    DATABASE_URL: str = "sqlite:///./path_partner.db"
    CORS_ORIGINS: str = "http://127.0.0.1:5173,http://localhost:5173,http://127.0.0.1:8000,http://localhost:8000"
    ALGOLIA_APP_ID: Optional[str] = "II1D9M225U"
    ALGOLIA_ADMIN_API_KEY: Optional[str] = None
    ALGOLIA_SEARCH_API_KEY: Optional[str] = None
    ALGOLIA_INDEX_PREFIX: str = ""
    OPENAI_API_KEY: Optional[str] = None
    ANTHROPIC_API_KEY: Optional[str] = None
    ANTHROPIC_MODEL: str = "claude-3-5-haiku-latest"
    SENTRY_DSN: Optional[str] = None
    SENTRY_DSN_FRONTEND: Optional[str] = None
    RESEND_API_KEY: Optional[str] = None
    POSTMARK_API_KEY: Optional[str] = None
    EMAIL_FROM: Optional[str] = None
    S3_BUCKET: Optional[str] = None
    S3_ENDPOINT_URL: Optional[str] = None
    S3_ACCESS_KEY_ID: Optional[str] = None
    S3_SECRET_ACCESS_KEY: Optional[str] = None
    S3_REGION: Optional[str] = None
    S3_PUBLIC_BASE_URL: Optional[str] = None
    IMAGE_MODERATION_PROVIDER: Optional[str] = None
    IMAGE_MODERATION_API_KEY: Optional[str] = None
    IDENTITY_PROVIDER: str = "manual"
    PERSONA_API_KEY: Optional[str] = None
    PERSONA_TEMPLATE_ID: Optional[str] = None
    PERSONA_WEBHOOK_SECRET: Optional[str] = None
    PERSONA_ENVIRONMENT: str = "sandbox"
    DISCOVERY_REQUIRE_VERIFICATION: bool = False
    ADMIN_EMAIL: Optional[str] = None

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

settings = Settings()
pwd_context = CryptContext(schemes=["bcrypt"], deprecated="auto")
oauth2_scheme = OAuth2PasswordBearer(tokenUrl="auth/token", auto_error=False)

def utcnow() -> datetime:
    return datetime.now(timezone.utc)

def ensure_utc(value: Optional[datetime]) -> Optional[datetime]:
    if value is None:
        return None
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)

def is_production() -> bool:
    return settings.ENVIRONMENT.strip().lower() in {"production", "prod"}

def validate_runtime_settings(cfg: Optional[Settings] = None) -> None:
    """Fail loudly when production is missing a real JWT secret."""
    cfg = cfg or settings
    env = cfg.ENVIRONMENT.strip().lower()
    if env not in {"production", "prod"}:
        return
    secret = (cfg.SECRET_KEY or "").strip()
    if not secret:
        raise RuntimeError("SECRET_KEY must be set to a strong unique value in production.")

def new_public_id() -> str:
    return str(uuid.uuid4())

# ====================== DATABASE ======================
def normalize_database_url(url: str) -> str:
    if url.startswith("postgres://"):
        return "postgresql+psycopg://" + url[len("postgres://"):]
    if url.startswith("postgresql://"):
        return "postgresql+psycopg://" + url[len("postgresql://"):]
    return url

def writable_directory(preferred: str, fallback: str) -> Path:
    for candidate in (Path(preferred), Path(fallback)):
        try:
            candidate.mkdir(parents=True, exist_ok=True)
            probe = candidate / ".write_test"
            probe.write_text("ok")
            probe.unlink()
            return candidate
        except OSError:
            continue
    return Path(fallback)

def runtime_database_url(url: str) -> str:
    if url.startswith("sqlite") and not os.access(".", os.W_OK):
        return "sqlite:////tmp/path_partner.db"
    return url

_database_url = normalize_database_url(runtime_database_url(settings.DATABASE_URL))
def engine_options(url: str) -> dict:
    """Connection settings per database. Serverless Postgres drops idle SSL connections."""
    if url.startswith("sqlite"):
        return {"pool_pre_ping": True, "connect_args": {"check_same_thread": False}}
    options = {
        "pool_pre_ping": True,
        "pool_recycle": 280,
        "connect_args": {
            "connect_timeout": 10,
            "keepalives": 1,
            "keepalives_idle": 30,
            "keepalives_interval": 10,
            "keepalives_count": 5,
        },
    }
    if os.getenv("VERCEL") or os.getenv("AWS_LAMBDA_FUNCTION_NAME"):
        # Each serverless invocation may be frozen between requests; pooled
        # connections come back with their SSL session closed by the server.
        from sqlalchemy.pool import NullPool
        options["poolclass"] = NullPool
        options.pop("pool_recycle")
    return options

engine = create_engine(_database_url, echo=False, **engine_options(_database_url))
_schema_ready = False

def ensure_schema() -> None:
    """Create tables on demand. Hosted startups can skip lifespan, and signup must still write."""
    global _schema_ready
    if _schema_ready:
        return
    import security  # noqa: F401
    import two_factor  # noqa: F401
    SQLModel.metadata.create_all(engine)
    ensure_sqlite_columns()
    ensure_secret_columns()
    ensure_jwt_secret()
    protect_existing_users()
    from security import restore_throttle_store
    with Session(engine) as session:
        restore_throttle_store(session)
    _schema_ready = True

def get_session():
    ensure_schema()
    with Session(engine) as session:
        yield session

# ====================== MODELS ======================
# Reload and `python path_partner.py` can execute this file twice in one process
# (as __mp_main__ and path_partner). Reuse table classes so SQLModel does not
# redefine tables or duplicate indexes.
_MODEL_REGISTRY = "path_partner_model_registry"

if _MODEL_REGISTRY in sys.modules:
    _registry = sys.modules[_MODEL_REGISTRY]
    User = _registry.User
    RelationshipCheckIn = _registry.RelationshipCheckIn
    Milestone = _registry.Milestone
    SpiritualEntry = _registry.SpiritualEntry
    WalletConnection = _registry.WalletConnection
    XRSession = _registry.XRSession
    HealthLog = _registry.HealthLog
    ChatMessage = _registry.ChatMessage
    AppSecret = getattr(_registry, "AppSecret", None)
else:
    class User(SQLModel, table=True):
        id: Optional[int] = Field(default=None, primary_key=True)
        public_id: str = Field(default_factory=new_public_id, unique=True, index=True)
        email: str = Field(unique=True, index=True)
        email_lookup: Optional[str] = Field(default=None, index=True)
        hashed_password: str
        full_name: Optional[str] = None
        date_of_birth: Optional[date] = None
        dob_secret: Optional[str] = None
        is_active: bool = True
        is_admin: bool = False
        photo_url: Optional[str] = None
        verification_status: str = "unverified"
        totp_secret: Optional[str] = None
        totp_enabled: bool = False
        partner_id: Optional[int] = Field(default=None, foreign_key="user.id")
        created_at: datetime = Field(default_factory=utcnow)

    class RelationshipCheckIn(SQLModel, table=True):
        id: Optional[int] = Field(default=None, primary_key=True)
        user_id: int = Field(foreign_key="user.id")
        partner_id: Optional[int] = None
        content: str
        type: str = "checkin"  # checkin, repair, gratitude, support_request, letter, milestone_update
        is_shared: bool = False
        created_at: datetime = Field(default_factory=utcnow)

    class Milestone(SQLModel, table=True):
        id: Optional[int] = Field(default=None, primary_key=True)
        user_id: int = Field(foreign_key="user.id")
        title: str
        description: Optional[str] = None
        target_date: Optional[datetime] = None
        is_shared: bool = False
        created_at: datetime = Field(default_factory=utcnow)

    class SpiritualEntry(SQLModel, table=True):
        id: Optional[int] = Field(default=None, primary_key=True)
        user_id: int = Field(foreign_key="user.id")
        title: str
        content: str
        entry_type: str = "journal"  # journal, ifa, energy_clearing, aura, ritual, alignment
        energy_level: Optional[int] = None
        related_checkin_id: Optional[int] = None
        created_at: datetime = Field(default_factory=utcnow)

    class WalletConnection(SQLModel, table=True):
        id: Optional[int] = Field(default=None, primary_key=True)
        user_id: int = Field(foreign_key="user.id")
        address: str
        chain_id: int = 1
        label: Optional[str] = None
        is_primary: bool = False
        created_at: datetime = Field(default_factory=utcnow)

    class XRSession(SQLModel, table=True):
        id: Optional[int] = Field(default=None, primary_key=True)
        user_id: int = Field(foreign_key="user.id")
        partner_id: Optional[int] = None
        session_type: str = "vr"  # vr, ar, mr, xr
        scene_name: str  # e.g. virtual_checkin_space, energy_clearing_room, future_vision_room
        metadata_json: Optional[str] = None
        started_at: datetime = Field(default_factory=utcnow)
        ended_at: Optional[datetime] = None

    class HealthLog(SQLModel, table=True):
        id: Optional[int] = Field(default=None, primary_key=True)
        user_id: int = Field(foreign_key="user.id")
        metric_type: str  # heart_rate, sleep, steps, energy_state, wearable, etc.
        value: str
        notes: Optional[str] = None
        source: Optional[str] = "manual"  # manual, healthkit, google_health, future_sensor
        created_at: datetime = Field(default_factory=utcnow)

    class AppSecret(SQLModel, table=True):
        name: str = Field(primary_key=True)
        value: str

    class ChatMessage(SQLModel, table=True):
        id: Optional[int] = Field(default=None, primary_key=True)
        sender_id: int = Field(foreign_key="user.id")
        recipient_id: Optional[int] = Field(default=None, foreign_key="user.id", index=True)
        content: str
        message_type: str = "text"  # text, voice_note, video_link, xr_invite
        created_at: datetime = Field(default_factory=utcnow)

    _registry = types.ModuleType(_MODEL_REGISTRY)
    _registry.User = User
    _registry.RelationshipCheckIn = RelationshipCheckIn
    _registry.Milestone = Milestone
    _registry.SpiritualEntry = SpiritualEntry
    _registry.WalletConnection = WalletConnection
    _registry.XRSession = XRSession
    _registry.HealthLog = HealthLog
    _registry.ChatMessage = ChatMessage
    _registry.AppSecret = AppSecret
    sys.modules[_MODEL_REGISTRY] = _registry

# ====================== REQUEST SCHEMAS ======================
class RegisterRequest(BaseModel):
    email: str
    password: str
    full_name: Optional[str] = None
    date_of_birth: Optional[date] = None

    @field_validator("email")
    @classmethod
    def _email(cls, value: str) -> str:
        value = (value or "").strip().lower()
        if len(value) > 254 or "@" not in value:
            raise ValueError("email is invalid")
        return value

    @field_validator("password", "full_name")
    @classmethod
    def _short_text(cls, value: Optional[str]) -> Optional[str]:
        if value is not None and len(value) > 200:
            raise ValueError("value is too long")
        return value

class AccountUpdate(BaseModel):
    full_name: Optional[str] = None
    date_of_birth: Optional[date] = None

class RelationshipCheckInCreate(BaseModel):
    partner_id: Optional[int] = None
    content: str
    type: str = "checkin"
    is_shared: bool = False

class MilestoneCreate(BaseModel):
    title: str
    description: Optional[str] = None
    target_date: Optional[datetime] = None
    is_shared: bool = False

    @field_validator("target_date")
    @classmethod
    def _utc_target_date(cls, value: Optional[datetime]) -> Optional[datetime]:
        return ensure_utc(value)

class SpiritualEntryCreate(BaseModel):
    title: str
    content: str
    entry_type: str = "journal"
    energy_level: Optional[int] = None
    related_checkin_id: Optional[int] = None

class WalletConnectionCreate(BaseModel):
    address: str
    chain_id: int = 1
    label: Optional[str] = None
    is_primary: bool = False

class XRSessionCreate(BaseModel):
    partner_id: Optional[int] = None
    session_type: str = "vr"
    scene_name: str
    metadata_json: Optional[str] = None
    ended_at: Optional[datetime] = None

    @field_validator("ended_at")
    @classmethod
    def _utc_ended_at(cls, value: Optional[datetime]) -> Optional[datetime]:
        return ensure_utc(value)

class HealthLogCreate(BaseModel):
    metric_type: str
    value: str
    notes: Optional[str] = None
    source: Optional[str] = "manual"

class ChatMessageCreate(BaseModel):
    content: str
    message_type: str = "text"
    recipient_id: Optional[int] = None

    @field_validator("content")
    @classmethod
    def _content(cls, value: str) -> str:
        value = (value or "").strip()
        if not value or len(value) > 4000:
            raise ValueError("content must be between 1 and 4000 characters")
        return value

# ====================== AUTH HELPERS ======================
def verify_password(plain_password, hashed_password):
    from security import verify_password as verify_secret
    return verify_secret(plain_password, hashed_password)

def get_password_hash(password):
    from security import hash_password
    return hash_password(password)

def find_user_by_email(session: Session, email: str) -> Optional[User]:
    from security import decrypt_text, email_lookup
    lookup = email_lookup(email)
    user = session.exec(select(User).where(User.email_lookup == lookup)).first()
    if user is None:
        user = session.exec(select(User).where(User.email == email)).first()
    return user

def public_photo_url(url: Optional[str]) -> Optional[str]:
    if url and url.startswith("/uploads/"):
        return "/media/photos/" + url.rsplit("/", 1)[-1]
    return url

def plain_email(user: User) -> str:
    from security import decrypt_text
    return decrypt_text(user.email) or user.email

def plain_name(user: User) -> Optional[str]:
    from security import decrypt_text
    return decrypt_text(user.full_name) if user.full_name else user.full_name

def plain_dob(user: User):
    from security import decrypt_dob
    return decrypt_dob(getattr(user, "dob_secret", None), user.date_of_birth)

def protect_user_secrets(user: User) -> None:
    from security import email_lookup, encrypt_dob, encrypt_text
    email = plain_email(user)
    user.email_lookup = email_lookup(email)
    user.email = encrypt_text(email) or email
    if user.full_name:
        user.full_name = encrypt_text(plain_name(user))
    dob = plain_dob(user)
    if dob is not None:
        user.dob_secret = encrypt_dob(dob)
        user.date_of_birth = None

def jwt_secret() -> str:
    secret = (settings.SECRET_KEY or "").strip()
    if not secret:
        raise RuntimeError("JWT secret is not configured")
    return secret

def ensure_jwt_secret() -> None:
    secret = (settings.SECRET_KEY or os.environ.get("SECRET_KEY") or "").strip()
    if not secret:
        with Session(engine) as session:
            row = session.get(AppSecret, "jwt") if AppSecret is not None else None
            if row is None:
                row = AppSecret(name="jwt", value=secrets.token_urlsafe(48))
                session.add(row)
                session.commit()
                session.refresh(row)
            secret = row.value
    settings.SECRET_KEY = secret
    os.environ["SECRET_KEY"] = secret

def create_access_token(data: dict):
    from security import ACCESS_TOKEN_MINUTES
    to_encode = data.copy()
    expire = utcnow() + timedelta(minutes=ACCESS_TOKEN_MINUTES)
    to_encode.update({"exp": expire, "jti": secrets.token_urlsafe(16), "typ": "access"})
    return jwt.encode(to_encode, jwt_secret(), algorithm=settings.ALGORITHM)

def user_from_token(token: str, session: Session) -> Optional[User]:
    from security import access_revoked
    try:
        payload = jwt.decode(token, jwt_secret(), algorithms=[settings.ALGORITHM])
        email: str = payload.get("sub")
        if email is None or payload.get("typ") not in {None, "access"}:
            return None
        if access_revoked(session, payload.get("jti")):
            return None
    except JWTError:
        return None
    user = find_user_by_email(session, email)
    if user is None or not user.is_active:
        return None
    return user

def issue_session(session: Session, user: User) -> dict:
    from security import issue_refresh_token
    return {
        "access_token": create_access_token(data={"sub": plain_email(user)}),
        "refresh_token": issue_refresh_token(session, user.id),
        "token_type": "bearer",
        "expires_in": 15 * 60,
    }

def session_response(request: Request, payload: dict):
    from fastapi.responses import JSONResponse
    from security import ACCESS_COOKIE, CSRF_COOKIE, REFRESH_COOKIE, cookie_secure
    csrf = secrets.token_urlsafe(24)
    response = JSONResponse(payload)
    secure = cookie_secure(request)
    response.set_cookie(ACCESS_COOKIE, payload["access_token"], httponly=True, secure=secure, samesite="lax", max_age=15 * 60, path="/")
    response.set_cookie(REFRESH_COOKIE, payload["refresh_token"], httponly=True, secure=secure, samesite="lax", max_age=7 * 24 * 60 * 60, path="/")
    response.set_cookie(CSRF_COOKIE, csrf, httponly=False, secure=secure, samesite="lax", max_age=7 * 24 * 60 * 60, path="/")
    return response

async def get_current_user(request: Request, token: Optional[str] = Depends(oauth2_scheme), session: Session = Depends(get_session)):
    from security import ACCESS_COOKIE
    credentials_exception = HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Could not validate credentials",
        headers={"WWW-Authenticate": "Bearer"},
    )
    raw = token or request.cookies.get(ACCESS_COOKIE)
    user = user_from_token(raw, session) if raw else None
    if user is None:
        raise credentials_exception
    return user

def age_years(dob: date, today: Optional[date] = None) -> int:
    today = today or date.today()
    years = today.year - dob.year
    if (today.month, today.day) < (dob.month, dob.day):
        years -= 1
    return years

def ensure_secret_columns() -> None:
    """Add auth columns on existing databases. Postgres rolls back a whole transaction after one failed ALTER."""
    from sqlalchemy import inspect
    inspector = inspect(engine)
    if "user" not in inspector.get_table_names():
        return
    existing = {column["name"] for column in inspector.get_columns("user")}
    statements = {
        "email_lookup": 'ALTER TABLE "user" ADD COLUMN email_lookup VARCHAR',
        "dob_secret": 'ALTER TABLE "user" ADD COLUMN dob_secret VARCHAR',
        "totp_secret": 'ALTER TABLE "user" ADD COLUMN totp_secret VARCHAR',
        "totp_enabled": 'ALTER TABLE "user" ADD COLUMN totp_enabled BOOLEAN DEFAULT FALSE',
    }
    for name, sql in statements.items():
        if name in existing:
            continue
        with engine.begin() as conn:
            conn.exec_driver_sql(sql)

def protect_existing_users() -> None:
    with Session(engine) as session:
        users = session.exec(select(User)).all()
        for user in users:
            protect_user_secrets(user)
            session.add(user)
        session.commit()

def ensure_sqlite_columns() -> None:
    """Add new columns on existing SQLite prototype databases."""
    if not settings.DATABASE_URL.startswith("sqlite"):
        return
    statements = {
        "user": [
            ("public_id", "ALTER TABLE user ADD COLUMN public_id VARCHAR"),
            ("date_of_birth", "ALTER TABLE user ADD COLUMN date_of_birth DATE"),
            ("is_admin", "ALTER TABLE user ADD COLUMN is_admin BOOLEAN DEFAULT 0"),
            ("photo_url", "ALTER TABLE user ADD COLUMN photo_url VARCHAR"),
            ("verification_status", "ALTER TABLE user ADD COLUMN verification_status VARCHAR DEFAULT 'unverified'"),
        ],
        "chatmessage": [
            ("recipient_id", "ALTER TABLE chatmessage ADD COLUMN recipient_id INTEGER"),
        ],
    }
    with engine.begin() as conn:
        for table, cols in statements.items():
            existing = {
                row[1]
                for row in conn.exec_driver_sql(f"PRAGMA table_info({table})").fetchall()
            }
            if not existing:
                continue
            for name, sql in cols:
                if name not in existing:
                    conn.exec_driver_sql(sql)
        if "user" in {
            row[0]
            for row in conn.exec_driver_sql(
                "SELECT name FROM sqlite_master WHERE type='table'"
            ).fetchall()
        }:
            rows = conn.exec_driver_sql(
                "SELECT id FROM user WHERE public_id IS NULL OR public_id = ''"
            ).fetchall()
            for (user_id,) in rows:
                conn.exec_driver_sql(
                    "UPDATE user SET public_id = ? WHERE id = ?",
                    (new_public_id(), user_id),
                )

# ====================== APP ======================
@asynccontextmanager
async def lifespan(app: FastAPI):
    validate_runtime_settings()
    from integrations import init_sentry
    init_sentry()
    try:
        ensure_schema()
    except Exception:
        pass
    from search import configure_search_indexes, process_search_outbox
    try:
        configure_search_indexes()
        with Session(engine) as session:
            process_search_outbox(session)
        if settings.ENVIRONMENT.strip().lower() != "test":
            from sqlmodel import select
            with Session(engine) as session:
                if session.exec(select(User)).first() is None:
                    from scripts.seed import main as seed_demo
                    seed_demo()
                    protect_existing_users()
    except Exception:
        pass
    yield

app = FastAPI(
    title="Path & Partner",
    description="Couples hub plus opt-in values-based discovery, communities, and search.",
    version="0.4.0",
    lifespan=lifespan,
)

@app.middleware("http")
async def accept_api_prefix(request, call_next):
    path = request.scope.get("path", "")
    if path.startswith("/api/") and path != "/api":
        request.scope["path"] = path[4:]
    return await call_next(request)

@app.exception_handler(Exception)
async def json_error_handler(request, exc):
    from fastapi.exceptions import RequestValidationError
    from fastapi.responses import JSONResponse
    if isinstance(exc, HTTPException):
        return JSONResponse({"detail": exc.detail}, status_code=exc.status_code, headers=exc.headers)
    if isinstance(exc, RequestValidationError):
        return JSONResponse({"detail": exc.errors()}, status_code=422)
    return JSONResponse({"detail": "Something went wrong. Please try again."}, status_code=500)

_cors_origins = [origin.strip() for origin in settings.CORS_ORIGINS.split(",") if origin.strip() and origin.strip() != "*"]
if not _cors_origins:
    _cors_origins = ["http://127.0.0.1:5173", "http://localhost:5173", "http://127.0.0.1:8000", "http://localhost:8000"]
app.add_middleware(
    CORSMiddleware,
    allow_origins=_cors_origins,
    allow_credentials=True,
    allow_methods=["GET", "POST", "PUT", "DELETE", "OPTIONS"],
    allow_headers=["Authorization", "Content-Type", "X-CSRF-Token"],
)

@app.middleware("http")
async def security_middleware(request: Request, call_next):
    from fastapi.responses import JSONResponse
    from security import SECURITY_HEADERS
    length = request.headers.get("content-length")
    limit = 6_000_000 if request.url.path.endswith("/media/profile-photo") else 1_000_000
    if length and length.isdigit() and int(length) > limit:
        return JSONResponse({"detail": "Request body is too large"}, status_code=413)
    from security import ACCESS_COOKIE, CSRF_COOKIE
    csrf_exempt = request.url.path.endswith("/verification/webhook")
    if not csrf_exempt and request.method not in {"GET", "HEAD", "OPTIONS"} and request.cookies.get(ACCESS_COOKIE) and not request.headers.get("authorization"):
        sent = request.headers.get("x-csrf-token") or ""
        expected = request.cookies.get(CSRF_COOKIE) or ""
        if not sent or not secrets.compare_digest(sent, expected):
            return JSONResponse({"detail": "CSRF check failed"}, status_code=403)
    response = await call_next(request)
    for key, value in SECURITY_HEADERS.items():
        response.headers.setdefault(key, value)
    return response

# ====================== AUTH ROUTES ======================
@app.post("/auth/register")
def register(
    payload: RegisterRequest,
    request: Request,
    session: Session = Depends(get_session),
):
    from security import audit, check_auth_throttle, client_ip, password_policy_error, record_auth_attempt
    email = (payload.email or "").strip().lower()
    password = payload.password
    full_name = payload.full_name
    date_of_birth = payload.date_of_birth
    throttle_key = f"register:{client_ip(request)}"
    check_auth_throttle(session, throttle_key)
    record_auth_attempt(session, throttle_key, True)
    if not email or not password:
        raise HTTPException(status_code=422, detail="email and password are required")
    policy = password_policy_error(password)
    if policy:
        raise HTTPException(status_code=400, detail=policy)
    if date_of_birth is not None and age_years(date_of_birth) < 18:
        raise HTTPException(status_code=403, detail="You must be 18 or older to join")
    if find_user_by_email(session, email):
        raise HTTPException(status_code=400, detail="Email already registered")
    user = User(
        email=email,
        hashed_password=get_password_hash(password),
        full_name=full_name,
        date_of_birth=date_of_birth,
        public_id=new_public_id(),
        is_admin=False,
    )
    protect_user_secrets(user)
    session.add(user)
    session.commit()
    session.refresh(user)
    audit(session, "register", user.public_id)
    from integrations import send_email
    send_email(plain_email(user), "Welcome to Path & Partner", "Your account is ready. Discovery stays off until you opt in.")
    return {"id": user.id, "email": plain_email(user), "public_id": user.public_id}

DEMO_MEMBER_EMAIL = "alex@example.com"
_jwks_cache = {"issuer": "", "keys": [], "fetched_at": 0.0}

def _load_identity_keys(issuer: str) -> list:
    import time
    import httpx
    now = time.time()
    if _jwks_cache["issuer"] == issuer and _jwks_cache["keys"] and now - _jwks_cache["fetched_at"] < 300:
        return _jwks_cache["keys"]
    response = httpx.get(issuer.rstrip("/") + "/keys", timeout=10)
    response.raise_for_status()
    keys = response.json().get("keys") or []
    _jwks_cache.update({"issuer": issuer, "keys": keys, "fetched_at": now})
    return keys

def published_viewer_ok(request: Request) -> bool:
    """On the published host, demo login requires the gate's signed-in viewer."""
    app_id = os.environ.get("CURSOR_APP_ID", "").strip()
    if not app_id:
        return True
    issuer = os.environ.get("CURSOR_APP_IDENTITY_ISSUER", "").strip()
    token = request.headers.get("x-cursor-identity-v2") or request.headers.get("x-cursor-identity") or ""
    if not issuer or not token:
        return False
    try:
        header = jwt.get_unverified_header(token)
        key = next(item for item in _load_identity_keys(issuer) if item.get("kid") == header.get("kid"))
        claims = jwt.decode(token, jwt.PyJWK.from_dict(key).key, algorithms=["RS256"], audience=app_id, issuer=issuer)
    except Exception:
        return False
    return bool(claims.get("sub"))

@app.post("/auth/demo")
def demo_login(request: Request, session: Session = Depends(get_session)):
    """Sign in as the seeded sample member. Published requests must carry the gate identity."""
    if not published_viewer_ok(request):
        raise HTTPException(status_code=401, detail="Sign in to explore the demo")
    user = find_user_by_email(session, DEMO_MEMBER_EMAIL)
    if user is None:
        from scripts.seed import main as seed_demo
        seed_demo()
        user = find_user_by_email(session, DEMO_MEMBER_EMAIL)
    if user is None or not user.is_active:
        raise HTTPException(status_code=503, detail="Demo member is not available")
    protect_user_secrets(user)
    session.add(user)
    session.commit()
    from security import audit
    audit(session, "demo_login", user.public_id)
    return session_response(request, issue_session(session, user))

@app.post("/auth/token")
def login(request: Request, form_data: OAuth2PasswordRequestForm = Depends(), session: Session = Depends(get_session)):
    from security import audit, check_auth_throttle, client_ip, password_needs_rehash, record_auth_attempt
    email = (form_data.username or "").strip().lower()
    throttle_key = f"login:{email}:{client_ip(request)}"
    check_auth_throttle(session, throttle_key)
    user = find_user_by_email(session, email)
    if not user or len(form_data.password.encode("utf-8")) > 72 or not verify_password(form_data.password, user.hashed_password):
        record_auth_attempt(session, throttle_key, False)
        audit(session, "login", None, "failed")
        raise HTTPException(status_code=400, detail="Incorrect email or password")
    if not user.is_active:
        raise HTTPException(status_code=403, detail="Inactive user")
    record_auth_attempt(session, throttle_key, True)
    if password_needs_rehash(user.hashed_password):
        user.hashed_password = get_password_hash(form_data.password)
    protect_user_secrets(user)
    session.add(user)
    session.commit()
    audit(session, "login", user.public_id)
    from two_factor import DEVICE_COOKIE, device_cookie_ok, require_second_factor
    remembered = device_cookie_ok(request.cookies.get(DEVICE_COOKIE), user.id, jwt_secret())
    if require_second_factor(user) and not remembered:
        challenge = create_two_factor_challenge(user)
        if user.is_admin and not user.totp_enabled:
            return {"two_factor_setup_required": True, "challenge_token": challenge}
        return {"two_factor_required": True, "challenge_token": challenge}
    return session_response(request, issue_session(session, user))

def create_two_factor_challenge(user: User) -> str:
    expire = utcnow() + timedelta(minutes=5)
    return jwt.encode({"sub": plain_email(user), "typ": "2fa", "exp": expire}, jwt_secret(), algorithm=settings.ALGORITHM)

def user_from_challenge(token: str, session: Session) -> User:
    try:
        payload = jwt.decode(token, jwt_secret(), algorithms=[settings.ALGORITHM])
    except JWTError:
        raise HTTPException(status_code=401, detail="Two-factor challenge expired")
    if payload.get("typ") != "2fa" or not payload.get("sub"):
        raise HTTPException(status_code=401, detail="Two-factor challenge expired")
    user = find_user_by_email(session, payload["sub"])
    if user is None or not user.is_active:
        raise HTTPException(status_code=401, detail="Two-factor challenge expired")
    return user

class TwoFactorChallenge(BaseModel):
    challenge_token: Optional[str] = None
    code: Optional[str] = None
    password: Optional[str] = None
    remember_device: bool = False

def two_factor_user(payload: TwoFactorChallenge, request: Request, session: Session) -> User:
    if payload.challenge_token:
        return user_from_challenge(payload.challenge_token, session)
    from security import ACCESS_COOKIE
    raw = request.cookies.get(ACCESS_COOKIE)
    auth = request.headers.get("authorization") or ""
    if auth.lower().startswith("bearer "):
        raw = auth.split(" ", 1)[1]
    user = user_from_token(raw, session) if raw else None
    if user is None:
        raise HTTPException(status_code=401, detail="Sign in again to change two-factor authentication")
    return user

@app.post("/auth/2fa/setup")
def setup_two_factor(payload: TwoFactorChallenge, request: Request, session: Session = Depends(get_session)):
    from two_factor import new_totp_secret, provisioning_uri, qr_data_url, store_secret
    user = two_factor_user(payload, request, session)
    secret = new_totp_secret()
    user.totp_secret = store_secret(secret)
    user.totp_enabled = False
    session.add(user)
    session.commit()
    uri = provisioning_uri(plain_email(user), secret)
    return {"otpauth_url": uri, "qr_data_url": qr_data_url(uri), "secret": secret}

@app.post("/auth/2fa/confirm")
def confirm_two_factor(payload: TwoFactorChallenge, request: Request, session: Session = Depends(get_session)):
    from two_factor import read_secret, replace_recovery_codes, verify_totp
    user = two_factor_user(payload, request, session)
    secret = read_secret(user.totp_secret)
    if not verify_totp(secret or "", payload.code or ""):
        raise HTTPException(status_code=400, detail="Invalid authenticator code")
    user.totp_enabled = True
    session.add(user)
    session.commit()
    codes = replace_recovery_codes(session, user.id)
    response = {"enabled": True, "recovery_codes": codes}
    if payload.challenge_token:
        from fastapi.responses import JSONResponse
        session_payload = issue_session(session, user)
        session_payload.update(response)
        return session_response(request, session_payload)
    return response

@app.post("/auth/2fa/verify")
def verify_two_factor(payload: TwoFactorChallenge, request: Request, session: Session = Depends(get_session)):
    from security import check_auth_throttle, client_ip, record_auth_attempt
    from two_factor import DEVICE_COOKIE, DEVICE_DAYS, consume_recovery_code, device_cookie_value, read_secret, verify_totp
    if not payload.challenge_token:
        raise HTTPException(status_code=401, detail="Two-factor challenge expired")
    user = user_from_challenge(payload.challenge_token, session)
    throttle_key = f"2fa:{user.id}:{client_ip(request)}"
    check_auth_throttle(session, throttle_key)
    code = (payload.code or "").strip()
    secret = read_secret(user.totp_secret)
    ok = verify_totp(secret or "", code) or consume_recovery_code(session, user.id, code.lower())
    if not ok:
        record_auth_attempt(session, throttle_key, False)
        raise HTTPException(status_code=400, detail="Invalid authenticator code")
    record_auth_attempt(session, throttle_key, True)
    response = session_response(request, issue_session(session, user))
    if payload.remember_device:
        from security import cookie_secure
        response.set_cookie(DEVICE_COOKIE, device_cookie_value(user.id, jwt_secret()), httponly=True, secure=cookie_secure(request), samesite="lax", max_age=DEVICE_DAYS * 24 * 60 * 60, path="/")
    return response

@app.post("/auth/2fa/disable")
def disable_two_factor(payload: TwoFactorChallenge, request: Request, session: Session = Depends(get_session)):
    from two_factor import read_secret, verify_totp
    user = two_factor_user(payload, request, session)
    if user.is_admin:
        raise HTTPException(status_code=403, detail="Admin accounts must keep two-factor authentication")
    if not payload.password or not verify_password(payload.password, user.hashed_password):
        raise HTTPException(status_code=401, detail="Re-enter your password to change two-factor authentication")
    if not verify_totp(read_secret(user.totp_secret) or "", payload.code or ""):
        raise HTTPException(status_code=400, detail="Invalid authenticator code")
    user.totp_enabled = False
    user.totp_secret = None
    session.add(user)
    session.commit()
    return {"enabled": False}

@app.post("/auth/2fa/recovery")
def regenerate_recovery(payload: TwoFactorChallenge, request: Request, session: Session = Depends(get_session)):
    from two_factor import read_secret, replace_recovery_codes, verify_totp
    user = two_factor_user(payload, request, session)
    if not payload.password or not verify_password(payload.password, user.hashed_password):
        raise HTTPException(status_code=401, detail="Re-enter your password to change two-factor authentication")
    if not verify_totp(read_secret(user.totp_secret) or "", payload.code or ""):
        raise HTTPException(status_code=400, detail="Invalid authenticator code")
    return {"recovery_codes": replace_recovery_codes(session, user.id)}

@app.get("/auth/2fa/status")
def two_factor_status(request: Request, session: Session = Depends(get_session)):
    user = two_factor_user(TwoFactorChallenge(), request, session)
    return {
        "enabled": bool(user.totp_enabled),
        "required": bool(user.is_admin),
        "email_codes_enabled": False,
        "email_codes_detail": "Email codes stay off until Postmark is set up.",
    }

@app.post("/auth/2fa/email")
def email_two_factor_code():
    raise HTTPException(status_code=503, detail="Email codes stay off until Postmark is set up.")

class RefreshRequest(BaseModel):
    refresh_token: Optional[str] = None

@app.get("/auth/csrf")
def csrf_token(request: Request):
    from fastapi.responses import JSONResponse
    from security import CSRF_COOKIE, cookie_secure
    token = request.cookies.get(CSRF_COOKIE) or secrets.token_urlsafe(24)
    response = JSONResponse({"csrf_token": token})
    response.set_cookie(CSRF_COOKIE, token, httponly=False, secure=cookie_secure(request), samesite="lax", path="/")
    return response

@app.post("/auth/refresh")
def refresh_session(request: Request, payload: RefreshRequest, session: Session = Depends(get_session)):
    from security import REFRESH_COOKIE, rotate_refresh_token
    raw = payload.refresh_token or request.cookies.get(REFRESH_COOKIE)
    if not raw:
        raise HTTPException(status_code=401, detail="Refresh token is invalid")
    row = rotate_refresh_token(session, raw)
    user = session.get(User, row.user_id)
    if user is None or not user.is_active:
        raise HTTPException(status_code=401, detail="Refresh token is invalid")
    return session_response(request, issue_session(session, user))

@app.post("/auth/logout")
def logout(request: Request, payload: RefreshRequest, session: Session = Depends(get_session)):
    from fastapi.responses import JSONResponse
    from security import ACCESS_COOKIE, CSRF_COOKIE, REFRESH_COOKIE, audit, revoke_refresh_token
    raw = payload.refresh_token or request.cookies.get(REFRESH_COOKIE)
    if raw:
        revoke_refresh_token(session, raw)
    audit(session, "logout")
    response = JSONResponse({"ok": True})
    response.delete_cookie(ACCESS_COOKIE, path="/")
    response.delete_cookie(REFRESH_COOKIE, path="/")
    response.delete_cookie(CSRF_COOKIE, path="/")
    return response

@app.get("/auth/me")
def read_me(current_user: User = Depends(get_current_user)):
    return {
        "id": current_user.id,
        "public_id": current_user.public_id,
        "email": plain_email(current_user),
        "full_name": plain_name(current_user),
        "date_of_birth": plain_dob(current_user).isoformat() if plain_dob(current_user) else None,
        "is_active": current_user.is_active,
        "partner_id": current_user.partner_id,
        "is_admin": current_user.is_admin,
        "photo_url": public_photo_url(current_user.photo_url),
        "verification_status": current_user.verification_status,
    }

@app.put("/auth/me")
def update_me(
    payload: AccountUpdate,
    current_user: User = Depends(get_current_user),
    session: Session = Depends(get_session),
):
    if payload.full_name is not None:
        current_user.full_name = payload.full_name
    if payload.date_of_birth is not None:
        if age_years(payload.date_of_birth) < 18:
            raise HTTPException(status_code=403, detail="You must be 18 or older")
        current_user.date_of_birth = payload.date_of_birth
        current_user.dob_secret = None
    protect_user_secrets(current_user)
    session.add(current_user)
    session.commit()
    session.refresh(current_user)
    from search import enqueue_search_change, process_search_outbox
    enqueue_search_change(session, "member", current_user.public_id)
    session.commit()
    process_search_outbox(session)
    return read_me(current_user)

@app.post("/auth/deactivate")
def deactivate_me(current_user: User = Depends(get_current_user), session: Session = Depends(get_session)):
    current_user.is_active = False
    session.add(current_user)
    session.commit()
    from search import enqueue_search_change, process_search_outbox
    enqueue_search_change(session, "member", current_user.public_id)
    session.commit()
    process_search_outbox(session)
    return {"ok": True, "is_active": False}

# ====================== RELATIONSHIP ROUTES ======================
@app.post("/relationships/checkins")
def create_checkin(payload: RelationshipCheckInCreate, current_user: User = Depends(get_current_user), session: Session = Depends(get_session)):
    checkin = RelationshipCheckIn(**payload.model_dump(), user_id=current_user.id)
    session.add(checkin)
    session.commit()
    session.refresh(checkin)
    return checkin

@app.get("/relationships/checkins")
def list_checkins(current_user: User = Depends(get_current_user), session: Session = Depends(get_session)):
    return session.exec(select(RelationshipCheckIn).where(RelationshipCheckIn.user_id == current_user.id)).all()

@app.post("/relationships/milestones")
def create_milestone(payload: MilestoneCreate, current_user: User = Depends(get_current_user), session: Session = Depends(get_session)):
    milestone = Milestone(**payload.model_dump(), user_id=current_user.id)
    session.add(milestone)
    session.commit()
    session.refresh(milestone)
    return milestone

@app.get("/relationships/milestones")
def list_milestones(current_user: User = Depends(get_current_user), session: Session = Depends(get_session)):
    return session.exec(select(Milestone).where(Milestone.user_id == current_user.id)).all()

# ====================== SPIRITUAL ROUTES ======================
@app.post("/spiritual/entries")
def create_spiritual(payload: SpiritualEntryCreate, current_user: User = Depends(get_current_user), session: Session = Depends(get_session)):
    from security import decrypt_text, encrypt_text
    data = payload.model_dump()
    data["title"] = encrypt_text(data.get("title"))
    data["content"] = encrypt_text(data.get("content"))
    entry = SpiritualEntry(**data, user_id=current_user.id)
    session.add(entry)
    session.commit()
    session.refresh(entry)
    return {
        "id": entry.id,
        "title": decrypt_text(entry.title),
        "content": decrypt_text(entry.content),
        "entry_type": entry.entry_type,
        "created_at": entry.created_at.isoformat(),
    }

@app.get("/spiritual/entries")
def list_spiritual(current_user: User = Depends(get_current_user), session: Session = Depends(get_session)):
    from security import decrypt_text
    rows = session.exec(select(SpiritualEntry).where(SpiritualEntry.user_id == current_user.id)).all()
    return [
        {
            "id": row.id,
            "title": decrypt_text(row.title),
            "content": decrypt_text(row.content),
            "entry_type": row.entry_type,
            "created_at": row.created_at.isoformat(),
        }
        for row in rows
    ]

# ====================== CRYPTO ROUTES ======================
@app.post("/crypto/wallets")
def connect_wallet(payload: WalletConnectionCreate, current_user: User = Depends(get_current_user), session: Session = Depends(get_session)):
    wallet = WalletConnection(**payload.model_dump(), user_id=current_user.id)
    session.add(wallet)
    session.commit()
    session.refresh(wallet)
    return wallet

@app.get("/crypto/wallets")
def list_wallets(current_user: User = Depends(get_current_user), session: Session = Depends(get_session)):
    return session.exec(select(WalletConnection).where(WalletConnection.user_id == current_user.id)).all()

# ====================== XR ROUTES ======================
@app.post("/xr/sessions")
def start_xr(payload: XRSessionCreate, current_user: User = Depends(get_current_user), session: Session = Depends(get_session)):
    xr = XRSession(**payload.model_dump(), user_id=current_user.id)
    session.add(xr)
    session.commit()
    session.refresh(xr)
    return xr

@app.get("/xr/sessions")
def list_xr(current_user: User = Depends(get_current_user), session: Session = Depends(get_session)):
    return session.exec(select(XRSession).where(XRSession.user_id == current_user.id)).all()

# ====================== HEALTH ROUTES ======================
@app.post("/health/logs")
def log_health(payload: HealthLogCreate, current_user: User = Depends(get_current_user), session: Session = Depends(get_session)):
    from security import decrypt_text, encrypt_text
    data = payload.model_dump()
    data["value"] = encrypt_text(data.get("value"))
    data["notes"] = encrypt_text(data.get("notes"))
    log = HealthLog(**data, user_id=current_user.id)
    session.add(log)
    session.commit()
    session.refresh(log)
    return {"id": log.id, "metric_type": log.metric_type, "value": decrypt_text(log.value), "notes": decrypt_text(log.notes)}

@app.get("/health/logs")
def list_health(current_user: User = Depends(get_current_user), session: Session = Depends(get_session)):
    from security import decrypt_text
    rows = session.exec(select(HealthLog).where(HealthLog.user_id == current_user.id)).all()
    return [
        {"id": row.id, "metric_type": row.metric_type, "value": decrypt_text(row.value), "notes": decrypt_text(row.notes)}
        for row in rows
    ]

# ====================== CHAT (WebSocket + persistence) ======================
class ConnectionManager:
    def __init__(self):
        self.active_connections: Dict[int, List[WebSocket]] = {}

    async def connect(self, user_id: int, websocket: WebSocket):
        await websocket.accept()
        self.active_connections.setdefault(user_id, []).append(websocket)

    def disconnect(self, user_id: int, websocket: WebSocket):
        sockets = self.active_connections.get(user_id, [])
        if websocket in sockets:
            sockets.remove(websocket)
        if not sockets and user_id in self.active_connections:
            del self.active_connections[user_id]

    async def send_to_participants(self, participant_ids: List[int], message: str):
        for user_id in participant_ids:
            for connection in list(self.active_connections.get(user_id, [])):
                await connection.send_text(message)

manager = ConnectionManager()

def resolve_chat_recipient(session: Session, sender: User, recipient_id: Optional[int]) -> User:
    target_id = recipient_id if recipient_id is not None else sender.partner_id
    if target_id is None:
        raise HTTPException(status_code=422, detail="recipient_id is required")
    if target_id == sender.id:
        raise HTTPException(status_code=400, detail="Cannot message yourself")
    recipient = session.get(User, target_id)
    if recipient is None or not recipient.is_active:
        raise HTTPException(status_code=404, detail="Recipient not found")
    from discovery import blocked_user_ids
    from social import matched_user_ids
    if recipient.id in blocked_user_ids(session, sender.id):
        raise HTTPException(status_code=403, detail="Cannot message this user")
    partner_linked = sender.partner_id == recipient.id or recipient.partner_id == sender.id
    if not partner_linked and recipient.id not in matched_user_ids(session, sender.id):
        raise HTTPException(status_code=403, detail="Chat is limited to matches and linked partners")
    return recipient

@app.websocket("/ws/chat")
async def websocket_endpoint(websocket: WebSocket, token: Optional[str] = Query(default=None)):
    if not token:
        await websocket.close(code=4401)
        return
    with Session(engine) as session:
        user = user_from_token(token, session)
        if user is None:
            await websocket.close(code=4401)
            return
        user_id = user.id
    await manager.connect(user_id, websocket)
    try:
        while True:
            data = await websocket.receive_text()
            try:
                payload = json.loads(data)
            except json.JSONDecodeError:
                await websocket.send_text(json.dumps({"error": "Messages must be JSON"}))
                continue
            content = (payload.get("content") or "").strip()
            recipient_id = payload.get("recipient_id")
            message_type = payload.get("message_type") or "text"
            if not content:
                await websocket.send_text(json.dumps({"error": "content is required"}))
                continue
            with Session(engine) as session:
                sender = session.get(User, user_id)
                if sender is None or not sender.is_active:
                    await websocket.close(code=4401)
                    return
                try:
                    recipient = resolve_chat_recipient(session, sender, recipient_id)
                except HTTPException as exc:
                    await websocket.send_text(json.dumps({"error": exc.detail}))
                    continue
                from social import screen_or_flag
                screened = screen_or_flag(session, content, "message", f"{sender.public_id}:{recipient.public_id}")
                if screened.get("flagged"):
                    session.commit()
                    await websocket.send_text(json.dumps({"error": "Message held for review"}))
                    continue
                msg = ChatMessage(
                    sender_id=sender.id,
                    recipient_id=recipient.id,
                    content=content,
                    message_type=message_type,
                )
                session.add(msg)
                session.commit()
                session.refresh(msg)
                outbound = json.dumps({
                    "id": msg.id,
                    "sender_id": msg.sender_id,
                    "recipient_id": msg.recipient_id,
                    "content": msg.content,
                    "message_type": msg.message_type,
                    "created_at": msg.created_at.isoformat(),
                })
                participants = [sender.id, recipient.id]
            await manager.send_to_participants(participants, outbound)
    except WebSocketDisconnect:
        manager.disconnect(user_id, websocket)

@app.post("/chat/messages")
def save_message(payload: ChatMessageCreate, current_user: User = Depends(get_current_user), session: Session = Depends(get_session)):
    recipient = resolve_chat_recipient(session, current_user, payload.recipient_id)
    from social import screen_or_flag
    screened = screen_or_flag(session, payload.content, "message", f"{current_user.public_id}:{recipient.public_id}")
    if screened.get("flagged"):
        session.commit()
        raise HTTPException(status_code=422, detail="Message held for review")
    msg = ChatMessage(
        sender_id=current_user.id,
        recipient_id=recipient.id,
        content=payload.content,
        message_type=payload.message_type,
    )
    session.add(msg)
    session.commit()
    session.refresh(msg)
    return msg

@app.get("/chat/messages")
def list_messages(
    with_user_id: int,
    current_user: User = Depends(get_current_user),
    session: Session = Depends(get_session),
):
    resolve_chat_recipient(session, current_user, with_user_id)
    rows = session.exec(
        select(ChatMessage).where(
            (
                (ChatMessage.sender_id == current_user.id) & (ChatMessage.recipient_id == with_user_id)
            )
            | (
                (ChatMessage.sender_id == with_user_id) & (ChatMessage.recipient_id == current_user.id)
            )
        )
    ).all()
    return rows

@app.get("/chat/conversations")
def list_conversations(current_user: User = Depends(get_current_user), session: Session = Depends(get_session)):
    rows = session.exec(
        select(ChatMessage).where(
            (ChatMessage.sender_id == current_user.id) | (ChatMessage.recipient_id == current_user.id)
        )
    ).all()
    latest = {}
    for row in rows:
        other_id = row.recipient_id if row.sender_id == current_user.id else row.sender_id
        if other_id is None:
            continue
        prev = latest.get(other_id)
        if prev is None or (row.created_at and prev.created_at and row.created_at >= prev.created_at):
            latest[other_id] = row
    conversations = []
    for other_id, row in latest.items():
        other = session.get(User, other_id)
        if other is None:
            continue
        conversations.append({
            "user_id": other.id,
            "public_id": other.public_id,
            "last_message": row.content,
            "created_at": row.created_at.isoformat() if row.created_at else None,
        })
    return conversations

@app.get("/config/public")
def public_config():
    return {
        "sentry_dsn": settings.SENTRY_DSN_FRONTEND,
        "environment": settings.ENVIRONMENT,
        "integrations": {
            "algolia": bool(settings.ALGOLIA_ADMIN_API_KEY and settings.ALGOLIA_SEARCH_API_KEY),
            "openai_moderation": bool(settings.OPENAI_API_KEY),
            "anthropic": bool(settings.ANTHROPIC_API_KEY),
            "resend": bool(settings.RESEND_API_KEY),
            "sentry": bool(settings.SENTRY_DSN),
            "persona_sandbox": bool((settings.PERSONA_API_KEY or "").startswith("persona_sandbox") and settings.PERSONA_TEMPLATE_ID),
        },
    }

# ====================== ROOT ======================
@app.get("/api")
def root():
    return {
        "app": "Path & Partner",
        "description": "Relationship hub with opt-in discovery, communities, and search",
        "platforms": ["mobile", "web", "desktop-windows", "desktop-linux", "desktop-mac"],
        "docs": "/docs"
    }

from discovery import router as discovery_router  # noqa: E402
from search import router as search_router  # noqa: E402
from social import router as social_router  # noqa: E402
from recommendations import router as recommendations_router  # noqa: E402
from fastapi.staticfiles import StaticFiles
from pathlib import Path

app.include_router(discovery_router)
app.include_router(search_router)
app.include_router(social_router)
app.include_router(recommendations_router)

_uploads = writable_directory("uploads", "/tmp/path-partner-uploads")  # nosec B108

@app.get("/media/photos/{name}")
def profile_photo(name: str, current_user: User = Depends(get_current_user)):
    from fastapi.responses import FileResponse
    safe = Path(name).name
    if safe != name or ".." in name:
        raise HTTPException(status_code=404, detail="Not found")
    path = (_uploads / safe).resolve()
    if _uploads.resolve() not in path.parents or not path.is_file():
        raise HTTPException(status_code=404, detail="Not found")
    return FileResponse(path)

@app.get("/uploads/{name}")
def blocked_upload(name: str):
    raise HTTPException(status_code=404, detail="Not found")
_web_dist = Path("web/dist")

def _web_file(name: str) -> Path:
    path = (_web_dist / name).resolve()
    if _web_dist.resolve() not in path.parents and path != _web_dist.resolve():
        raise HTTPException(status_code=404, detail="Not found")
    if not path.is_file():
        raise HTTPException(status_code=404, detail="Not found")
    return path

@app.get("/")
def web_index():
    from fastapi.responses import FileResponse, HTMLResponse
    index = _web_dist / "index.html"
    if index.is_file():
        return FileResponse(index)
    return HTMLResponse("<!doctype html><title>Path & Partner</title><div id=\"root\">Path & Partner</div>")

@app.get("/assets/{asset_path:path}")
def web_asset(asset_path: str):
    from fastapi.responses import FileResponse
    return FileResponse(_web_file(f"assets/{asset_path}"))

@app.get("/manifest.webmanifest")
def web_manifest():
    from fastapi.responses import FileResponse
    return FileResponse(_web_file("manifest.webmanifest"))

@app.get("/sw.js")
def web_service_worker():
    from fastapi.responses import FileResponse
    return FileResponse(_web_file("sw.js"), media_type="application/javascript")

@app.get("/theme-init.js")
def web_theme_init():
    from fastapi.responses import FileResponse
    return FileResponse(_web_file("theme-init.js"), media_type="application/javascript")

@app.get("/favicon.ico")
@app.get("/icon-192.png")
def web_icon_192():
    from fastapi.responses import FileResponse
    return FileResponse(_web_file("icon-192.png"))

@app.get("/icon-512.png")
def web_icon_512():
    from fastapi.responses import FileResponse
    return FileResponse(_web_file("icon-512.png"))

if __name__ == "__main__":
    import uvicorn
    uvicorn.run("path_partner:app", host="0.0.0.0", port=8000, reload=True)  # nosec B104
