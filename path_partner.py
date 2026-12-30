# path_partner.py
# Path & Partner — Complete single-file FastAPI backend starter
# Unified hub: Relationship logistics (short-to-long distance) + Spiritual practice layer
# + XR/AR/VR/MR session metadata + Health/computing tech hooks + Text/Voice/Video chat stubs
# + Cryptocurrency wallets/trading skeleton
# Platforms supported via this API: Mobile (iOS/Android), Web (PWA), Desktop (Windows/Linux/Mac)
# Python 3.11+ | Run: uvicorn path_partner:app --reload
# Dependencies: fastapi uvicorn[standard] sqlmodel pydantic-settings python-jose[cryptography] passlib[bcrypt] python-multipart

from fastapi import FastAPI, Depends, HTTPException, status, WebSocket, WebSocketDisconnect, Body, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.security import OAuth2PasswordBearer, OAuth2PasswordRequestForm
from sqlmodel import SQLModel, Field, create_engine, Session, select
from pydantic import BaseModel, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict
from passlib.context import CryptContext
from jose import JWTError, jwt
from typing import Optional, List
from datetime import datetime, timedelta, timezone
from contextlib import asynccontextmanager
import json
import sys
import types

# ====================== CONFIG ======================
class Settings(BaseSettings):
    PROJECT_NAME: str = "Path & Partner"
    SECRET_KEY: str = "change-this-to-a-long-random-string-in-production"
    ALGORITHM: str = "HS256"
    ACCESS_TOKEN_EXPIRE_MINUTES: int = 60 * 24 * 7
    DATABASE_URL: str = "sqlite:///./path_partner.db"

    model_config = SettingsConfigDict(env_file=".env")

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

# ====================== DATABASE ======================
engine = create_engine(settings.DATABASE_URL, echo=False)

def get_session():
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
else:
    class User(SQLModel, table=True):
        id: Optional[int] = Field(default=None, primary_key=True)
        email: str = Field(unique=True, index=True)
        hashed_password: str
        full_name: Optional[str] = None
        is_active: bool = True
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

    class ChatMessage(SQLModel, table=True):
        id: Optional[int] = Field(default=None, primary_key=True)
        sender_id: int = Field(foreign_key="user.id")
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
    sys.modules[_MODEL_REGISTRY] = _registry

# ====================== REQUEST SCHEMAS ======================
class RegisterRequest(BaseModel):
    email: str
    password: str
    full_name: Optional[str] = None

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

# ====================== AUTH HELPERS ======================
def verify_password(plain_password, hashed_password):
    return pwd_context.verify(plain_password, hashed_password)

def get_password_hash(password):
    return pwd_context.hash(password)

def create_access_token(data: dict):
    to_encode = data.copy()
    expire = utcnow() + timedelta(minutes=settings.ACCESS_TOKEN_EXPIRE_MINUTES)
    to_encode.update({"exp": expire})
    return jwt.encode(to_encode, settings.SECRET_KEY, algorithm=settings.ALGORITHM)

async def get_current_user(token: str = Depends(oauth2_scheme), session: Session = Depends(get_session)):
    credentials_exception = HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Could not validate credentials",
        headers={"WWW-Authenticate": "Bearer"},
    )
    try:
        payload = jwt.decode(token, settings.SECRET_KEY, algorithms=[settings.ALGORITHM])
        email: str = payload.get("sub")
        if email is None:
            raise credentials_exception
    except JWTError:
        raise credentials_exception
    user = session.exec(select(User).where(User.email == email)).first()
    if user is None:
        raise credentials_exception
    return user

# ====================== APP ======================
@asynccontextmanager
async def lifespan(app: FastAPI):
    SQLModel.metadata.create_all(engine)
    yield

app = FastAPI(
    title="Path & Partner",
    description="Single hub for structured short-to-long-distance relationships with spiritual dimension (Ifá/energy layer), XR/AR/VR/MR assets, health & computing tech support, voice/video/text chat, and crypto wallets/trading. Multi-platform API for mobile, web, and desktop (Windows/Linux/Mac).",
    version="0.2.0",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# ====================== AUTH ROUTES ======================
@app.post("/auth/register")
def register(
    payload: Optional[RegisterRequest] = Body(default=None),
    email: Optional[str] = Query(default=None),
    password: Optional[str] = Query(default=None),
    full_name: Optional[str] = Query(default=None),
    session: Session = Depends(get_session),
):
    if payload is not None:
        email = payload.email
        password = payload.password
        full_name = payload.full_name
    if not email or not password:
        raise HTTPException(status_code=422, detail="email and password are required")
    existing = session.exec(select(User).where(User.email == email)).first()
    if existing:
        raise HTTPException(status_code=400, detail="Email already registered")
    user = User(email=email, hashed_password=get_password_hash(password), full_name=full_name)
    session.add(user)
    session.commit()
    session.refresh(user)
    return {"id": user.id, "email": user.email}

@app.post("/auth/token")
def login(form_data: OAuth2PasswordRequestForm = Depends(), session: Session = Depends(get_session)):
    user = session.exec(select(User).where(User.email == form_data.username)).first()
    if not user or not verify_password(form_data.password, user.hashed_password):
        raise HTTPException(status_code=400, detail="Incorrect email or password")
    access_token = create_access_token(data={"sub": user.email})
    return {"access_token": access_token, "token_type": "bearer"}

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
        self.active_connections: List[WebSocket] = []

    async def connect(self, websocket: WebSocket):
        await websocket.accept()
        self.active_connections.append(websocket)

    def disconnect(self, websocket: WebSocket):
        if websocket in self.active_connections:
            self.active_connections.remove(websocket)

    async def broadcast(self, message: str):
        for connection in self.active_connections:
            await connection.send_text(message)

manager = ConnectionManager()

@app.websocket("/ws/chat")
async def websocket_endpoint(websocket: WebSocket):
    await manager.connect(websocket)
    try:
        while True:
            data = await websocket.receive_text()
            # In production: parse JSON, save to ChatMessage, associate with authenticated user
            await manager.broadcast(data)
    except WebSocketDisconnect:
        manager.disconnect(websocket)

@app.post("/chat/messages")
def save_message(payload: ChatMessageCreate, current_user: User = Depends(get_current_user), session: Session = Depends(get_session)):
    msg = ChatMessage(**payload.model_dump(), sender_id=current_user.id)
    session.add(msg)
    session.commit()
    session.refresh(msg)
    return msg

# ====================== ROOT ======================
@app.get("/")
def root():
    return {
        "app": "Path & Partner",
        "description": "Relationship + Spiritual + XR + Health + Chat + Crypto hub",
        "platforms": ["mobile", "web", "desktop-windows", "desktop-linux", "desktop-mac"],
        "docs": "/docs"
    }

if __name__ == "__main__":
    import uvicorn
    uvicorn.run("path_partner:app", host="0.0.0.0", port=8000, reload=True)
