
import os
import io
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
    fields = [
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
    ]

    if not p.get("title"):
        raise HTTPException(
            status_code=400,
            detail="Event title is required",
        )

    event = Event(
        **{key: p.get(key, "") for key in fields},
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

    fields = [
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
    ]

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

        row.value = str(value)

    s.commit()

    return {"ok": True}


# ============================================================
# FILE UPLOADS
# ============================================================

@app.post("/api/upload")
async def upload(
    file: UploadFile = File(...),
    kind: str = Form("gallery"),
    event_id: Optional[int] = Form(None),
    caption: str = Form(""),
    s: Session = Depends(db),
    u=Depends(require("admin", "editor")),
):
    extension = Path(file.filename or "").suffix.lower()
    allowed = [".pdf", ".png", ".jpg", ".jpeg", ".webp", ".docx"]
    if extension not in allowed:
        raise HTTPException(status_code=400, detail="Unsupported file type")

    allowed_kinds = ["poster", "resource_person", "gallery", "document", "event"]
    if kind not in allowed_kinds:
        raise HTTPException(status_code=400, detail="Invalid upload category")
    if kind in ["poster", "resource_person", "gallery", "event"] and extension not in [".png", ".jpg", ".jpeg", ".webp"]:
        raise HTTPException(status_code=400, detail="This category accepts image files only")

    if event_id is not None:
        event = s.get(Event, event_id)
        if not event or event.deleted:
            raise HTTPException(status_code=404, detail="Event not found")
        if u.role != "admin" and event.created_by != u.id:
            raise HTTPException(status_code=403, detail="You cannot upload to this event")
        if event.status == "approved" and u.role != "admin":
            raise HTTPException(status_code=403, detail="Approved events require admin changes")

    stored_name = f"{uuid.uuid4().hex}{extension}"
    destination = UPLOAD_DIR / stored_name
    try:
        with destination.open("wb") as output:
            shutil.copyfileobj(file.file, output)
    finally:
        await file.close()

    asset = Asset(
        filename=file.filename or stored_name,
        stored_name=stored_name,
        kind=kind,
        event_id=event_id,
        caption=(caption or Path(file.filename or stored_name).stem)[:500],
    )
    try:
        s.add(asset)
        s.commit()
        s.refresh(asset)
    except Exception:
        s.rollback()
        if destination.exists():
            destination.unlink()
        raise

    return {
        "id": asset.id,
        "filename": asset.filename,
        "kind": asset.kind,
        "caption": asset.caption,
        "url": f"/api/assets/{asset.id}",
    }


@app.get("/api/events/{eid}/assets")
def event_assets(
    eid: int,
    s: Session = Depends(db),
    u=Depends(current_user),
):
    event = s.get(Event, eid)
    if not event or event.deleted:
        raise HTTPException(status_code=404, detail="Event not found")
    if u.role == "viewer" and event.status != "approved":
        raise HTTPException(status_code=403, detail="This event is not approved")
    if u.role == "editor" and event.created_by != u.id and event.status != "approved":
        raise HTTPException(status_code=403, detail="You cannot access this event")
    return [{
        "id": item.id,
        "filename": item.filename,
        "kind": item.kind,
        "caption": item.caption or "",
        "url": f"/api/assets/{item.id}",
    } for item in s.query(Asset).filter_by(event_id=eid).order_by(Asset.id.asc()).all()]


@app.delete("/api/assets/{aid}")
def delete_asset(
    aid: int,
    s: Session = Depends(db),
    u=Depends(require("admin", "editor")),
):
    item = s.get(Asset, aid)
    if not item:
        raise HTTPException(status_code=404, detail="File not found")
    if item.event_id is not None:
        event = s.get(Event, item.event_id)
        if not event or event.deleted:
            raise HTTPException(status_code=404, detail="Event not found")
        if u.role != "admin" and event.created_by != u.id:
            raise HTTPException(status_code=403, detail="You cannot remove this file")
        if event.status == "approved" and u.role != "admin":
            raise HTTPException(status_code=403, detail="Approved event files require admin changes")
    stored_name = item.stored_name
    s.delete(item)
    s.commit()
    if stored_name and Path(stored_name).name == stored_name:
        path = UPLOAD_DIR / stored_name
        try:
            if path.is_file():
                path.unlink()
        except OSError:
            pass
    return {"ok": True, "message": "Attachment removed"}


@app.get("/api/assets/{aid}")
def asset(
    aid: int,
    s: Session = Depends(db),
    u=Depends(current_user),
):
    item = s.get(Asset, aid)

    if not item:
        raise HTTPException(
            status_code=404,
            detail="File not found",
        )

    path = UPLOAD_DIR / item.stored_name

    if not path.is_file():
        raise HTTPException(
            status_code=404,
            detail="Stored file is missing",
        )

    if item.event_id is not None:
        event = s.get(Event, item.event_id)

        if not event or event.deleted:
            raise HTTPException(
                status_code=404,
                detail="Event not found",
            )

        if u.role == "viewer" and event.status != "approved":
            raise HTTPException(
                status_code=403,
                detail="This event is not approved",
            )

        if (
            u.role == "editor"
            and event.created_by != u.id
            and event.status != "approved"
        ):
            raise HTTPException(
                status_code=403,
                detail="You cannot access this file",
            )

    return FileResponse(
        path,
        filename=item.filename,
    )


# ============================================================
# ORIGINAL MASTER PDF
# ============================================================

@app.post("/api/master-pdf")
async def master_pdf(
    file: UploadFile = File(...),
    s: Session = Depends(db),
    u=Depends(require("admin")),
):
    if not (file.filename or "").lower().endswith(".pdf"):
        raise HTTPException(
            status_code=400,
            detail="Upload a PDF",
        )

    content = await file.read()

    try:
        reader = PdfReader(io.BytesIO(content))

        if len(reader.pages) < 49:
            raise ValueError(
                "The source report must contain at least 49 pages."
            )

    except Exception as exc:
        raise HTTPException(
            status_code=400,
            detail=f"The uploaded PDF is invalid or incomplete: {exc}",
        )

    historical_definitions = [
        ("Reality Rush 2.O", 2, 6),
        ("Recreation of Human Memory using Virtual Reality", 7, 11),
        ("Game Design & Development", 12, 16),
        ("AI Youth Skills Job Readiness Program", 17, 21),
        ("MywebAR", 22, 26),
        ("DIGITwinTHON 2026", 27, 39),
        ("WebARX", 40, 44),
        ("StyleLens", 45, 49),
    ]

    stored_name = "master-source.pdf"
    destination = UPLOAD_DIR / stored_name
    temporary_destination = UPLOAD_DIR / f"{uuid.uuid4().hex}.pdf"
    temporary_destination.write_bytes(content)

    imported_count = 0
    updated_count = 0

    try:
        for title, page_start, page_end in historical_definitions:
            event = (
                s.query(Event)
                .filter(
                    Event.historical.is_(True),
                    Event.title == title,
                )
                .first()
            )

            if event:
                event.source_page_start = page_start
                event.source_page_end = page_end
                event.deleted = False
                updated_count += 1

            else:
                s.add(Event(
                    title=title,
                    description=(
                        "Historical event imported from the original "
                        "AR/VR Club master report. The original report pages "
                        "are preserved and referenced during PDF export."
                    ),
                    status="approved",
                    created_by=u.id,
                    deleted=False,
                    historical=True,
                    source_page_start=page_start,
                    source_page_end=page_end,
                ))

                imported_count += 1

        profile_row = (
            s.query(Profile)
            .filter_by(key="master_pdf")
            .first()
        )

        if not profile_row:
            profile_row = Profile(key="master_pdf")
            s.add(profile_row)

        profile_row.value = stored_name

        import_marker = (
            s.query(Profile)
            .filter_by(key="master_pdf_imported_at")
            .first()
        )

        if not import_marker:
            import_marker = Profile(key="master_pdf_imported_at")
            s.add(import_marker)

        import_marker.value = datetime.utcnow().isoformat()

        s.commit()
        temporary_destination.replace(destination)

    except Exception:
        s.rollback()

        if temporary_destination.exists():
            temporary_destination.unlink()

        raise HTTPException(
            status_code=500,
            detail="Historical event import failed. The previous master PDF was kept.",
        )

    return {
        "ok": True,
        "filename": file.filename,
        "pages": len(reader.pages),
        "imported": imported_count,
        "updated": updated_count,
        "total_historical_events": len(historical_definitions),
        "message": (
            f"Master PDF stored. {imported_count} historical events imported "
            f"and {updated_count} existing historical records updated. "
            "Refresh the Events page to see them."
        ),
    }


# ============================================================
# PDF PAGE NUMBERING
# ============================================================

def add_page_number(pdf_canvas, document):
    pdf_canvas.saveState()
    pdf_canvas.setFont("Helvetica", 8)
    pdf_canvas.setFillColor(colors.grey)

    pdf_canvas.drawCentredString(
        A4[0] / 2,
        25,
        str(document.page),
    )

    pdf_canvas.restoreState()


# ============================================================
# EVENT PDF GENERATION
# ============================================================

def _image_stream(path):
    """Return a normalized JPEG stream so PNG/JPEG/WEBP work consistently."""
    with PILImage.open(path) as source:
        image = source.convert("RGB")
        stream = io.BytesIO()
        image.save(stream, format="JPEG", quality=90)
        stream.seek(0)
        return stream


def _asset_image(asset, max_width, max_height):
    path = UPLOAD_DIR / asset.stored_name
    if not path.is_file() or path.suffix.lower() not in [".png", ".jpg", ".jpeg", ".webp"]:
        return None
    try:
        stream = _image_stream(path)
        reader = ImageReader(stream)
        width, height = reader.getSize()
        scale = min(max_width / width, max_height / height)
        image = ReportImage(stream, width=width * scale, height=height * scale)
        image.hAlign = "CENTER"
        return image
    except Exception:
        return None


def make_event_pdf(event, assets, session):
    buffer = io.BytesIO()
    styles = getSampleStyleSheet()
    navy = colors.HexColor("#142B4A")
    blue = colors.HexColor("#2864D7")
    pale = colors.HexColor("#EEF4FC")
    title_style = ParagraphStyle("ChronicleEventTitle", parent=styles["Title"], fontName="Helvetica-Bold", fontSize=25, leading=31, textColor=navy, alignment=1, spaceAfter=15)
    section_style = ParagraphStyle("ChronicleSection", parent=styles["Heading2"], fontName="Helvetica-Bold", fontSize=15, leading=19, textColor=navy, spaceBefore=12, spaceAfter=8)
    body_style = ParagraphStyle("ChronicleBody", parent=styles["BodyText"], fontName="Helvetica", fontSize=9.5, leading=14, textColor=colors.HexColor("#27364A"), spaceAfter=8)
    small_style = ParagraphStyle("ChronicleSmall", parent=body_style, fontSize=8, leading=11, alignment=1)
    kicker_style = ParagraphStyle("ChronicleKicker", parent=body_style, fontName="Helvetica-Bold", fontSize=9, leading=12, textColor=blue, alignment=1, spaceAfter=8)

    profile = {row.key: row.value for row in session.query(Profile).all()}
    institution = profile.get("institution", "PRAGATI UNIVERSITY")
    department = profile.get("department", "Department of Computer Science Engineering")
    club = profile.get("club_name", "AR/VR CLUB")
    footer_label = f"{institution.upper()}  |  {club.upper()} • EVENT REPORT"

    def page_chrome(canvas, doc):
        canvas.saveState()
        page_w, page_h = A4
        canvas.setStrokeColor(colors.HexColor("#D9E2EF"))
        canvas.setLineWidth(0.7)
        canvas.line(42, page_h - 34, page_w - 42, page_h - 34)
        canvas.setFont("Helvetica-Bold", 8)
        canvas.setFillColor(navy)
        canvas.drawString(44, page_h - 27, club.upper())
        canvas.setFont("Helvetica", 8)
        canvas.setFillColor(colors.HexColor("#64748B"))
        canvas.drawRightString(page_w - 44, page_h - 27, f"{doc.page:02d}")
        canvas.line(42, 35, page_w - 42, 35)
        canvas.setFont("Helvetica-Bold", 6.8)
        canvas.drawString(44, 23, institution.upper())
        canvas.setFont("Helvetica", 6.8)
        canvas.drawRightString(page_w - 44, 23, f"{club.upper()} • MONTHLY ACTIVITY REPORT")
        canvas.restoreState()

    document = SimpleDocTemplate(buffer, pagesize=A4, rightMargin=48, leftMargin=48, topMargin=58, bottomMargin=52, title=event.title, author=f"{institution} — {club}")
    story = [
        Spacer(1, 24),
        Paragraph(escape(institution.upper()), kicker_style),
        Paragraph(escape(department), ParagraphStyle("dept", parent=small_style, fontSize=9)),
        Paragraph(escape(club.upper()), kicker_style),
        Spacer(1, 22),
        Paragraph(escape(event.title or "Untitled Event"), title_style),
        Paragraph("EVENT REPORT", kicker_style),
    ]

    detail_rows = []
    for label, value in [("DATE", event.event_date), ("TIME", event.start_time), ("VENUE", event.venue), ("PARTICIPANTS", event.participants)]:
        if value:
            detail_rows.append([Paragraph(f"<b>{label}</b>", body_style), Paragraph(escape(str(value)), body_style)])
    if detail_rows:
        details = Table(detail_rows, colWidths=[1.35 * inch, 4.7 * inch], hAlign="CENTER")
        details.setStyle(TableStyle([("BACKGROUND", (0, 0), (0, -1), pale), ("BOX", (0, 0), (-1, -1), 0.6, colors.HexColor("#D8E2F0")), ("INNERGRID", (0, 0), (-1, -1), 0.35, colors.HexColor("#D8E2F0")), ("VALIGN", (0, 0), (-1, -1), "TOP"), ("LEFTPADDING", (0, 0), (-1, -1), 9), ("RIGHTPADDING", (0, 0), (-1, -1), 9), ("TOPPADDING", (0, 0), (-1, -1), 7), ("BOTTOMPADDING", (0, 0), (-1, -1), 7)]))
        story.extend([Spacer(1, 12), details])

    def add_text_section(label, value):
        if value and str(value).strip():
            story.append(Paragraph(escape(label.upper()), section_style))
            story.append(Paragraph(escape(str(value)).replace("\n", "<br/>"), body_style))

    add_text_section("Event Overview", event.description)
    add_text_section("Objectives", event.objective)
    add_text_section("Activities and Proceedings", event.activities)
    add_text_section("Outcomes", event.outcomes)
    add_text_section("Highlights", event.highlights)
    if event.resource_persons:
        add_text_section("Resource Persons", event.resource_persons)

    posters = [a for a in assets if a.event_id == event.id and a.kind == "poster"]
    resources = [a for a in assets if a.event_id == event.id and a.kind == "resource_person"]
    gallery = [a for a in assets if a.event_id == event.id and a.kind in ["gallery", "event"]]
    other_images = [a for a in assets if a.event_id == event.id and a.kind not in ["poster", "resource_person", "gallery", "event", "document"]]
    gallery.extend(other_images)

    if posters:
        story.extend([PageBreak(), Paragraph("EVENT POSTER", section_style)])
        for asset in posters:
            image = _asset_image(asset, 6.0 * inch, 7.0 * inch)
            if image:
                story.extend([image, Spacer(1, 12)])
                if asset.caption:
                    story.append(Paragraph(escape(asset.caption), small_style))

    if resources:
        story.extend([PageBreak(), Paragraph("RESOURCE PERSONS", section_style)])
        resource_cells = []
        for asset in resources:
            image = _asset_image(asset, 2.5 * inch, 3.2 * inch)
            if image:
                caption = Paragraph(escape(asset.caption or asset.filename), small_style)
                resource_cells.append([image, caption])
        for offset in range(0, len(resource_cells), 2):
            pair = resource_cells[offset:offset + 2]
            while len(pair) < 2:
                pair.append("")
            table = Table([[pair[0], pair[1]]], colWidths=[3.0 * inch, 3.0 * inch])
            table.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "TOP"), ("ALIGN", (0, 0), (-1, -1), "CENTER"), ("LEFTPADDING", (0, 0), (-1, -1), 8), ("RIGHTPADDING", (0, 0), (-1, -1), 8), ("TOPPADDING", (0, 0), (-1, -1), 8)]))
            story.append(table)
            story.append(Spacer(1, 12))

    if gallery:
        story.extend([PageBreak(), Paragraph("PHOTO GALLERY", section_style)])
        gallery_cells = []
        for asset in gallery:
            image = _asset_image(asset, 2.85 * inch, 2.05 * inch)
            if image:
                gallery_cells.append([image, Paragraph(escape(asset.caption or asset.filename), small_style)])
        for offset in range(0, len(gallery_cells), 4):
            batch = gallery_cells[offset:offset + 4]
            rows = []
            for row_start in range(0, len(batch), 2):
                pair = batch[row_start:row_start + 2]
                while len(pair) < 2:
                    pair.append("")
                rows.append(pair)
            table = Table(rows, colWidths=[3.0 * inch, 3.0 * inch], rowHeights=None)
            table.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "TOP"), ("ALIGN", (0, 0), (-1, -1), "CENTER"), ("LEFTPADDING", (0, 0), (-1, -1), 7), ("RIGHTPADDING", (0, 0), (-1, -1), 7), ("TOPPADDING", (0, 0), (-1, -1), 10), ("BOTTOMPADDING", (0, 0), (-1, -1), 12)]))
            story.append(table)
            if offset + 4 < len(gallery_cells):
                story.append(PageBreak())
                story.append(Paragraph("PHOTO GALLERY", section_style))

    document.build(story, onFirstPage=page_chrome, onLaterPages=page_chrome)
    buffer.seek(0)
    return buffer


# ============================================================
# INDEX PDF
# ============================================================

def make_index_pdf(rows, index_pages_guess):
    buffer = io.BytesIO()
    styles = getSampleStyleSheet()

    title_style = ParagraphStyle(
        "IndexTitle",
        parent=styles["Title"],
        fontSize=22,
        leading=27,
        alignment=1,
        spaceAfter=6,
    )

    subtitle_style = ParagraphStyle(
        "IndexSubtitle",
        parent=styles["Normal"],
        fontSize=10,
        alignment=1,
        spaceAfter=24,
    )

    event_style = ParagraphStyle(
        "IndexEvent",
        parent=styles["BodyText"],
        fontSize=8.5,
        leading=12,
    )

    document = SimpleDocTemplate(
        buffer,
        pagesize=A4,
        rightMargin=45,
        leftMargin=45,
        topMargin=45,
        bottomMargin=45,
        title="CHRONICLE Contents",
    )

    story = [
        Paragraph("CHRONICLE", title_style),
        Paragraph(
            "AR/VR CLUB — EVENT REPORT",
            subtitle_style,
        ),
        Paragraph("CONTENTS", styles["Heading2"]),
        Spacer(1, 12),
    ]

    table_data = [
        ["S.No.", "Event", "Page Range"]
    ]

    for number, item in enumerate(rows, 1):
        page_range = (
            str(item["start"])
            if item["start"] == item["end"]
            else f'{item["start"]}–{item["end"]}'
        )

        table_data.append([
            str(number),
            Paragraph(
                escape(item["title"]),
                event_style,
            ),
            page_range,
        ])

    table = Table(
        table_data,
        colWidths=[
            0.55 * inch,
            4.65 * inch,
            1.05 * inch,
        ],
        repeatRows=1,
    )

    table.setStyle(
        TableStyle([
            ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#34495E")),
            ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
            ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
            ("FONTSIZE", (0, 0), (-1, 0), 9),
            ("FONTSIZE", (0, 1), (-1, -1), 8.5),
            ("GRID", (0, 0), (-1, -1), 0.4, colors.lightgrey),
            ("VALIGN", (0, 0), (-1, -1), "TOP"),
            ("LEFTPADDING", (0, 0), (-1, -1), 7),
            ("RIGHTPADDING", (0, 0), (-1, -1), 7),
            ("TOPPADDING", (0, 0), (-1, -1), 8),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 8),
            ("ALIGN", (0, 0), (0, -1), "CENTER"),
            ("ALIGN", (2, 0), (2, -1), "CENTER"),
        ])
    )

    story.append(table)

    document.build(
        story,
        onFirstPage=add_page_number,
        onLaterPages=add_page_number,
    )

    buffer.seek(0)
    return buffer


# ============================================================
# REPORT EXPORT
# ============================================================

@app.get("/api/export/{kind}")
def export(
    kind: str,
    s: Session = Depends(db),
    u=Depends(require("admin")),
):
    if kind not in ["pdf", "docx"]:
        raise HTTPException(
            status_code=400,
            detail="Choose pdf or docx",
        )

    events = (
        s.query(Event)
        .filter_by(
            deleted=False,
            status="approved",
        )
        .order_by(
            Event.event_date.desc(),
            Event.id.desc(),
        )
        .all()
    )

    output_path = UPLOAD_DIR / f"chronicle-report.{kind}"

    if kind == "pdf":
        master_row = (
            s.query(Profile)
            .filter_by(key="master_pdf")
            .first()
        )

        if not master_row:
            raise HTTPException(
                status_code=400,
                detail="Upload the original master PDF first.",
            )

        master_path = UPLOAD_DIR / master_row.value

        if not master_path.is_file():
            raise HTTPException(
                status_code=400,
                detail="The original master PDF file is missing.",
            )

        try:
            master_reader = PdfReader(str(master_path))

            if len(master_reader.pages) < 2:
                raise ValueError("Master PDF has no historical pages")

        except Exception:
            raise HTTPException(
                status_code=400,
                detail="Could not read the original master PDF.",
            )

        historical_records = (
            s.query(Event)
            .filter_by(
                historical=True,
                deleted=False,
                status="approved",
            )
            .order_by(Event.source_page_start.asc())
            .all()
        )

        historical_events = [
            (
                item.title,
                item.source_page_start,
                item.source_page_end,
            )
            for item in historical_records
            if item.source_page_start and item.source_page_end
        ]

        if len(historical_events) != 8:
            raise HTTPException(
                status_code=400,
                detail=(
                    "The eight historical event records have not been imported. "
                    "Re-upload the 49-page master PDF from Club settings."
                ),
            )

        assets = s.query(Asset).all()

        generated_reports = []
        new_event_rows = []
        new_event_page_count = 0

        for event in [
            item for item in events
            if not item.historical
        ]:
            event_assets = [
                asset
                for asset in assets
                if asset.event_id == event.id
            ]

            event_buffer = make_event_pdf(
                event,
                event_assets,
                s,
            )

            event_reader = PdfReader(event_buffer)
            page_count = len(event_reader.pages)

            if page_count == 0:
                continue

            new_event_rows.append({
                "title": event.title,
                "start": 0,
                "end": page_count - 1,
            })

            generated_reports.append(event_buffer)
            new_event_page_count += page_count

        index_page_count = 1

        for _ in range(5):
            rows = []
            current_page = index_page_count + 1

            for item in new_event_rows:
                page_count = item["end"] - item["start"] + 1

                rows.append({
                    "title": item["title"],
                    "start": current_page,
                    "end": current_page + page_count - 1,
                })

                current_page += page_count

            historical_shift = (
                index_page_count
                + new_event_page_count
                - 1
            )

            for title, start, end in historical_events:
                rows.append({
                    "title": title,
                    "start": start + historical_shift,
                    "end": end + historical_shift,
                })

            index_buffer = make_index_pdf(
                rows,
                index_page_count,
            )

            actual_index_pages = len(
                PdfReader(index_buffer).pages
            )

            if actual_index_pages == index_page_count:
                break

            index_page_count = actual_index_pages

        rows = []
        current_page = index_page_count + 1

        for item in new_event_rows:
            page_count = item["end"] - item["start"] + 1

            rows.append({
                "title": item["title"],
                "start": current_page,
                "end": current_page + page_count - 1,
            })

            current_page += page_count

        historical_shift = (
            index_page_count
            + new_event_page_count
            - 1
        )

        for title, start, end in historical_events:
            rows.append({
                "title": title,
                "start": start + historical_shift,
                "end": end + historical_shift,
            })

        index_buffer = make_index_pdf(
            rows,
            index_page_count,
        )

        index_reader = PdfReader(index_buffer)

        if len(index_reader.pages) != index_page_count:
            raise HTTPException(
                status_code=500,
                detail="The contents page changed size unexpectedly. Try again.",
            )

        writer = PdfWriter()

        for page in index_reader.pages:
            writer.add_page(page)

        for event_buffer in generated_reports:
            event_buffer.seek(0)
            event_reader = PdfReader(event_buffer)

            for page in event_reader.pages:
                writer.add_page(page)

        for page in master_reader.pages[1:]:
            writer.add_page(page)

        with output_path.open("wb") as output_file:
            writer.write(output_file)

        return FileResponse(
            output_path,
            filename=output_path.name,
            media_type="application/pdf",
        )

    # ========================================================
    # DOCX EXPORT
    # ========================================================

    document = Document()
    profile = {row.key: row.value for row in s.query(Profile).all()}
    institution = profile.get("institution", "PRAGATI UNIVERSITY")
    department = profile.get("department", "Department of Computer Science Engineering")
    club = profile.get("club_name", "AR/VR CLUB")

    section = document.sections[0]
    section.top_margin = Inches(0.72)
    section.bottom_margin = Inches(0.72)
    section.left_margin = Inches(0.78)
    section.right_margin = Inches(0.78)
    header = section.header.paragraphs[0]
    header.text = f"{institution.upper()}  |  {club.upper()}"
    header.alignment = WD_ALIGN_PARAGRAPH.LEFT
    for run in header.runs:
        run.bold = True
        run.font.size = Pt(8)
        run.font.color.rgb = RGBColor(20, 43, 74)
    footer = section.footer.paragraphs[0]
    footer.text = f"{institution.upper()}  •  {club.upper()} MONTHLY ACTIVITY REPORT"
    footer.alignment = WD_ALIGN_PARAGRAPH.CENTER
    for run in footer.runs:
        run.font.size = Pt(7)
        run.font.color.rgb = RGBColor(100, 116, 139)

    normal = document.styles["Normal"]
    normal.font.name = "Aptos"
    normal.font.size = Pt(10)
    normal.font.color.rgb = RGBColor(39, 54, 74)
    for style_name in ["Heading 1", "Heading 2"]:
        style = document.styles[style_name]
        style.font.name = "Aptos Display"
        style.font.color.rgb = RGBColor(20, 43, 74)

    title = document.add_paragraph()
    title.alignment = WD_ALIGN_PARAGRAPH.CENTER
    run = title.add_run(institution.upper())
    run.bold = True
    run.font.size = Pt(12)
    run.font.color.rgb = RGBColor(40, 100, 215)
    p = document.add_paragraph()
    p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    p.add_run(department).italic = True
    p = document.add_paragraph()
    p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    run = p.add_run(club.upper() + " — EVENT REPORTS")
    run.bold = True
    run.font.size = Pt(20)
    run.font.color.rgb = RGBColor(20, 43, 74)
    document.add_paragraph("Every event. Every achievement. One lasting record.").alignment = WD_ALIGN_PARAGRAPH.CENTER
    document.add_page_break()

    document.add_heading("CONTENTS", 1)
    contents = document.add_table(rows=1, cols=3)
    contents.alignment = WD_TABLE_ALIGNMENT.CENTER
    contents.style = "Light Shading Accent 1"
    for cell, value in zip(contents.rows[0].cells, ["S.No.", "Event", "Date"]):
        cell.text = value
    for number, event in enumerate(events, 1):
        cells = contents.add_row().cells
        cells[0].text = str(number)
        cells[1].text = event.title
        cells[2].text = event.event_date or "—"

    def add_docx_asset(asset, width=5.8):
        path = UPLOAD_DIR / asset.stored_name
        if not path.is_file():
            return
        try:
            stream = _image_stream(path)
            paragraph = document.add_paragraph()
            paragraph.alignment = WD_ALIGN_PARAGRAPH.CENTER
            paragraph.add_run().add_picture(stream, width=Inches(width))
            if asset.caption:
                caption = document.add_paragraph(asset.caption)
                caption.alignment = WD_ALIGN_PARAGRAPH.CENTER
                for r in caption.runs:
                    r.italic = True
                    r.font.size = Pt(8)
        except Exception:
            return

    for event in events:
        document.add_page_break()
        heading = document.add_heading(event.title, 0)
        heading.alignment = WD_ALIGN_PARAGRAPH.CENTER
        if event.historical:
            p = document.add_paragraph()
            p.add_run("Historical source record. ").bold = True
            p.add_run(f"Original report pages {event.source_page_start}–{event.source_page_end} are preserved unchanged in the PDF master report. This DOCX contains the available catalogue information; the original PDF page design is not converted into editable Word elements.")
            continue

        details = document.add_table(rows=0, cols=2)
        details.style = "Light Shading Accent 1"
        for label, value in [("Date", event.event_date), ("Time", event.start_time), ("Venue", event.venue), ("Participants", event.participants)]:
            if value:
                cells = details.add_row().cells
                cells[0].text = label
                cells[1].text = str(value)

        for label, value in [("Event Overview", event.description), ("Objectives", event.objective), ("Activities and Proceedings", event.activities), ("Outcomes", event.outcomes), ("Highlights", event.highlights), ("Resource Persons", event.resource_persons)]:
            if value and str(value).strip():
                document.add_heading(label, 2)
                document.add_paragraph(str(value))

        event_assets = s.query(Asset).filter_by(event_id=event.id).order_by(Asset.id.asc()).all()
        posters = [a for a in event_assets if a.kind == "poster"]
        resources = [a for a in event_assets if a.kind == "resource_person"]
        gallery = [a for a in event_assets if a.kind in ["gallery", "event"]]
        if posters:
            document.add_heading("Event Poster", 2)
            for asset in posters:
                add_docx_asset(asset, 5.8)
        if resources:
            document.add_heading("Resource Persons", 2)
            for asset in resources:
                add_docx_asset(asset, 2.8)
        if gallery:
            document.add_heading("Photo Gallery", 2)
            for index, asset in enumerate(gallery):
                add_docx_asset(asset, 5.6 if index % 2 == 0 else 4.8)

    document.save(output_path)

    return FileResponse(
        output_path,
        filename=output_path.name,
        media_type=(
            "application/vnd.openxmlformats-officedocument."
            "wordprocessingml.document"
        ),
    )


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
