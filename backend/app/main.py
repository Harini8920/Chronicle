
import os
import io
import json
import shutil
import uuid

from datetime import datetime, timedelta
from pathlib import Path
from typing import Optional
from xml.sax.saxutils import escape

from fastapi import (
    FastAPI,
    Depends,
    HTTPException,
    UploadFile,
    File,
    Form,
)
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.security import OAuth2PasswordBearer
from fastapi.staticfiles import StaticFiles
from starlette.background import BackgroundTask

from jose import jwt
from passlib.context import CryptContext

from sqlalchemy import (
    create_engine,
    inspect,
    text,
    Column,
    Integer,
    String,
    Text,
    DateTime,
    Boolean,
    Index,
)
from sqlalchemy.orm import declarative_base, sessionmaker, Session

from pypdf import PdfReader, PdfWriter

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
from reportlab.lib.units import inch
from reportlab.lib.utils import ImageReader
from reportlab.platypus import (
    SimpleDocTemplate,
    Paragraph,
    Spacer,
    PageBreak,
    KeepTogether,
    Image as ReportImage,
    Table,
    TableStyle,
)
from PIL import Image as PILImage
from docx.shared import Inches, Pt, RGBColor
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.enum.table import WD_TABLE_ALIGNMENT, WD_CELL_VERTICAL_ALIGNMENT
from docx.oxml import OxmlElement
from docx.oxml.ns import qn

from docx import Document

from . import report_engine, assembly, docx_engine


# ============================================================
# CONFIGURATION
# ============================================================

SECRET = os.getenv("JWT_SECRET", "dev-only-change-me")
ALGORITHM = "HS256"

DATABASE_URL = os.getenv(
    "DATABASE_URL",
    "sqlite:///./data/chronicle.db"
)

UPLOAD_DIR = Path(os.getenv("UPLOAD_DIR", "./uploads"))
UPLOAD_DIR.mkdir(parents=True, exist_ok=True)

if DATABASE_URL.startswith("sqlite"):
    Path("./data").mkdir(exist_ok=True)

engine = create_engine(
    DATABASE_URL,
    connect_args=(
        {"check_same_thread": False}
        if DATABASE_URL.startswith("sqlite")
        else {}
    ),
)

SessionLocal = sessionmaker(
    bind=engine,
    autoflush=False,
    autocommit=False,
)

Base = declarative_base()

pwd = CryptContext(
    schemes=["bcrypt"],
    deprecated="auto",
)

oauth = OAuth2PasswordBearer(tokenUrl="/api/login")


# ============================================================
# DATABASE MODELS
# ============================================================

class User(Base):
    __tablename__ = "users"

    id = Column(Integer, primary_key=True)
    name = Column(String(120), nullable=False)
    email = Column(String(200), unique=True, nullable=False)
    password = Column(String(255), nullable=False)
    role = Column(String(20), default="viewer")
    active = Column(Boolean, default=True)


class Event(Base):
    __tablename__ = "events"

    id = Column(Integer, primary_key=True)
    title = Column(String(250), nullable=False)
    event_date = Column(String(40), default="")
    start_time = Column(String(80), default="")
    venue = Column(String(200), default="")
    description = Column(Text, default="")
    objective = Column(Text, default="")
    activities = Column(Text, default="")
    outcomes = Column(Text, default="")
    participants = Column(String(80), default="")
    resource_persons = Column(Text, default="")
    highlights = Column(Text, default="")
    end_date = Column(String(40), default="")
    registered = Column(String(40), default="")
    attended = Column(String(40), default="")
    organized_by = Column(String(200), default="")
    academic_year = Column(String(40), default="")
    tagline = Column(String(250), default="")
    key_highlights = Column(Text, default="")
    circular_date = Column(String(40), default="")
    circular_text = Column(Text, default="")
    leadership_override = Column(Text, default="")
    coordinators_override = Column(Text, default="")
    copy_to_override = Column(Text, default="")
    signatories_override = Column(Text, default="")
    extra_sections = Column(Text, default="")
    historical = Column(Boolean, default=False, nullable=False)
    source_page_start = Column(Integer, nullable=True)
    source_page_end = Column(Integer, nullable=True)
    status = Column(String(30), default="draft")
    created_by = Column(Integer, nullable=False)
    deleted = Column(Boolean, default=False)
    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(
        DateTime,
        default=datetime.utcnow,
        onupdate=datetime.utcnow,
    )


class Profile(Base):
    __tablename__ = "profile"

    id = Column(Integer, primary_key=True)
    key = Column(String(100), unique=True, nullable=False)
    value = Column(Text, default="")


class Asset(Base):
    __tablename__ = "assets"

    id = Column(Integer, primary_key=True)
    filename = Column(String(255), nullable=False)
    stored_name = Column(String(255), nullable=False)
    kind = Column(String(40), default="gallery")
    event_id = Column(Integer, nullable=True)
    caption = Column(String(500), default="")
    resource_person_id = Column(Integer, nullable=True)
    display_order = Column(Integer, default=0)


class ResourcePerson(Base):
    __tablename__ = "resource_persons"

    id = Column(Integer, primary_key=True)
    event_id = Column(Integer, nullable=False, index=True)
    name = Column(String(200), nullable=False)
    roll_number = Column(String(80), default="")
    department = Column(String(200), default="")
    section = Column(String(200), default="")
    designation = Column(String(300), default="")
    display_order = Column(Integer, default=0)
    portrait_asset_id = Column(Integer, nullable=True)


Base.metadata.create_all(engine)


def migrate_event_import_columns():
    existing_columns = {
        column["name"]
        for column in inspect(engine).get_columns("events")
    }

    with engine.begin() as connection:
        if "historical" not in existing_columns:
            connection.execute(text(
                "ALTER TABLE events ADD COLUMN historical BOOLEAN NOT NULL DEFAULT FALSE"
            ))

        if "source_page_start" not in existing_columns:
            connection.execute(text(
                "ALTER TABLE events ADD COLUMN source_page_start INTEGER"
            ))

        if "source_page_end" not in existing_columns:
            connection.execute(text(
                "ALTER TABLE events ADD COLUMN source_page_end INTEGER"
            ))


migrate_event_import_columns()

def migrate_asset_caption():
    existing_columns = {
        column["name"]
        for column in inspect(engine).get_columns("assets")
    }
    if "caption" not in existing_columns:
        with engine.begin() as connection:
            connection.execute(text(
                "ALTER TABLE assets ADD COLUMN caption VARCHAR(500) DEFAULT ''"
            ))

migrate_asset_caption()


def add_missing_columns(table, columns):
    """Safe, additive schema update: never drops or rewrites existing data."""
    existing = {c["name"] for c in inspect(engine).get_columns(table)}
    with engine.begin() as connection:
        for name, ddl in columns.items():
            if name not in existing:
                connection.execute(text(f"ALTER TABLE {table} ADD COLUMN {name} {ddl}"))


add_missing_columns("events", {
    "end_date": "VARCHAR(40) DEFAULT ''", "registered": "VARCHAR(40) DEFAULT ''",
    "attended": "VARCHAR(40) DEFAULT ''", "organized_by": "VARCHAR(200) DEFAULT ''",
    "academic_year": "VARCHAR(40) DEFAULT ''", "tagline": "VARCHAR(250) DEFAULT ''",
    "key_highlights": "TEXT DEFAULT ''", "circular_date": "VARCHAR(40) DEFAULT ''",
    "circular_text": "TEXT DEFAULT ''", "leadership_override": "TEXT DEFAULT ''",
    "coordinators_override": "TEXT DEFAULT ''", "copy_to_override": "TEXT DEFAULT ''",
    "signatories_override": "TEXT DEFAULT ''", "extra_sections": "TEXT DEFAULT ''",
})
add_missing_columns("assets", {
    "resource_person_id": "INTEGER", "display_order": "INTEGER DEFAULT 0",
})

EVENT_FIELDS = [
    "title", "event_date", "end_date", "start_time", "venue", "description", "objective",
    "activities", "outcomes", "participants", "registered", "attended", "organized_by",
    "academic_year", "tagline", "resource_persons", "highlights", "key_highlights",
    "circular_date", "circular_text", "leadership_override", "coordinators_override",
    "copy_to_override", "signatories_override", "extra_sections",
]


# ============================================================
# APPLICATION
# ============================================================

app = FastAPI(
    title="CHRONICLE API",
    version="1.2.0",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


# ============================================================
# DATABASE AND AUTHENTICATION
# ============================================================

def db():
    session = SessionLocal()

    try:
        yield session
    finally:
        session.close()


def token_for(user):
    return jwt.encode(
        {
            "sub": str(user.id),
            "exp": datetime.utcnow() + timedelta(hours=12),
        },
        SECRET,
        algorithm=ALGORITHM,
    )


def current_user(
    token=Depends(oauth),
    s: Session = Depends(db),
):
    try:
        payload = jwt.decode(
            token,
            SECRET,
            algorithms=[ALGORITHM],
        )

        uid = int(payload["sub"])

    except Exception:
        raise HTTPException(
            status_code=401,
            detail="Invalid or expired session",
        )

    user = s.get(User, uid)

    if not user or not user.active:
        raise HTTPException(
            status_code=401,
            detail="Account unavailable",
        )

    return user


def require(*roles):
    def check(user=Depends(current_user)):
        if user.role not in roles:
            raise HTTPException(
                status_code=403,
                detail="You do not have permission for this action",
            )

        return user

    return check


def user_json(user):
    return {
        "id": user.id,
        "name": user.name,
        "email": user.email,
        "role": user.role,
    }


def event_json(event):
    return {
        key: getattr(event, key)
        for key in [
            "id",
            "title",
            "event_date",
            "start_time",
            "venue",
            "description",
            "objective",
            "activities",
            "outcomes",
            "participants",
            "resource_persons",
            "highlights",
            "end_date", "registered", "attended", "organized_by", "academic_year", "tagline",
            "key_highlights", "circular_date", "circular_text", "leadership_override",
            "coordinators_override", "copy_to_override", "signatories_override", "extra_sections",
            "historical",
            "source_page_start",
            "source_page_end",
            "status",
            "created_by",
            "deleted",
            "created_at",
            "updated_at",
        ]
    }


# ============================================================
# INITIAL ADMIN
# ============================================================

@app.on_event("startup")
def seed_admin():
    session = SessionLocal()

    try:
        email = os.getenv(
            "ADMIN_EMAIL",
            "admin@chronicle.local",
        ).lower()

        existing = (
            session.query(User)
            .filter_by(email=email)
            .first()
        )

        if not existing:
            admin = User(
                name="Chronicle Admin",
                email=email,
                password=pwd.hash(
                    os.getenv(
                        "ADMIN_PASSWORD",
                        "ChangeMe123!",
                    )
                ),
                role="admin",
            )

            session.add(admin)
            session.commit()

    finally:
        session.close()


# ============================================================
# HEALTH
# ============================================================

@app.get("/api/health")
def health():
    return {
        "ok": True,
        "app": "CHRONICLE",
    }


# ============================================================
# LOGIN
# ============================================================

@app.post("/api/login")
def login(
    payload: dict,
    s: Session = Depends(db),
):
    email = payload.get("email", "").lower()
    password = payload.get("password", "")

    user = (
        s.query(User)
        .filter_by(email=email, active=True)
        .first()
    )

    if not user or not pwd.verify(password, user.password):
        raise HTTPException(
            status_code=401,
            detail="Email or password is incorrect",
        )

    return {
        "access_token": token_for(user),
        "user": user_json(user),
    }


@app.get("/api/me")
def me(user=Depends(current_user)):
    return user_json(user)


# ============================================================
# USER MANAGEMENT
# ============================================================

@app.get("/api/users")
def users(
    s: Session = Depends(db),
    u=Depends(require("admin")),
):
    return [
        user_json(user)
        for user in s.query(User).order_by(User.name).all()
    ]


@app.post("/api/users")
def create_user(
    p: dict,
    s: Session = Depends(db),
    u=Depends(require("admin")),
):
    email = p.get("email", "").lower()

    if s.query(User).filter_by(email=email).first():
        raise HTTPException(
            status_code=409,
            detail="Email already exists",
        )

    if p.get("role") not in ["editor", "viewer", "admin"]:
        raise HTTPException(
            status_code=400,
            detail="Invalid role",
        )

    if not p.get("name") or not p.get("password"):
        raise HTTPException(
            status_code=400,
            detail="Name and password are required",
        )

    user = User(
        name=p["name"],
        email=email,
        password=pwd.hash(p["password"]),
        role=p["role"],
    )

    s.add(user)
    s.commit()
    s.refresh(user)

    return user_json(user)


# ============================================================
# EVENT MANAGEMENT
# ============================================================

@app.get("/api/events")
def events(
    include_deleted: bool = False,
    s: Session = Depends(db),
    u=Depends(current_user),
):
    query = s.query(Event)

    if not include_deleted:
        query = query.filter_by(deleted=False)

    if u.role == "viewer":
        query = query.filter_by(
            status="approved",
            deleted=False,
        )

    return [
        event_json(event)
        for event in query.order_by(
            Event.event_date.desc(),
            Event.id.desc(),
        ).all()
    ]


@app.post("/api/events")
def create_event(
    p: dict,
    s: Session = Depends(db),
    u=Depends(require("admin", "editor")),
):
    fields = EVENT_FIELDS

    if not p.get("title"):
        raise HTTPException(
            status_code=400,
            detail="Event title is required",
        )

    event = Event(
        **{key: (p.get(key) if p.get(key) is not None else "") for key in fields},
        created_by=u.id,
    )

    s.add(event)
    s.commit()
    s.refresh(event)

    return event_json(event)


@app.put("/api/events/{eid}")
def update_event(
    eid: int,
    p: dict,
    s: Session = Depends(db),
    u=Depends(require("admin", "editor")),
):
    event = s.get(Event, eid)

    if not event or event.deleted:
        raise HTTPException(
            status_code=404,
            detail="Event not found",
        )

    if u.role != "admin" and event.created_by != u.id:
        raise HTTPException(
            status_code=403,
            detail="Editors can edit their own events",
        )

    if event.status == "approved" and u.role != "admin":
        raise HTTPException(
            status_code=403,
            detail="Approved events require admin changes",
        )

    fields = EVENT_FIELDS

    for key in fields:
        if key in p:
            setattr(event, key, p[key])

    event.status = "draft"

    s.commit()
    s.refresh(event)

    return event_json(event)


@app.post("/api/events/{eid}/submit")
def submit_event(
    eid: int,
    s: Session = Depends(db),
    u=Depends(require("admin", "editor")),
):
    event = s.get(Event, eid)

    if not event or event.deleted:
        raise HTTPException(
            status_code=404,
            detail="Event not found",
        )

    if u.role != "admin" and event.created_by != u.id:
        raise HTTPException(
            status_code=403,
            detail="Not your event",
        )

    event.status = "pending"

    s.commit()

    return event_json(event)


@app.post("/api/events/{eid}/approve")
def approve_event(
    eid: int,
    decision: dict,
    s: Session = Depends(db),
    u=Depends(require("admin")),
):
    event = s.get(Event, eid)

    if not event or event.deleted:
        raise HTTPException(
            status_code=404,
            detail="Event not found",
        )

    event.status = (
        "approved"
        if decision.get("approved")
        else "rejected"
    )

    s.commit()

    return event_json(event)


@app.delete("/api/events/{eid}")
def delete_event(
    eid: int,
    s: Session = Depends(db),
    u=Depends(require("admin")),
):
    event = s.get(Event, eid)

    if not event:
        raise HTTPException(
            status_code=404,
            detail="Event not found",
        )

    if event.historical:
        raise HTTPException(
            status_code=403,
            detail="Historical master-report events cannot be deleted individually.",
        )

    event.deleted = True

    s.commit()

    return {
        "ok": True,
        "message": "Moved to Recently Deleted",
    }


@app.post("/api/events/{eid}/restore")
def restore_event(
    eid: int,
    s: Session = Depends(db),
    u=Depends(require("admin")),
):
    event = s.get(Event, eid)

    if not event:
        raise HTTPException(
            status_code=404,
            detail="Event not found",
        )

    event.deleted = False

    s.commit()

    return event_json(event)


@app.delete("/api/events/{eid}/permanent")
def permanently_delete_event(
    eid: int,
    s: Session = Depends(db),
    u=Depends(require("admin")),
):
    event = s.get(Event, eid)

    if not event:
        raise HTTPException(
            status_code=404,
            detail="Event not found",
        )

    if not event.deleted:
        raise HTTPException(
            status_code=400,
            detail="Move the event to Recently Deleted before permanently deleting it.",
        )

    if event.historical:
        raise HTTPException(
            status_code=403,
            detail="Historical master-report events cannot be permanently deleted individually.",
        )

    assets = (
        s.query(Asset)
        .filter_by(event_id=event.id)
        .all()
    )

    files_to_remove = []
    upload_root = UPLOAD_DIR.resolve()

    for item in assets:
        stored_name = item.stored_name or ""

        if not stored_name or Path(stored_name).name != stored_name:
            continue

        file_path = UPLOAD_DIR / stored_name

        try:
            if file_path.parent.resolve() == upload_root:
                files_to_remove.append(file_path)
        except OSError:
            continue

    try:
        for item in assets:
            s.delete(item)

        for rp in s.query(ResourcePerson).filter_by(event_id=event.id).all():
            s.delete(rp)

        s.delete(event)
        s.commit()

    except Exception:
        s.rollback()
        raise HTTPException(
            status_code=500,
            detail="Permanent deletion failed. No uploaded files were removed.",
        )

    cleanup_warnings = []

    for file_path in files_to_remove:
        try:
            if file_path.is_file() or file_path.is_symlink():
                file_path.unlink()
        except OSError:
            cleanup_warnings.append(file_path.name)

    return {
        "ok": True,
        "message": "Event permanently deleted.",
        "deleted_assets": len(assets),
        "cleanup_warnings": cleanup_warnings,
    }


# ============================================================
# CLUB PROFILE
# ============================================================

@app.get("/api/profile")
def get_profile(
    s: Session = Depends(db),
    u=Depends(current_user),
):
    return {
        item.key: item.value
        for item in s.query(Profile).all()
    }


@app.put("/api/profile")
def put_profile(
    p: dict,
    s: Session = Depends(db),
    u=Depends(require("admin")),
):
    for key, value in p.items():
        row = (
            s.query(Profile)
            .filter_by(key=key)
            .first()
        )

        if not row:
            row = Profile(key=key)
            s.add(row)

        row.value = (
            json.dumps(value, ensure_ascii=False)
            if isinstance(value, (list, dict))
            else str(value)
        )

    s.commit()

    return {"ok": True}


# ============================================================
# EVENT FILES, RESOURCE PERSONS AND ASSETS
# ============================================================

EVENT_IMAGE_CATEGORIES = [
    "banner", "poster", "resource_person", "main_photo",
    "action_photo", "gallery", "document",
]
CATEGORY_LABELS = {
    "banner": "Event Banner / Cover Image",
    "poster": "Event Poster",
    "resource_person": "Resource Person Portrait",
    "main_photo": "Main Event Photograph",
    "action_photo": "Event-in-Action Photograph",
    "gallery": "General Photo Gallery",
    "document": "Supporting Document",
}
SINGLE_IMAGE_CATEGORIES = {"banner", "main_photo"}
IMAGE_EXTENSIONS = [".png", ".jpg", ".jpeg", ".webp"]
MAX_UPLOAD_BYTES = int(os.getenv("MAX_UPLOAD_MB", "30")) * 1024 * 1024


def category_of(kind):
    return "gallery" if kind == "event" else kind


def asset_json(item):
    return {
        "id": item.id,
        "filename": item.filename,
        "kind": category_of(item.kind),
        "category": category_of(item.kind),
        "event_id": item.event_id,
        "caption": item.caption or "",
        "resource_person_id": item.resource_person_id,
        "display_order": item.display_order or 0,
        "url": f"/api/assets/{item.id}",
        "thumb_url": f"/api/assets/{item.id}/thumb",
    }


def person_json(rp):
    return {
        "id": rp.id, "event_id": rp.event_id, "name": rp.name,
        "roll_number": rp.roll_number or "", "department": rp.department or "",
        "section": rp.section or "", "designation": rp.designation or "",
        "display_order": rp.display_order or 0,
        "portrait_asset_id": rp.portrait_asset_id,
    }


def editable_event(s, u, eid):
    event = s.get(Event, eid)
    if not event or event.deleted:
        raise HTTPException(status_code=404, detail="Event not found")
    if u.role != "admin" and event.created_by != u.id:
        raise HTTPException(status_code=403, detail="You cannot change this event")
    if event.status == "approved" and u.role != "admin":
        raise HTTPException(status_code=403, detail="Approved events require admin changes")
    return event


def visible_event(s, u, eid):
    event = s.get(Event, eid)
    if not event or event.deleted:
        raise HTTPException(status_code=404, detail="Event not found")
    if u.role == "viewer" and event.status != "approved":
        raise HTTPException(status_code=403, detail="This event is not approved")
    if u.role == "editor" and event.created_by != u.id and event.status != "approved":
        raise HTTPException(status_code=403, detail="You cannot access this event")
    return event


def _unlink_stored(names):
    for name in names:
        if name and Path(name).name == name:
            try:
                path = UPLOAD_DIR / name
                if path.is_file():
                    path.unlink()
            except OSError:
                pass


def drop_asset(s, item):
    """Delete an asset row (no commit) and return the stored file name to unlink."""
    for rp in s.query(ResourcePerson).filter_by(portrait_asset_id=item.id).all():
        rp.portrait_asset_id = None
    stored = item.stored_name
    s.delete(item)
    return stored


def next_order(s, event_id, kind):
    last = (s.query(Asset).filter_by(event_id=event_id, kind=kind)
            .order_by(Asset.display_order.desc()).first())
    return (last.display_order or 0) + 1 if last else 1


# ---------------------------- resource persons ----------------------------

PERSON_FIELDS = ["name", "roll_number", "department", "section", "designation"]


@app.get("/api/events/{eid}/resource-persons")
def list_resource_persons(eid: int, s: Session = Depends(db), u=Depends(current_user)):
    visible_event(s, u, eid)
    rows = (s.query(ResourcePerson).filter_by(event_id=eid)
            .order_by(ResourcePerson.display_order, ResourcePerson.id).all())
    return [person_json(r) for r in rows]


@app.post("/api/events/{eid}/resource-persons")
def create_resource_person(eid: int, p: dict, s: Session = Depends(db),
                           u=Depends(require("admin", "editor"))):
    editable_event(s, u, eid)
    if not (p.get("name") or "").strip():
        raise HTTPException(status_code=400, detail="Resource person name is required")
    last = (s.query(ResourcePerson).filter_by(event_id=eid)
            .order_by(ResourcePerson.display_order.desc()).first())
    rp = ResourcePerson(
        event_id=eid, display_order=(last.display_order or 0) + 1 if last else 1,
        **{k: (p.get(k) or "").strip() for k in PERSON_FIELDS})
    s.add(rp)
    s.commit()
    s.refresh(rp)
    return person_json(rp)


@app.put("/api/resource-persons/{rid}")
def update_resource_person(rid: int, p: dict, s: Session = Depends(db),
                           u=Depends(require("admin", "editor"))):
    rp = s.get(ResourcePerson, rid)
    if not rp:
        raise HTTPException(status_code=404, detail="Resource person not found")
    editable_event(s, u, rp.event_id)
    for key in PERSON_FIELDS:
        if key in p:
            setattr(rp, key, (p[key] or "").strip())
    if not rp.name:
        raise HTTPException(status_code=400, detail="Resource person name is required")
    if "display_order" in p:
        rp.display_order = int(p["display_order"])
    s.commit()
    return person_json(rp)


@app.delete("/api/resource-persons/{rid}")
def delete_resource_person(rid: int, s: Session = Depends(db),
                           u=Depends(require("admin", "editor"))):
    rp = s.get(ResourcePerson, rid)
    if not rp:
        raise HTTPException(status_code=404, detail="Resource person not found")
    editable_event(s, u, rp.event_id)
    files = []
    for a in s.query(Asset).filter_by(resource_person_id=rid).all():
        files.append(drop_asset(s, a))
    s.delete(rp)
    s.commit()
    _unlink_stored(files)
    return {"ok": True}


# ------------------------------- uploads ---------------------------------

@app.post("/api/upload")
async def upload(
    file: UploadFile = File(...),
    kind: str = Form("gallery"),
    event_id: Optional[int] = Form(None),
    caption: str = Form(""),
    resource_person_id: Optional[int] = Form(None),
    display_order: Optional[int] = Form(None),
    s: Session = Depends(db),
    u=Depends(require("admin", "editor")),
):
    kind = category_of(kind)
    if kind not in EVENT_IMAGE_CATEGORIES:
        raise HTTPException(status_code=400, detail="Invalid upload category")
    extension = Path(file.filename or "").suffix.lower()
    allowed = IMAGE_EXTENSIONS + ([".pdf", ".docx"] if kind == "document" else [])
    if extension not in allowed:
        raise HTTPException(
            status_code=400,
            detail="This category accepts image files only (PNG, JPG, WEBP)"
            if kind != "document" else "Unsupported file type")
    if event_id is None:
        raise HTTPException(status_code=400, detail="event_id is required")
    event = editable_event(s, u, event_id)

    rp = None
    if kind == "resource_person" and resource_person_id is not None:
        rp = s.get(ResourcePerson, resource_person_id)
        if not rp or rp.event_id != event.id:
            raise HTTPException(status_code=400, detail="Resource person does not belong to this event")
    elif kind != "resource_person":
        resource_person_id = None

    stored_name = f"{uuid.uuid4().hex}{extension}"
    destination = UPLOAD_DIR / stored_name
    size = 0
    try:
        with destination.open("wb") as output:
            while True:
                chunk = await file.read(1024 * 1024)
                if not chunk:
                    break
                size += len(chunk)
                if size > MAX_UPLOAD_BYTES:
                    raise HTTPException(status_code=413, detail=f"File is larger than {MAX_UPLOAD_BYTES // (1024 * 1024)} MB")
                output.write(chunk)
    except HTTPException:
        destination.unlink(missing_ok=True)
        raise
    finally:
        await file.close()

    if extension in IMAGE_EXTENSIONS:
        try:
            with PILImage.open(destination) as probe:
                probe.verify()
        except Exception:
            destination.unlink(missing_ok=True)
            raise HTTPException(status_code=400, detail="The file is not a valid image")

    stale_files = []
    try:
        if kind in SINGLE_IMAGE_CATEGORIES:
            for old in s.query(Asset).filter_by(event_id=event.id, kind=kind).all():
                stale_files.append(drop_asset(s, old))
        if rp is not None:
            for old in s.query(Asset).filter_by(resource_person_id=rp.id, kind="resource_person").all():
                stale_files.append(drop_asset(s, old))
        asset = Asset(
            filename=file.filename or stored_name, stored_name=stored_name, kind=kind,
            event_id=event.id, caption=(caption or "")[:500],
            resource_person_id=rp.id if rp else None,
            display_order=display_order if display_order is not None else next_order(s, event.id, kind),
        )
        s.add(asset)
        s.flush()
        if rp is not None:
            rp.portrait_asset_id = asset.id
        s.commit()
        s.refresh(asset)
    except Exception:
        s.rollback()
        destination.unlink(missing_ok=True)
        raise
    _unlink_stored(stale_files)
    return asset_json(asset)


@app.get("/api/categories")
def categories(u=Depends(current_user)):
    return [{"id": k, "label": CATEGORY_LABELS[k], "single": k in SINGLE_IMAGE_CATEGORIES}
            for k in EVENT_IMAGE_CATEGORIES]


@app.get("/api/events/{eid}/assets")
def event_assets(eid: int, s: Session = Depends(db), u=Depends(current_user)):
    visible_event(s, u, eid)
    rows = (s.query(Asset).filter_by(event_id=eid)
            .order_by(Asset.display_order, Asset.id).all())
    return [asset_json(item) for item in rows]


@app.put("/api/assets/{aid}")
def update_asset(aid: int, p: dict, s: Session = Depends(db),
                 u=Depends(require("admin", "editor"))):
    item = s.get(Asset, aid)
    if not item or item.event_id is None:
        raise HTTPException(status_code=404, detail="File not found")
    event = editable_event(s, u, item.event_id)
    if "caption" in p:
        item.caption = (p["caption"] or "")[:500]
    if "display_order" in p:
        item.display_order = int(p["display_order"])
    new_kind = category_of(p.get("kind", item.kind))
    if new_kind != category_of(item.kind):
        if new_kind not in EVENT_IMAGE_CATEGORIES:
            raise HTTPException(status_code=400, detail="Invalid category")
        if Path(item.stored_name).suffix.lower() not in IMAGE_EXTENSIONS and new_kind != "document":
            raise HTTPException(status_code=400, detail="Only images can use this category")
        for rp in s.query(ResourcePerson).filter_by(portrait_asset_id=item.id).all():
            rp.portrait_asset_id = None
        item.resource_person_id = None
        item.kind = new_kind
        item.display_order = next_order(s, event.id, new_kind)
    if item.kind == "resource_person" and "resource_person_id" in p:
        rid = p["resource_person_id"]
        for rp in s.query(ResourcePerson).filter_by(portrait_asset_id=item.id).all():
            rp.portrait_asset_id = None
        item.resource_person_id = None
        if rid:
            rp = s.get(ResourcePerson, int(rid))
            if not rp or rp.event_id != event.id:
                raise HTTPException(status_code=400, detail="Resource person does not belong to this event")
            if rp.portrait_asset_id and rp.portrait_asset_id != item.id:
                previous = s.get(Asset, rp.portrait_asset_id)
                if previous:
                    previous.resource_person_id = None
            item.resource_person_id = rp.id
            rp.portrait_asset_id = item.id
    elif item.kind == "resource_person" and item.resource_person_id is None and "kind" in p:
        pass
    s.commit()
    return asset_json(item)


@app.post("/api/events/{eid}/assets/reorder")
def reorder_assets(eid: int, p: dict, s: Session = Depends(db),
                   u=Depends(require("admin", "editor"))):
    editable_event(s, u, eid)
    ids = [int(i) for i in p.get("ids", [])]
    rows = {a.id: a for a in s.query(Asset).filter(Asset.event_id == eid, Asset.id.in_(ids)).all()}
    for position, aid in enumerate(ids, 1):
        if aid in rows:
            rows[aid].display_order = position
    s.commit()
    return {"ok": True}


@app.delete("/api/assets/{aid}")
def delete_asset(aid: int, s: Session = Depends(db),
                 u=Depends(require("admin", "editor"))):
    item = s.get(Asset, aid)
    if not item:
        raise HTTPException(status_code=404, detail="File not found")
    if item.event_id is not None:
        editable_event(s, u, item.event_id)
    elif u.role != "admin":
        raise HTTPException(status_code=403, detail="Only admins can remove this file")
    stored = drop_asset(s, item)
    s.commit()
    _unlink_stored([stored])
    return {"ok": True, "message": "Attachment removed"}


def _asset_for_view(s, u, aid):
    item = s.get(Asset, aid)
    if not item:
        raise HTTPException(status_code=404, detail="File not found")
    path = UPLOAD_DIR / item.stored_name
    if not path.is_file():
        raise HTTPException(status_code=404, detail="Stored file is missing")
    if item.event_id is not None:
        visible_event(s, u, item.event_id)
    return item, path


@app.get("/api/assets/{aid}")
def asset(aid: int, s: Session = Depends(db), u=Depends(current_user)):
    item, path = _asset_for_view(s, u, aid)
    return FileResponse(path, filename=item.filename)


@app.get("/api/assets/{aid}/thumb")
def asset_thumb(aid: int, w: int = 480, s: Session = Depends(db), u=Depends(current_user)):
    item, path = _asset_for_view(s, u, aid)
    if path.suffix.lower() not in IMAGE_EXTENSIONS:
        raise HTTPException(status_code=415, detail="No preview for this file type")
    w = max(120, min(w, 1200))
    cache_dir = UPLOAD_DIR / "thumbs"
    cache_dir.mkdir(exist_ok=True)
    cached = cache_dir / f"{path.stem}_{w}.jpg"
    if not cached.is_file():
        from PIL import ImageOps
        with PILImage.open(path) as src:
            img = ImageOps.exif_transpose(src)
            if img.mode in ("RGBA", "LA", "P"):
                rgba = img.convert("RGBA")
                base = PILImage.new("RGB", rgba.size, (255, 255, 255))
                base.paste(rgba, mask=rgba.split()[3])
                img = base
            img = img.convert("RGB")
            img.thumbnail((w, w))
            img.save(cached, "JPEG", quality=82)
    return FileResponse(cached, media_type="image/jpeg")


# ------------------------------- club logos -------------------------------

LOGO_SLOT_NAMES = ["university", "arvr_club", "csi", "iaeng"]
BRAND_DIR = Path(__file__).parent / "brand"


def logo_path(s, slot, profile=None):
    value = (profile or {r.key: r.value for r in s.query(Profile).all()}).get(f"logo_{slot}", "")
    if value.startswith("asset:"):
        item = s.get(Asset, int(value.split(":", 1)[1] or 0))
        if item and (UPLOAD_DIR / item.stored_name).is_file():
            return UPLOAD_DIR / item.stored_name
    default = BRAND_DIR / f"{slot}.png"
    return default if default.is_file() else None


def _set_profile(s, key, value):
    row = s.query(Profile).filter_by(key=key).first()
    if not row:
        row = Profile(key=key)
        s.add(row)
    row.value = value


@app.get("/api/brand/{slot}")
def brand_logo(slot: str, s: Session = Depends(db), u=Depends(current_user)):
    if slot not in LOGO_SLOT_NAMES:
        raise HTTPException(status_code=404, detail="Unknown logo slot")
    path = logo_path(s, slot)
    if not path:
        raise HTTPException(status_code=404, detail="No logo")
    return FileResponse(path)


@app.post("/api/profile/logo/{slot}")
async def upload_logo(slot: str, file: UploadFile = File(...), s: Session = Depends(db),
                      u=Depends(require("admin"))):
    if slot not in LOGO_SLOT_NAMES:
        raise HTTPException(status_code=404, detail="Unknown logo slot")
    extension = Path(file.filename or "").suffix.lower()
    if extension not in IMAGE_EXTENSIONS:
        raise HTTPException(status_code=400, detail="Logos must be PNG, JPG or WEBP images")
    content = await file.read()
    if len(content) > 8 * 1024 * 1024:
        raise HTTPException(status_code=413, detail="Logo is larger than 8 MB")
    try:
        PILImage.open(io.BytesIO(content)).verify()
    except Exception:
        raise HTTPException(status_code=400, detail="The file is not a valid image")
    stored = f"logo-{slot}-{uuid.uuid4().hex[:8]}{extension}"
    (UPLOAD_DIR / stored).write_bytes(content)
    old = s.query(Profile).filter_by(key=f"logo_{slot}").first()
    old_files = []
    if old and old.value.startswith("asset:"):
        prev = s.get(Asset, int(old.value.split(":", 1)[1] or 0))
        if prev:
            old_files.append(drop_asset(s, prev))
    asset_row = Asset(filename=file.filename or stored, stored_name=stored, kind="logo", event_id=None)
    s.add(asset_row)
    s.flush()
    _set_profile(s, f"logo_{slot}", f"asset:{asset_row.id}")
    s.commit()
    _unlink_stored(old_files)
    return {"ok": True}


@app.delete("/api/profile/logo/{slot}")
def reset_logo(slot: str, s: Session = Depends(db), u=Depends(require("admin"))):
    if slot not in LOGO_SLOT_NAMES:
        raise HTTPException(status_code=404, detail="Unknown logo slot")
    row = s.query(Profile).filter_by(key=f"logo_{slot}").first()
    files = []
    if row and row.value.startswith("asset:"):
        prev = s.get(Asset, int(row.value.split(":", 1)[1] or 0))
        if prev:
            files.append(drop_asset(s, prev))
        row.value = ""
    s.commit()
    _unlink_stored(files)
    return {"ok": True}


# ============================================================
# HISTORICAL EVENTS, PROFILE DEFAULTS AND MASTER PDF
# ============================================================

HISTORICAL_DEFINITIONS = [
    # title as printed in the master index, aliases used by older imports, date, end, venue, participants, pages
    {"title": "Reality Rush 2.O", "aliases": [], "date": "2026-11-30", "end": "", "venue": "Google Meet", "participants": "46", "start": 2, "end": 6},
    {"title": "Recreation of Human Memory using Virtual Reality", "aliases": [], "date": "2026-11-24", "end": "", "venue": "Google Meet", "participants": "50", "start": 7, "end": 11},
    {"title": "Game Design & Development", "aliases": [], "date": "2026-10-18", "end": "", "venue": "Google Meet", "participants": "67", "start": 12, "end": 16},
    {"title": "AI Youth Skills Job Readiness Program", "aliases": [], "date": "2026-10-05", "end": "2026-10-09", "venue": "Main Block", "participants": "2,117", "start": 17, "end": 21},
    {"title": "MywebAR \u2013 Create. Scan. Experience.", "aliases": ["MywebAR"], "date": "2026-09-28", "end": "", "venue": "Main Block", "participants": "143", "start": 22, "end": 26},
    {"title": "DIGITwinTHON 2026", "aliases": [], "date": "2026-09-17", "end": "", "venue": "Main Block", "participants": "263", "start": 27, "end": 39},
    {"title": "WebARX \u2013 Create. Scan. Experience.", "aliases": ["WebARX"], "date": "2026-09-05", "end": "", "venue": "Main Block", "participants": "79", "start": 40, "end": 44},
    {"title": "StyleLens - AR-Powered Virtual Fashion Try-On", "aliases": ["StyleLens"], "date": "2026-08-29", "end": "", "venue": "Main Block", "participants": "45", "start": 45, "end": 49},
]


def apply_historical_definition(s, definition, created_by):
    """Create or update one historical record. Existing user values are never overwritten."""
    names = [definition["title"]] + definition["aliases"]
    event = (s.query(Event).filter(Event.historical.is_(True), Event.title.in_(names)).first()
             or s.query(Event).filter(Event.historical.is_(True),
                                      Event.source_page_start == definition["start"]).first())
    created = False
    if not event:
        event = Event(
            title=definition["title"], status="approved", created_by=created_by,
            historical=True,
            description=("Historical event imported from the original AR/VR Club master report. "
                         "The original report pages are preserved and referenced during PDF export."))
        s.add(event)
        created = True
    if event.title in definition["aliases"]:
        event.title = definition["title"]
    event.source_page_start = definition["start"]
    event.source_page_end = definition["end"]
    event.deleted = False
    if not event.event_date:
        event.event_date = definition["date"]
    if not event.end_date:
        event.end_date = definition["end"]
    if not event.venue:
        event.venue = definition["venue"]
    if not event.participants:
        event.participants = definition["participants"]
    return created


@app.on_event("startup")
def seed_profile_and_history():
    session = SessionLocal()
    try:
        defaults_file = Path(__file__).parent / "club_defaults.json"
        defaults = json.loads(defaults_file.read_text(encoding="utf-8")) if defaults_file.is_file() else {}
        for key, value in defaults.items():
            if key.startswith("_"):
                continue
            if not session.query(Profile).filter_by(key=key).first():
                session.add(Profile(key=key, value=value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)))
        admin = session.query(User).filter_by(role="admin").first()
        if session.query(Event).filter(Event.historical.is_(True)).count():
            for definition in HISTORICAL_DEFINITIONS:
                apply_historical_definition(session, definition, admin.id if admin else 1)
        session.commit()
    finally:
        session.close()


@app.post("/api/master-pdf")
async def master_pdf(file: UploadFile = File(...), s: Session = Depends(db), u=Depends(require("admin"))):
    if not (file.filename or "").lower().endswith(".pdf"):
        raise HTTPException(status_code=400, detail="Upload a PDF")
    content = await file.read()
    try:
        reader = PdfReader(io.BytesIO(content))
        if len(reader.pages) < 49:
            raise ValueError("The source report must contain at least 49 pages.")
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"The uploaded PDF is invalid or incomplete: {exc}")

    stored_name = "master-source.pdf"
    destination = UPLOAD_DIR / stored_name
    temporary_destination = UPLOAD_DIR / f"{uuid.uuid4().hex}.pdf"
    temporary_destination.write_bytes(content)
    imported_count = updated_count = 0
    try:
        for definition in HISTORICAL_DEFINITIONS:
            if apply_historical_definition(s, definition, u.id):
                imported_count += 1
            else:
                updated_count += 1
        _set_profile(s, "master_pdf", stored_name)
        _set_profile(s, "master_pdf_imported_at", datetime.utcnow().isoformat())
        s.commit()
        temporary_destination.replace(destination)
    except Exception:
        s.rollback()
        temporary_destination.unlink(missing_ok=True)
        raise HTTPException(status_code=500, detail="Historical event import failed. The previous master PDF was kept.")

    return {
        "ok": True, "filename": file.filename, "pages": len(reader.pages),
        "imported": imported_count, "updated": updated_count,
        "total_historical_events": len(HISTORICAL_DEFINITIONS),
        "message": (f"Master PDF stored. {imported_count} historical events imported and "
                    f"{updated_count} existing historical records updated. Refresh the Events page to see them."),
    }


# ============================================================
# REPORT DATA, READINESS AND EXPORT
# ============================================================

def jload(text, default):
    try:
        value = json.loads(text) if text else default
    except (ValueError, TypeError):
        return default
    return value if isinstance(value, type(default)) else default


def profile_map(s):
    return {row.key: row.value for row in s.query(Profile).all()}


def club_context(s, profile=None):
    profile = profile if profile is not None else profile_map(s)
    club = (profile.get("club_name") or "AR/VR CLUB").strip()
    logos = {}
    for slot in LOGO_SLOT_NAMES:
        path = logo_path(s, slot, profile)
        if path:
            logos[slot] = str(path)
    return {
        "club": club,
        "club_title": "AR/VR Club" if club.upper() == "AR/VR CLUB" else club,
        "institution": (profile.get("institution") or "PRAGATI UNIVERSITY").strip(),
        "academic_year": (profile.get("academic_year") or "").strip(),
        "logos": logos,
    }


def _clean_people(rows, keys):
    out = []
    for row in rows if isinstance(rows, list) else []:
        if isinstance(row, dict):
            out.append({k: str(row.get(k, "") or "").strip() for k in keys})
    return out


def build_event_payload(event, s, profile):
    """Everything the report engines need, with every image resolved by its exact asset id."""
    rows = (s.query(Asset).filter_by(event_id=event.id)
            .order_by(Asset.display_order, Asset.id).all())
    by_id = {a.id: a for a in rows}

    def entry(a):
        path = UPLOAD_DIR / a.stored_name
        if not path.is_file() or path.suffix.lower() not in IMAGE_EXTENSIONS:
            return None
        return {"id": a.id, "path": str(path), "caption": a.caption or "", "filename": a.filename}

    def group(kind):
        return [e for e in (entry(a) for a in rows if category_of(a.kind) == kind) if e]

    persons = []
    for rp in (s.query(ResourcePerson).filter_by(event_id=event.id)
               .order_by(ResourcePerson.display_order, ResourcePerson.id).all()):
        portrait = by_id.get(rp.portrait_asset_id)
        portrait_entry = entry(portrait) if portrait and portrait.kind == "resource_person" \
            and portrait.event_id == event.id else None
        persons.append({
            "id": rp.id, "name": rp.name, "roll_number": rp.roll_number,
            "department": rp.department, "section": rp.section, "designation": rp.designation,
            "portrait_path": portrait_entry["path"] if portrait_entry else None,
            "portrait_asset_id": rp.portrait_asset_id,
        })

    def resolved(override_text, profile_key, keys):
        override = _clean_people(jload(override_text, []), keys)
        if any(any(v for v in row.values()) for row in override):
            return override
        return _clean_people(jload(profile.get(profile_key, ""), []), keys)

    copy_to = [str(c).strip() for c in jload(event.copy_to_override, [])] or \
              [str(c).strip() for c in jload(profile.get("copy_to", ""), [])]
    banners, mains = group("banner"), group("main_photo")
    return {
        "id": event.id, "title": event.title, "event_date": event.event_date, "end_date": event.end_date,
        "start_time": event.start_time, "venue": event.venue, "registered": event.registered,
        "attended": event.attended, "participants": event.participants,
        "organized_by": event.organized_by, "academic_year": event.academic_year or profile.get("academic_year", ""),
        "tagline": event.tagline, "description": event.description, "objective": event.objective,
        "activities": event.activities, "outcomes": event.outcomes, "highlights": event.highlights,
        "key_highlights": event.key_highlights, "circular_date": event.circular_date,
        "circular_text": event.circular_text,
        "leadership": resolved(event.leadership_override, "leadership", ["role", "name", "phone", "designation"]),
        "coordinators": resolved(event.coordinators_override, "coordinators", ["name", "roll"]),
        "signatories": resolved(event.signatories_override, "signatories", ["title", "name", "details"]),
        "copy_to": [c for c in copy_to if c],
        "extra_sections": _clean_people(jload(event.extra_sections, []), ["heading", "text"]),
        "banner": banners[0] if banners else None,
        "posters": group("poster"),
        "main_photo": mains[0] if mains else None,
        "action_photos": group("action_photo"),
        "gallery": group("gallery"),
        "documents": group("document"),
        "resource_persons": persons,
        "historical": bool(event.historical),
    }


def readiness_report(payload, s, event):
    issues = []

    def add(level, message):
        issues.append({"level": level, "message": message})

    if not payload["event_date"]:
        add("error", "Event date is missing.")
    if not payload["venue"]:
        add("warning", "Venue / platform is missing; the cover row will be left out.")
    if not payload["start_time"]:
        add("warning", "Time is missing; the cover row will be left out.")
    if not (payload["registered"] or payload["attended"] or payload["participants"]):
        add("warning", "No participation numbers entered.")
    if not payload["banner"]:
        add("warning", "No Event Banner uploaded - the cover will use the first Event Poster instead."
            if payload["posters"] else "No Event Banner or Event Poster - the cover will have no image.")
    if not payload["posters"]:
        add("warning", "No Event Poster uploaded.")
    for p in payload["resource_persons"]:
        if not p["portrait_path"]:
            add("warning", f'Resource person "{p["name"]}" has no portrait photograph.')
    unassigned = (s.query(Asset).filter_by(event_id=event.id, kind="resource_person")
                  .filter(Asset.resource_person_id.is_(None)).count())
    if unassigned:
        add("warning", f"{unassigned} portrait upload(s) are not assigned to a resource person and will not appear in the report.")
    if not payload["main_photo"]:
        add("warning", "No Main Event Photograph uploaded.")
    if len(payload["action_photos"]) < 2:
        add("info", "Fewer than two Event-in-Action photographs.")
    if not (payload["highlights"] or "").strip():
        add("warning", "Highlights text is empty.")
    if not non_empty_lines_py(payload["key_highlights"]):
        add("warning", "No key highlights entered.")
    for label, key in (("Event overview", "description"), ("Objective", "objective"),
                       ("Activities & interaction", "activities"), ("Outcome", "outcomes")):
        if not (payload[key] or "").strip():
            add("warning", f"{label} is empty; that block will be left out.")
    if not payload["leadership"]:
        add("warning", "No leadership contacts (set them in Club settings).")
    if not payload["coordinators"]:
        add("info", "No student coordinators listed.")
    if not payload["signatories"]:
        add("warning", "No approval signatories configured.")
    return {"ready": not any(i["level"] == "error" for i in issues), "issues": issues,
            "pages": report_engine.count_event_pages(payload, club_context(s))}


def non_empty_lines_py(text):
    return [ln for ln in (text or "").splitlines() if ln.strip()]


def export_entries(s, with_master):
    profile = profile_map(s)
    events = s.query(Event).filter_by(deleted=False, status="approved").all()
    entries = []
    for event in events:
        if event.historical:
            if not (with_master and event.source_page_start and event.source_page_end):
                continue
            entries.append({
                "kind": "historical", "src_start": event.source_page_start, "src_end": event.source_page_end,
                "event": {"id": event.id, "title": event.title, "event_date": event.event_date,
                          "end_date": event.end_date, "venue": event.venue,
                          "participants": event.participants, "attended": "", "registered": ""},
            })
        else:
            entries.append({"kind": "new", "event": build_event_payload(event, s, profile)})
    return entries


def _file_response(path, filename, media_type):
    return FileResponse(path, filename=filename, media_type=media_type,
                        background=BackgroundTask(lambda: Path(path).unlink(missing_ok=True)))


PDF_TYPE = "application/pdf"
DOCX_TYPE = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"


@app.get("/api/events/{eid}/readiness")
def event_readiness(eid: int, s: Session = Depends(db), u=Depends(current_user)):
    event = visible_event(s, u, eid)
    if event.historical:
        return {"ready": True, "issues": [], "pages": (event.source_page_end or 0) - (event.source_page_start or 0) + 1}
    return readiness_report(build_event_payload(event, s, profile_map(s)), s, event)


@app.get("/api/events/{eid}/export/{kind}")
def export_single_event(eid: int, kind: str, s: Session = Depends(db), u=Depends(current_user)):
    """Single-event report (also used as the on-screen preview before approval)."""
    if kind not in ("pdf", "docx"):
        raise HTTPException(status_code=400, detail="Choose pdf or docx")
    event = visible_event(s, u, eid)
    if event.historical:
        raise HTTPException(status_code=400, detail="Historical events are exported through the combined report.")
    ctx = club_context(s)
    payload = build_event_payload(event, s, profile_map(s))
    exports = UPLOAD_DIR / "exports"
    exports.mkdir(exist_ok=True)
    pages = report_engine.count_event_pages(payload, ctx)
    out = exports / f"{uuid.uuid4().hex}.{kind}"
    if kind == "pdf":
        data, _ = report_engine.render_event(payload, ctx, 1, pages)
        out.write_bytes(data)
        return _file_response(out, f"event-report-{event.id}.pdf", PDF_TYPE)
    layout = {"total": pages, "index_pages": 0, "rows": [],
              "entries": [{"kind": "new", "title": event.title, "start": 1, "end": pages,
                           "pages": pages, "event": payload}]}
    docx_engine.build_docx(layout, ctx, None, out)
    return _file_response(out, f"event-report-{event.id}.docx", DOCX_TYPE)


@app.get("/api/export/{kind}")
def export(kind: str, s: Session = Depends(db), u=Depends(require("admin"))):
    if kind not in ["pdf", "docx"]:
        raise HTTPException(status_code=400, detail="Choose pdf or docx")
    master_row = s.query(Profile).filter_by(key="master_pdf").first()
    master_path = (UPLOAD_DIR / master_row.value) if master_row and master_row.value else None
    master_ok = bool(master_path and master_path.is_file())

    if kind == "pdf":
        if not master_row:
            raise HTTPException(status_code=400, detail="Upload the original master PDF first.")
        if not master_ok:
            raise HTTPException(status_code=400, detail="The original master PDF file is missing.")
        try:
            if len(PdfReader(str(master_path)).pages) < 49:
                raise ValueError
        except Exception:
            raise HTTPException(status_code=400, detail="Could not read the original master PDF.")
        historical = s.query(Event).filter_by(historical=True, deleted=False, status="approved").count()
        if historical != len(HISTORICAL_DEFINITIONS):
            raise HTTPException(status_code=400, detail=(
                "The eight historical event records have not been imported. "
                "Re-upload the 49-page master PDF from Club settings."))

    ctx = club_context(s)
    entries = export_entries(s, master_ok)
    if not entries:
        raise HTTPException(status_code=400, detail="There are no approved events to export.")
    exports = UPLOAD_DIR / "exports"
    exports.mkdir(exist_ok=True)
    pdf_out = exports / f"{uuid.uuid4().hex}.pdf"
    layout = assembly.build_combined(entries, master_path if master_ok else None, ctx, pdf_out)
    if kind == "pdf":
        return _file_response(pdf_out, "chronicle-report.pdf", PDF_TYPE)
    docx_out = exports / f"{uuid.uuid4().hex}.docx"
    try:
        docx_engine.build_docx(layout, ctx, pdf_out, docx_out)
    finally:
        pdf_out.unlink(missing_ok=True)
    return _file_response(docx_out, "chronicle-report.docx", DOCX_TYPE)


# ============================================================
# FRONTEND HOSTING
# ============================================================

frontend = Path(
    os.getenv(
        "FRONTEND_DIST",
        "../frontend/dist",
    )
)

if frontend.exists():
    app.mount(
        "/",
        StaticFiles(
            directory=str(frontend),
            html=True,
        ),
        name="frontend",
    )
