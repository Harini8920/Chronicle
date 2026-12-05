import os, shutil, uuid
from datetime import datetime, timedelta
from pathlib import Path
from typing import Optional
from fastapi import FastAPI, Depends, HTTPException, UploadFile, File, Form
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.security import OAuth2PasswordBearer
from jose import jwt, JWTError
from passlib.context import CryptContext
from pydantic import BaseModel, EmailStr
from sqlalchemy import create_engine, Column, Integer, String, Text, DateTime, Boolean
from sqlalchemy.orm import declarative_base, sessionmaker, Session
from reportlab.lib.pagesizes import A4
from reportlab.pdfgen import canvas
from docx import Document
from fastapi.staticfiles import StaticFiles

SECRET = os.getenv("JWT_SECRET", "dev-only-change-me")
ALGORITHM = "HS256"
DATABASE_URL = os.getenv("DATABASE_URL", "sqlite:///./data/chronicle.db")
UPLOAD_DIR = Path(os.getenv("UPLOAD_DIR", "./uploads"))
UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
if DATABASE_URL.startswith("sqlite"):
    Path("./data").mkdir(exist_ok=True)
engine = create_engine(DATABASE_URL, connect_args={"check_same_thread": False} if DATABASE_URL.startswith("sqlite") else {})
SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False)
Base = declarative_base()
pwd = CryptContext(schemes=["bcrypt"], deprecated="auto")
oauth = OAuth2PasswordBearer(tokenUrl="/api/login")

class User(Base):
    __tablename__="users"
    id=Column(Integer, primary_key=True)
    name=Column(String(120), nullable=False)
    email=Column(String(200), unique=True, nullable=False)
    password=Column(String(255), nullable=False)
    role=Column(String(20), default="viewer")
    active=Column(Boolean, default=True)

class Event(Base):
    __tablename__="events"
    id=Column(Integer, primary_key=True)
    title=Column(String(250), nullable=False)
    event_date=Column(String(40), default="")
    start_time=Column(String(80), default="")
    venue=Column(String(200), default="")
    description=Column(Text, default="")
    objective=Column(Text, default="")
    activities=Column(Text, default="")
    outcomes=Column(Text, default="")
    participants=Column(String(80), default="")
    resource_persons=Column(Text, default="")
    highlights=Column(Text, default="")
    status=Column(String(30), default="draft")
    created_by=Column(Integer, nullable=False)
    deleted=Column(Boolean, default=False)
    created_at=Column(DateTime, default=datetime.utcnow)
    updated_at=Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

class Profile(Base):
    __tablename__="profile"
    id=Column(Integer, primary_key=True)
    key=Column(String(100), unique=True, nullable=False)
    value=Column(Text, default="")

class Asset(Base):
    __tablename__="assets"
    id=Column(Integer, primary_key=True)
    filename=Column(String(255), nullable=False)
    stored_name=Column(String(255), nullable=False)
    kind=Column(String(40), default="event")
    event_id=Column(Integer, nullable=True)

Base.metadata.create_all(engine)
app=FastAPI(title="CHRONICLE API", version="1.0.0")
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_credentials=True, allow_methods=["*"], allow_headers=["*"])

def db():
    s=SessionLocal()
    try: yield s
    finally: s.close()

def token_for(user):
    return jwt.encode({"sub":str(user.id),"exp":datetime.utcnow()+timedelta(hours=12)}, SECRET, algorithm=ALGORITHM)

def current_user(token=Depends(oauth), s:Session=Depends(db)):
    try: uid=int(jwt.decode(token, SECRET, algorithms=[ALGORITHM])["sub"])
    except Exception: raise HTTPException(401,"Invalid or expired session")
    u=s.get(User,uid)
    if not u or not u.active: raise HTTPException(401,"Account unavailable")
    return u

def require(*roles):
    def check(u=Depends(current_user)):
        if u.role not in roles: raise HTTPException(403,"You do not have permission for this action")
        return u
    return check

def user_json(u): return {"id":u.id,"name":u.name,"email":u.email,"role":u.role}
def event_json(e): return {k:getattr(e,k) for k in ["id","title","event_date","start_time","venue","description","objective","activities","outcomes","participants","resource_persons","highlights","status","created_by","deleted","created_at","updated_at"]}

@app.on_event("startup")
def seed_admin():
    s=SessionLocal()
    email=os.getenv("ADMIN_EMAIL","admin@chronicle.local")
    if not s.query(User).filter_by(email=email).first():
        s.add(User(name="Chronicle Admin",email=email,password=pwd.hash(os.getenv("ADMIN_PASSWORD","ChangeMe123!")),role="admin"))
        s.commit()
    s.close()

@app.get("/api/health")
def health(): return {"ok":True,"app":"CHRONICLE"}

@app.post("/api/login")
def login(payload:dict,s:Session=Depends(db)):
    u=s.query(User).filter_by(email=payload.get("email","").lower(),active=True).first()
    if not u or not pwd.verify(payload.get("password",""),u.password): raise HTTPException(401,"Email or password is incorrect")
    return {"access_token":token_for(u),"user":user_json(u)}

@app.get("/api/me")
def me(u=Depends(current_user)): return user_json(u)

@app.get("/api/users")
def users(s:Session=Depends(db),u=Depends(require("admin"))):
    return [user_json(x) for x in s.query(User).order_by(User.name).all()]

@app.post("/api/users")
def create_user(p:dict,s:Session=Depends(db),u=Depends(require("admin"))):
    email=p.get("email","").lower()
    if s.query(User).filter_by(email=email).first(): raise HTTPException(409,"Email already exists")
    if p.get("role") not in ["editor","viewer","admin"]: raise HTTPException(400,"Invalid role")
    x=User(name=p["name"],email=email,password=pwd.hash(p["password"]),role=p["role"])
    s.add(x); s.commit(); s.refresh(x); return user_json(x)

@app.get("/api/events")
def events(include_deleted:bool=False,s:Session=Depends(db),u=Depends(current_user)):
    q=s.query(Event)
    if not include_deleted: q=q.filter_by(deleted=False)
    if u.role=="viewer": q=q.filter_by(status="approved",deleted=False)
    return [event_json(x) for x in q.order_by(Event.event_date.desc(),Event.id.desc()).all()]

@app.post("/api/events")
def create_event(p:dict,s:Session=Depends(db),u=Depends(require("admin","editor"))):
    x=Event(**{k:p.get(k,"") for k in ["title","event_date","start_time","venue","description","objective","activities","outcomes","participants","resource_persons","highlights"]},created_by=u.id)
    s.add(x); s.commit(); s.refresh(x); return event_json(x)

@app.put("/api/events/{eid}")
def update_event(eid:int,p:dict,s:Session=Depends(db),u=Depends(require("admin","editor"))):
    x=s.get(Event,eid)
    if not x or x.deleted: raise HTTPException(404,"Event not found")
    if u.role!="admin" and x.created_by!=u.id: raise HTTPException(403,"Editors can edit their own events")
    if x.status=="approved" and u.role!="admin": raise HTTPException(403,"Approved events require admin changes")
    for k in ["title","event_date","start_time","venue","description","objective","activities","outcomes","participants","resource_persons","highlights"]:
        if k in p: setattr(x,k,p[k])
    x.status="draft"; s.commit(); s.refresh(x); return event_json(x)

@app.post("/api/events/{eid}/submit")
def submit(eid:int,s:Session=Depends(db),u=Depends(require("admin","editor"))):
    x=s.get(Event,eid)
    if not x or x.deleted: raise HTTPException(404,"Event not found")
    if u.role!="admin" and x.created_by!=u.id: raise HTTPException(403,"Not your event")
    x.status="pending"; s.commit(); return event_json(x)

@app.post("/api/events/{eid}/approve")
def approve(eid:int,decision:dict,s:Session=Depends(db),u=Depends(require("admin"))):
    x=s.get(Event,eid)
    if not x or x.deleted: raise HTTPException(404,"Event not found")
    x.status="approved" if decision.get("approved") else "rejected"
    s.commit(); return event_json(x)

@app.delete("/api/events/{eid}")
def delete_event(eid:int,s:Session=Depends(db),u=Depends(require("admin"))):
    x=s.get(Event,eid)
    if not x: raise HTTPException(404,"Event not found")
    x.deleted=True; s.commit(); return {"ok":True,"message":"Moved to Recently Deleted"}

@app.post("/api/events/{eid}/restore")
def restore_event(eid:int,s:Session=Depends(db),u=Depends(require("admin"))):
    x=s.get(Event,eid)
    if not x: raise HTTPException(404,"Event not found")
    x.deleted=False; s.commit(); return event_json(x)

@app.get("/api/profile")
def get_profile(s:Session=Depends(db),u=Depends(current_user)):
    return {x.key:x.value for x in s.query(Profile).all()}

@app.put("/api/profile")
def put_profile(p:dict,s:Session=Depends(db),u=Depends(require("admin"))):
    for key,value in p.items():
        row=s.query(Profile).filter_by(key=key).first()
        if not row: row=Profile(key=key); s.add(row)
        row.value=str(value)
    s.commit(); return {"ok":True}

@app.post("/api/upload")
async def upload(file:UploadFile=File(...),kind:str=Form("event"),event_id:Optional[int]=Form(None),s:Session=Depends(db),u=Depends(require("admin","editor"))):
    ext=Path(file.filename).suffix.lower()
    if ext not in [".pdf",".png",".jpg",".jpeg",".webp",".docx"]: raise HTTPException(400,"Unsupported file type")
    stored=f"{uuid.uuid4().hex}{ext}"
    with (UPLOAD_DIR/stored).open("wb") as out: shutil.copyfileobj(file.file,out)
    a=Asset(filename=file.filename,stored_name=stored,kind=kind,event_id=event_id); s.add(a); s.commit()
    return {"id":a.id,"filename":a.filename,"url":f"/api/assets/{a.id}"}

@app.get("/api/assets/{aid}")
def asset(aid:int,s:Session=Depends(db),u=Depends(current_user)):
    a=s.get(Asset,aid)
    if not a: raise HTTPException(404,"File not found")
    return FileResponse(UPLOAD_DIR/a.stored_name,filename=a.filename)

@app.post("/api/master-pdf")
async def master_pdf(file:UploadFile=File(...),s:Session=Depends(db),u=Depends(require("admin"))):
    if not file.filename.lower().endswith(".pdf"): raise HTTPException(400,"Upload a PDF")
    stored="master-source.pdf"
    with (UPLOAD_DIR/stored).open("wb") as out: shutil.copyfileobj(file.file,out)
    row=s.query(Profile).filter_by(key="master_pdf").first()
    if not row: row=Profile(key="master_pdf"); s.add(row)
    row.value=stored; s.commit()
    return {"ok":True,"filename":file.filename,"message":"Original master PDF stored separately and left untouched."}

@app.get("/api/export/{kind}")
def export(kind:str,s:Session=Depends(db),u=Depends(require("admin"))):
    if kind not in ["pdf","docx"]: raise HTTPException(400,"Choose pdf or docx")
    events=s.query(Event).filter_by(deleted=False,status="approved").order_by(Event.event_date.desc(),Event.id.desc()).all()
    out=UPLOAD_DIR/f"chronicle-report.{kind}"
    profile={x.key:x.value for x in s.query(Profile).all()}
    if kind=="pdf":
        c=canvas.Canvas(str(out),pagesize=A4); w,h=A4
        c.setFont("Helvetica-Bold",24); c.drawString(55,h-75,"CHRONICLE")
        c.setFont("Helvetica",11); c.drawString(55,h-98,"AR/VR CLUB — EVENT REPORT")
        c.setFont("Helvetica-Bold",16); c.drawString(55,h-145,"Contents")
        y=h-180
        for i,e in enumerate(events,1):
            c.setFont("Helvetica",10); c.drawString(55,y,f"{i}. {e.title}  |  {e.event_date}")
            y-=20
            if y<70: c.showPage(); y=h-70
        for e in events:
            c.showPage(); y=h-65
            c.setFont("Helvetica-Bold",20); c.drawString(55,y,e.title[:65]); y-=35
            c.setFont("Helvetica",10)
            for label,value in [("Date",e.event_date),("Time",e.start_time),("Venue",e.venue),("Participants",e.participants),("Resource persons",e.resource_persons),("Overview",e.description),("Objective",e.objective),("Activities",e.activities),("Outcomes",e.outcomes),("Highlights",e.highlights)]:
                if value:
                    c.setFont("Helvetica-Bold",10); c.drawString(55,y,label); y-=14
                    c.setFont("Helvetica",9)
                    for line in str(value).splitlines():
                        c.drawString(65,y,line[:105]); y-=12
                        if y<55: c.showPage(); y=h-60
                    y-=8
        c.save()
    else:
        d=Document(); d.add_heading("CHRONICLE",0); d.add_paragraph("AR/VR CLUB — EVENT REPORT")
        d.add_heading("Contents",1)
        for i,e in enumerate(events,1): d.add_paragraph(f"{i}. {e.title} — {e.event_date}")
        for e in events:
            d.add_page_break(); d.add_heading(e.title,0)
            for label,value in [("Date",e.event_date),("Time",e.start_time),("Venue",e.venue),("Participants",e.participants),("Resource persons",e.resource_persons),("Overview",e.description),("Objective",e.objective),("Activities",e.activities),("Outcomes",e.outcomes),("Highlights",e.highlights)]:
                if value: d.add_heading(label,2); d.add_paragraph(value)
        d.save(out)
    return FileResponse(out,filename=out.name)

# Serve the built frontend from the same Render web service.
frontend = Path(os.getenv("FRONTEND_DIST", "../frontend/dist"))
if frontend.exists():
    app.mount("/", StaticFiles(directory=str(frontend), html=True), name="frontend")
