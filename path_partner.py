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
from jose import JWTError, jwt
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
oauth2_scheme = OAuth2PasswordBearer(tokenUrl="auth/token")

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
engine = create_engine(
    _database_url,
    echo=False,
    pool_pre_ping=True,
    connect_args={"check_same_thread": False} if _database_url.startswith("sqlite") else {},
)
_schema_ready = False

def ensure_schema() -> None:
    """Create tables on demand. Hosted startups can skip lifespan, and signup must still write."""
    global _schema_ready
    if _schema_ready:
        return
    SQLModel.metadata.create_all(engine)
    ensure_sqlite_columns()
    ensure_jwt_secret()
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
        hashed_password: str
        full_name: Optional[str] = None
        date_of_birth: Optional[date] = None
        is_active: bool = True
        is_admin: bool = False
        photo_url: Optional[str] = None
        verification_status: str = "unverified"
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

# ====================== AUTH HELPERS ======================
def verify_password(plain_password, hashed_password):
    return pwd_context.verify(plain_password, hashed_password)

def get_password_hash(password):
    return pwd_context.hash(password)

def jwt_secret() -> str:
    secret = (settings.SECRET_KEY or "").strip()
    if not secret:
        raise RuntimeError("JWT secret is not configured")
    return secret

def ensure_jwt_secret() -> None:
    if (settings.SECRET_KEY or "").strip():
        return
    with Session(engine) as session:
        row = session.get(AppSecret, "jwt") if AppSecret is not None else None
        if row is None:
            row = AppSecret(name="jwt", value=secrets.token_urlsafe(48))
            session.add(row)
            session.commit()
            session.refresh(row)
        settings.SECRET_KEY = row.value

def create_access_token(data: dict):
    to_encode = data.copy()
    expire = utcnow() + timedelta(minutes=settings.ACCESS_TOKEN_EXPIRE_MINUTES)
    to_encode.update({"exp": expire})
    return jwt.encode(to_encode, jwt_secret(), algorithm=settings.ALGORITHM)

def user_from_token(token: str, session: Session) -> Optional[User]:
    try:
        payload = jwt.decode(token, jwt_secret(), algorithms=[settings.ALGORITHM])
        email: str = payload.get("sub")
        if email is None:
            return None
    except JWTError:
        return None
    user = session.exec(select(User).where(User.email == email)).first()
    if user is None or not user.is_active:
        return None
    return user

async def get_current_user(token: str = Depends(oauth2_scheme), session: Session = Depends(get_session)):
    credentials_exception = HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Could not validate credentials",
        headers={"WWW-Authenticate": "Bearer"},
    )
    user = user_from_token(token, session)
    if user is None:
        raise credentials_exception
    return user

def age_years(dob: date, today: Optional[date] = None) -> int:
    today = today or date.today()
    years = today.year - dob.year
    if (today.month, today.day) < (dob.month, dob.day):
        years -= 1
    return years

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

_cors_origins = [origin.strip() for origin in settings.CORS_ORIGINS.split(",") if origin.strip()]
app.add_middleware(
    CORSMiddleware,
    allow_origins=_cors_origins or ["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# ====================== AUTH ROUTES ======================
@app.post("/auth/register")
def register(
    payload: RegisterRequest,
    session: Session = Depends(get_session),
):
    email = payload.email
    password = payload.password
    full_name = payload.full_name
    date_of_birth = payload.date_of_birth
    if not email or not password:
        raise HTTPException(status_code=422, detail="email and password are required")
    if len(password.encode("utf-8")) > 72:
        raise HTTPException(status_code=400, detail="Password must be 72 bytes or fewer")
    if date_of_birth is not None and age_years(date_of_birth) < 18:
        raise HTTPException(status_code=403, detail="You must be 18 or older to join")
    existing = session.exec(select(User).where(User.email == email)).first()
    if existing:
        raise HTTPException(status_code=400, detail="Email already registered")
    user = User(
        email=email,
        hashed_password=get_password_hash(password),
        full_name=full_name,
        date_of_birth=date_of_birth,
        public_id=new_public_id(),
        is_admin=False,
    )
    session.add(user)
    session.commit()
    session.refresh(user)
    from integrations import send_email
    send_email(user.email, "Welcome to Path & Partner", "Your account is ready. Discovery stays off until you opt in.")
    return {"id": user.id, "email": user.email, "public_id": user.public_id}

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
        claims = jwt.decode(token, key, algorithms=["RS256"], audience=app_id, issuer=issuer)
    except Exception:
        return False
    return bool(claims.get("sub"))

@app.post("/auth/demo")
def demo_login(request: Request, session: Session = Depends(get_session)):
    """Sign in as the seeded sample member. Published requests must carry the gate identity."""
    if not published_viewer_ok(request):
        raise HTTPException(status_code=401, detail="Sign in to explore the demo")
    user = session.exec(select(User).where(User.email == DEMO_MEMBER_EMAIL)).first()
    if user is None:
        from scripts.seed import main as seed_demo
        seed_demo()
        user = session.exec(select(User).where(User.email == DEMO_MEMBER_EMAIL)).first()
    if user is None or not user.is_active:
        raise HTTPException(status_code=503, detail="Demo member is not available")
    access_token = create_access_token(data={"sub": user.email})
    return {"access_token": access_token, "token_type": "bearer"}

@app.post("/auth/token")
def login(form_data: OAuth2PasswordRequestForm = Depends(), session: Session = Depends(get_session)):
    user = session.exec(select(User).where(User.email == form_data.username)).first()
    if not user or len(form_data.password.encode("utf-8")) > 72 or not verify_password(form_data.password, user.hashed_password):
        raise HTTPException(status_code=400, detail="Incorrect email or password")
    if not user.is_active:
        raise HTTPException(status_code=403, detail="Inactive user")
    access_token = create_access_token(data={"sub": user.email})
    return {"access_token": access_token, "token_type": "bearer"}

@app.get("/auth/me")
def read_me(current_user: User = Depends(get_current_user)):
    return {
        "id": current_user.id,
        "public_id": current_user.public_id,
        "email": current_user.email,
        "full_name": current_user.full_name,
        "date_of_birth": current_user.date_of_birth.isoformat() if current_user.date_of_birth else None,
        "is_active": current_user.is_active,
        "partner_id": current_user.partner_id,
        "is_admin": current_user.is_admin,
        "photo_url": current_user.photo_url,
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
    entry = SpiritualEntry(**payload.model_dump(), user_id=current_user.id)
    session.add(entry)
    session.commit()
    session.refresh(entry)
    return entry

@app.get("/spiritual/entries")
def list_spiritual(current_user: User = Depends(get_current_user), session: Session = Depends(get_session)):
    return session.exec(select(SpiritualEntry).where(SpiritualEntry.user_id == current_user.id)).all()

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
    log = HealthLog(**payload.model_dump(), user_id=current_user.id)
    session.add(log)
    session.commit()
    session.refresh(log)
    return log

@app.get("/health/logs")
def list_health(current_user: User = Depends(get_current_user), session: Session = Depends(get_session)):
    return session.exec(select(HealthLog).where(HealthLog.user_id == current_user.id)).all()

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

_uploads = writable_directory("uploads", "/tmp/path-partner-uploads")
app.mount("/uploads", StaticFiles(directory=str(_uploads)), name="uploads")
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
    uvicorn.run("path_partner:app", host="0.0.0.0", port=8000, reload=True)
