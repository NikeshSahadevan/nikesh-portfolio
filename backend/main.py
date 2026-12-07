import os
import json
import time
import shutil
import base64
import hashlib
import secrets
import smtplib
from email.message import EmailMessage
from typing import List
from fastapi import FastAPI, Depends, HTTPException, Header, UploadFile, File, Form
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel
from sqlalchemy import text
from sqlalchemy.orm import Session
import models
from database import SessionLocal, engine

try:
    import fitz
except ImportError:
    fitz = None

models.Base.metadata.create_all(bind=engine)

app = FastAPI(title="Nikesh Portfolio API")

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
UPLOADS_ROOT = os.path.join(BASE_DIR, "uploads")
RESUME_UPLOAD_DIR = os.path.join(UPLOADS_ROOT, "resume")
os.makedirs(RESUME_UPLOAD_DIR, exist_ok=True)
app.mount("/uploads", StaticFiles(directory=UPLOADS_ROOT), name="uploads")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

ACTIVE_TOKENS = set()
OTP_STORE = {}  # {email: {"otp": "123456", "expires": timestamp, "attempts": 0}}

DEFAULT_SETTINGS = {
    "status_text": "Open to ERP & Full-Stack Opportunities",
    "first_name": "Nikesh",
    "last_name": "Sahadevan",
    "subtitle": "Odoo ERP Specialist • Full-Stack Python & React Developer",
    "bio": "Building scalable enterprise workflows, custom ERP integrations, and modern database-driven web applications with FastAPI, PostgreSQL, and React.",
    "github_url": "https://github.com/NikeshSahadevan",
    "linkedin_url": "",
    "whatsapp_number": "919633361830",
    "resume_url": None,
    "bg_color": "#090d16",
    "accent_color": "#38bdf8",
    "accent_secondary": "#818cf8",
    "skills_eyebrow": "Capabilities",
    "skills_heading": "Core Expertise & Tech Stack",
}

DEFAULT_SKILL_GROUPS = [
    {
        "title": "Odoo ERP & Business",
        "icon": "⚙",
        "skills": "Odoo 18 & 19 Implementation, Accounting & Invoicing, Inventory & POS, Sales & Purchase, Manufacturing (MRP), Tally-to-Odoo Migration, Excel MIS & Pivot Dashboards",
        "display_order": 1,
    },
    {
        "title": "Full-Stack & Automation",
        "icon": "</>",
        "skills": "Python & FastAPI, React & Vite, n8n Workflow Automation, AI & Telegram Bot Integration, REST APIs & Webhooks, Streamlit Apps, Custom Odoo Modules",
        "display_order": 2,
    },
    {
        "title": "Database, Cloud & Tools",
        "icon": "☁",
        "skills": "PostgreSQL & Neon Cloud, Git & GitHub, Vercel & Render Deployment, Linux & Windows Server, Postman API Testing, Uptime Monitoring",
        "display_order": 3,
    },
]

def hash_password(password: str) -> str:
    return hashlib.sha256(password.encode("utf-8")).hexdigest()

def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()

@app.on_event("startup")
def init_defaults():
    db = SessionLocal()
    try:
        db.execute(text("ALTER TABLE site_settings ADD COLUMN IF NOT EXISTS github_url VARCHAR;"))
        db.execute(text("ALTER TABLE site_settings ADD COLUMN IF NOT EXISTS linkedin_url VARCHAR;"))
        db.execute(text("ALTER TABLE site_settings ADD COLUMN IF NOT EXISTS whatsapp_number VARCHAR;"))
        db.execute(text("ALTER TABLE site_settings ADD COLUMN IF NOT EXISTS resume_url VARCHAR;"))
        db.execute(text("ALTER TABLE site_settings ADD COLUMN IF NOT EXISTS skills_eyebrow VARCHAR DEFAULT 'Capabilities';"))
        db.execute(text("ALTER TABLE site_settings ADD COLUMN IF NOT EXISTS skills_heading VARCHAR DEFAULT 'Core Expertise & Tech Stack';"))
        db.execute(text("ALTER TABLE experiences ADD COLUMN IF NOT EXISTS display_order INTEGER DEFAULT 1 NOT NULL;"))
        db.execute(text("ALTER TABLE certifications ADD COLUMN IF NOT EXISTS certificate_data TEXT;"))
        db.execute(text("ALTER TABLE projects ADD COLUMN IF NOT EXISTS image_data TEXT;"))
        db.execute(text("ALTER TABLE highlights ADD COLUMN IF NOT EXISTS images_json TEXT;"))
        db.execute(text("ALTER TABLE admin_users ADD COLUMN IF NOT EXISTS recovery_email VARCHAR;"))
        db.commit()

        admin_user = db.query(models.AdminUser).first()
        if not admin_user:
            db.add(models.AdminUser(
                username="admin",
                password_hash=hash_password("admin123"),
                recovery_email=""
            ))

        existing_settings = db.query(models.SiteSettings).first()
        if not existing_settings:
            db.add(models.SiteSettings(**DEFAULT_SETTINGS))
        else:
            if not existing_settings.whatsapp_number:
                existing_settings.whatsapp_number = "919633361830"
            if not existing_settings.skills_eyebrow:
                existing_settings.skills_eyebrow = "Capabilities"
            if not existing_settings.skills_heading:
                existing_settings.skills_heading = "Core Expertise & Tech Stack"

        if not db.query(models.SkillGroup).first():
            for sg in DEFAULT_SKILL_GROUPS:
                db.add(models.SkillGroup(**sg))

        db.commit()
    finally:
        db.close()

def verify_admin(authorization: str = Header(None)):
    if not authorization or not authorization.startswith("Bearer "):
        raise HTTPException(status_code=401, detail="Unauthorized: Login required")
    token = authorization.split(" ")[1]
    if token not in ACTIVE_TOKENS:
        raise HTTPException(status_code=401, detail="Session expired. Please login again.")
    return token

def encode_image_to_base64(file_bytes: bytes, ext: str) -> str:
    if not file_bytes or len(file_bytes) == 0:
        raise HTTPException(status_code=400, detail="Selected image file is empty.")
    if ext not in {".jpg", ".jpeg", ".png", ".webp"}:
        raise HTTPException(status_code=400, detail="Only JPG, JPEG, PNG, or WEBP images allowed.")
    mime_map = {".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".png": "image/png", ".webp": "image/webp"}
    b64 = base64.b64encode(file_bytes).decode("utf-8")
    return f"data:{mime_map[ext]};base64,{b64}"

def encode_certificate_to_base64(file_bytes: bytes, ext: str) -> str:
    if not file_bytes or len(file_bytes) == 0:
        raise HTTPException(status_code=400, detail="Selected file is empty.")
    if ext == ".pdf":
        if fitz is None:
            raise HTTPException(status_code=400, detail="PDF preview requires PyMuPDF; upload as JPG/PNG.")
        try:
            doc = fitz.open(stream=file_bytes, filetype="pdf")
            page = doc[0]
            pix = page.get_pixmap(dpi=160)
            png_bytes = pix.tobytes("png")
            doc.close()
            b64 = base64.b64encode(png_bytes).decode("utf-8")
            return f"data:image/png;base64,{b64}"
        except Exception:
            raise HTTPException(status_code=400, detail="Invalid PDF file.")

    mime = "image/jpeg" if ext in {".jpg", ".jpeg"} else "image/png"
    b64 = base64.b64encode(file_bytes).decode("utf-8")
    return f"data:{mime};base64,{b64}"

def send_otp_email(to_email: str, otp_code: str) -> bool:
    smtp_host = os.getenv("SMTP_HOST", "smtp.gmail.com")
    smtp_port = int(os.getenv("SMTP_PORT", "587"))
    smtp_user = os.getenv("SMTP_USER", "").strip()
    smtp_pass = os.getenv("SMTP_PASS", "").strip()
    if not smtp_user or not smtp_pass:
        return False
    try:
        msg = EmailMessage()
        msg["Subject"] = "Portfolio Admin Password Reset OTP"
        msg["From"] = smtp_user
        msg["To"] = to_email
        msg.set_content(
            f"Hello,\n\n"
            f"Your 6-digit OTP to reset your Portfolio Admin password is: {otp_code}\n\n"
            f"This code is valid for 10 minutes. If you did not request this, please ignore this email."
        )
        with smtplib.SMTP(smtp_host, smtp_port, timeout=10) as server:
            server.starttls()
            server.login(smtp_user, smtp_pass)
            server.send_message(msg)
        return True
    except Exception:
        return False

def serialize_highlight(h: models.Highlight):
    imgs = []
    if h.images_json:
        try:
            imgs = json.loads(h.images_json)
        except Exception:
            imgs = []
    if not imgs and h.image_data:
        imgs = [h.image_data]
    cover = imgs[0] if imgs else h.image_data
    return {
        "id": h.id,
        "title": h.title,
        "category": h.category,
        "event_date": h.event_date,
        "location": h.location,
        "description": h.description,
        "image_data": cover,
        "images": imgs,
        "display_order": h.display_order,
    }

# ==================== PYDANTIC SCHEMAS ====================
class LoginSchema(BaseModel):
    username: str
    password: str

class ChangeCredentialsSchema(BaseModel):
    current_password: str
    new_username: str
    new_password: str
    recovery_email: str | None = ""

class ForgotPasswordRequestSchema(BaseModel):
    email: str

class ResetPasswordOtpSchema(BaseModel):
    email: str
    otp: str
    new_password: str

class SettingsUpdateSchema(BaseModel):
    status_text: str
    first_name: str
    last_name: str
    subtitle: str
    bio: str
    github_url: str | None = ""
    linkedin_url: str | None = ""
    whatsapp_number: str | None = ""
    bg_color: str
    accent_color: str
    accent_secondary: str
    skills_eyebrow: str | None = "Capabilities"
    skills_heading: str | None = "Core Expertise & Tech Stack"

class SkillGroupCreate(BaseModel):
    title: str
    icon: str = "⚙"
    skills: str
    display_order: int = 1

class ExperienceCreate(BaseModel):
    role: str
    company: str
    location: str
    duration: str
    description: str
    display_order: int = 1

class MessageCreate(BaseModel):
    name: str
    email: str
    message: str

# ==================== AUTH & SECURE OTP ENDPOINTS ====================
@app.get("/")
def home():
    return {"message": "Portfolio API is live"}

@app.api_route("/health", methods=["GET", "HEAD"])
def health_check():
    return {"status": "ok"}

@app.post("/admin/login")
def admin_login(creds: LoginSchema, db: Session = Depends(get_db)):
    user = db.query(models.AdminUser).filter(models.AdminUser.username == creds.username.strip()).first()
    if not user or user.password_hash != hash_password(creds.password):
        raise HTTPException(status_code=401, detail="Invalid username or password")
    token = secrets.token_hex(32)
    ACTIVE_TOKENS.add(token)
    return {"token": token, "username": user.username, "recovery_email": user.recovery_email or ""}

@app.get("/admin/profile")
def get_admin_profile(db: Session = Depends(get_db), token: str = Depends(verify_admin)):
    user = db.query(models.AdminUser).first()
    return {"username": user.username, "recovery_email": user.recovery_email or ""}

@app.post("/admin/logout")
def admin_logout(token: str = Depends(verify_admin)):
    ACTIVE_TOKENS.discard(token)
    return {"message": "Logged out"}

@app.put("/admin/credentials")
def update_credentials(
    data: ChangeCredentialsSchema,
    db: Session = Depends(get_db),
    token: str = Depends(verify_admin)
):
    user = db.query(models.AdminUser).first()
    if not user or user.password_hash != hash_password(data.current_password):
        raise HTTPException(status_code=400, detail="Current password is incorrect")
    if len(data.new_username.strip()) < 3:
        raise HTTPException(status_code=400, detail="Username must be at least 3 characters")
    if len(data.new_password) < 6:
        raise HTTPException(status_code=400, detail="New password must be at least 6 characters")

    user.username = data.new_username.strip()
    user.password_hash = hash_password(data.new_password)
    if data.recovery_email and data.recovery_email.strip():
        user.recovery_email = data.recovery_email.strip().lower()
    db.commit()
    return {"message": "Credentials updated", "username": user.username, "recovery_email": user.recovery_email}

@app.post("/admin/forgot-password/request-otp")
def request_password_otp(data: ForgotPasswordRequestSchema, db: Session = Depends(get_db)):
    user = db.query(models.AdminUser).first()
    entered_email = data.email.strip().lower()
    if not user or not user.recovery_email or user.recovery_email.strip().lower() != entered_email:
        raise HTTPException(status_code=404, detail="Entered email does not match registered admin recovery email.")

    otp_code = f"{secrets.randbelow(900000) + 100000}"
    OTP_STORE[entered_email] = {"otp": otp_code, "expires": time.time() + 600, "attempts": 0}
    email_sent = send_otp_email(entered_email, otp_code)

    if not email_sent:
        OTP_STORE.pop(entered_email, None)
        raise HTTPException(
            status_code=500,
            detail="Email delivery failed. Verify SMTP_USER and SMTP_PASS in Render Environment Variables."
        )

    return {"message": f"6-digit OTP has been sent to {entered_email}. Please check your inbox (and Spam folder)."}

@app.post("/admin/forgot-password/verify-otp")
def verify_otp_and_reset(data: ResetPasswordOtpSchema, db: Session = Depends(get_db)):
    entered_email = data.email.strip().lower()
    record = OTP_STORE.get(entered_email)
    if not record or time.time() > record["expires"]:
        OTP_STORE.pop(entered_email, None)
        raise HTTPException(status_code=400, detail="OTP expired or invalid. Please request a new OTP.")

    if record.get("attempts", 0) >= 5:
        OTP_STORE.pop(entered_email, None)
        raise HTTPException(status_code=429, detail="Too many failed attempts. Please request a new OTP.")

    if record["otp"] != data.otp.strip():
        record["attempts"] = record.get("attempts", 0) + 1
        raise HTTPException(status_code=400, detail="Incorrect OTP code.")

    if len(data.new_password) < 6:
        raise HTTPException(status_code=400, detail="New password must be at least 6 characters.")

    user = db.query(models.AdminUser).first()
    user.password_hash = hash_password(data.new_password)
    db.commit()
    OTP_STORE.pop(entered_email, None)
    ACTIVE_TOKENS.clear()
    return {"message": "Password reset successful! Please sign in with your new password."}

# ==================== SITE BRANDING, LINKS & RESUME ====================
@app.get("/settings")
def get_settings(db: Session = Depends(get_db)):
    settings = db.query(models.SiteSettings).first()
    if not settings:
        settings = models.SiteSettings(**DEFAULT_SETTINGS)
        db.add(settings)
        db.commit()
        db.refresh(settings)
    return settings

@app.put("/settings")
def update_settings(
    data: SettingsUpdateSchema,
    db: Session = Depends(get_db),
    token: str = Depends(verify_admin)
):
    settings = db.query(models.SiteSettings).first()
    for key, value in data.model_dump().items():
        if hasattr(settings, key):
            setattr(settings, key, value)
    db.commit()
    db.refresh(settings)
    return settings

@app.post("/settings/resume")
async def upload_resume(
    resume_file: UploadFile = File(...),
    db: Session = Depends(get_db),
    token: str = Depends(verify_admin)
):
    if not resume_file.filename:
        raise HTTPException(status_code=400, detail="No file selected")
    ext = os.path.splitext(resume_file.filename)[1].lower()
    if ext not in {".pdf", ".doc", ".docx"}:
        raise HTTPException(status_code=400, detail="Only PDF, DOC, or DOCX resume files allowed.")

    settings = db.query(models.SiteSettings).first()
    if settings.resume_url:
        old_filename = settings.resume_url.split("/")[-1]
        old_path = os.path.join(RESUME_UPLOAD_DIR, old_filename)
        if os.path.exists(old_path):
            os.remove(old_path)

    safe_name = f"Nikesh_Sahadevan_Resume_{secrets.token_hex(4)}{ext}"
    file_path = os.path.join(RESUME_UPLOAD_DIR, safe_name)
    with open(file_path, "wb") as buffer:
        shutil.copyfileobj(resume_file.file, buffer)

    settings.resume_url = f"/uploads/resume/{safe_name}"
    db.commit()
    db.refresh(settings)
    return settings

@app.delete("/settings/resume")
def delete_resume(db: Session = Depends(get_db), token: str = Depends(verify_admin)):
    settings = db.query(models.SiteSettings).first()
    if settings and settings.resume_url:
        old_filename = settings.resume_url.split("/")[-1]
        old_path = os.path.join(RESUME_UPLOAD_DIR, old_filename)
        if os.path.exists(old_path):
            os.remove(old_path)
        settings.resume_url = None
        db.commit()
        db.refresh(settings)
    return settings

@app.post("/settings/reset")
def reset_settings(db: Session = Depends(get_db), token: str = Depends(verify_admin)):
    settings = db.query(models.SiteSettings).first()
    for key, value in DEFAULT_SETTINGS.items():
        if key != "resume_url" and hasattr(settings, key):
            setattr(settings, key, value)
    db.commit()
    db.refresh(settings)
    return settings

# ==================== PROJECTS CRUD ====================
@app.get("/projects")
def get_projects(db: Session = Depends(get_db)):
    return db.query(models.Project).order_by(models.Project.id.desc()).all()

@app.post("/projects")
async def create_project(
    title: str = Form(...),
    description: str = Form(...),
    tech_stack: str = Form(...),
    github_url: str = Form(""),
    live_url: str = Form(""),
    image_file: UploadFile | None = File(None),
    db: Session = Depends(get_db),
    token: str = Depends(verify_admin)
):
    img_b64 = None
    if image_file and image_file.filename:
        ext = os.path.splitext(image_file.filename)[1].lower()
        raw_bytes = await image_file.read()
        img_b64 = encode_image_to_base64(raw_bytes, ext)

    db_proj = models.Project(
        title=title.strip(),
        description=description.strip(),
        tech_stack=tech_stack.strip(),
        github_url=github_url.strip() or None,
        live_url=live_url.strip() or None,
        image_data=img_b64,
    )
    db.add(db_proj)
    db.commit()
    db.refresh(db_proj)
    return db_proj

@app.put("/projects/{project_id}")
async def update_project(
    project_id: int,
    title: str = Form(...),
    description: str = Form(...),
    tech_stack: str = Form(...),
    github_url: str = Form(""),
    live_url: str = Form(""),
    remove_image: str = Form("false"),
    image_file: UploadFile | None = File(None),
    db: Session = Depends(get_db),
    token: str = Depends(verify_admin)
):
    item = db.query(models.Project).filter(models.Project.id == project_id).first()
    if not item:
        raise HTTPException(status_code=404, detail="Project not found")

    if remove_image.lower() == "true":
        item.image_data = None
    elif image_file and image_file.filename:
        ext = os.path.splitext(image_file.filename)[1].lower()
        raw_bytes = await image_file.read()
        item.image_data = encode_image_to_base64(raw_bytes, ext)

    item.title = title.strip()
    item.description = description.strip()
    item.tech_stack = tech_stack.strip()
    item.github_url = github_url.strip() or None
    item.live_url = live_url.strip() or None
    db.commit()
    db.refresh(item)
    return item

@app.delete("/projects/{project_id}")
def delete_project(project_id: int, db: Session = Depends(get_db), token: str = Depends(verify_admin)):
    item = db.query(models.Project).filter(models.Project.id == project_id).first()
    if not item:
        raise HTTPException(status_code=404, detail="Project not found")
    db.delete(item)
    db.commit()
    return {"message": "Project deleted"}

# ==================== HIGHLIGHTS / EVENTS & CLIENT GALLERY (MULTIPLE PHOTOS) ====================
@app.get("/highlights")
def get_highlights(db: Session = Depends(get_db)):
    items = db.query(models.Highlight).order_by(models.Highlight.display_order.asc(), models.Highlight.id.desc()).all()
    return [serialize_highlight(h) for h in items]

@app.post("/highlights")
async def create_highlight(
    title: str = Form(...),
    category: str = Form("Client Milestone"),
    event_date: str = Form(...),
    location: str = Form(""),
    description: str = Form(""),
    display_order: int = Form(1),
    image_files: List[UploadFile] = File(...),
    db: Session = Depends(get_db),
    token: str = Depends(verify_admin)
):
    encoded_list = []
    for f in image_files:
        if f and f.filename:
            ext = os.path.splitext(f.filename)[1].lower()
            raw_bytes = await f.read()
            encoded_list.append(encode_image_to_base64(raw_bytes, ext))

    if not encoded_list:
        raise HTTPException(status_code=400, detail="Please select at least one photo to upload.")

    db_item = models.Highlight(
        title=title.strip(),
        category=category.strip() or "Client Milestone",
        event_date=event_date.strip(),
        location=location.strip() or None,
        description=description.strip() or None,
        image_data=encoded_list[0],
        images_json=json.dumps(encoded_list),
        display_order=display_order,
    )
    db.add(db_item)
    db.commit()
    db.refresh(db_item)
    return serialize_highlight(db_item)

@app.put("/highlights/{highlight_id}")
async def update_highlight(
    highlight_id: int,
    title: str = Form(...),
    category: str = Form("Client Milestone"),
    event_date: str = Form(...),
    location: str = Form(""),
    description: str = Form(""),
    display_order: int = Form(1),
    retained_images_json: str = Form("[]"),
    image_files: List[UploadFile] = File(default=[]),
    db: Session = Depends(get_db),
    token: str = Depends(verify_admin)
):
    item = db.query(models.Highlight).filter(models.Highlight.id == highlight_id).first()
    if not item:
        raise HTTPException(status_code=404, detail="Highlight not found")

    try:
        final_images = json.loads(retained_images_json)
        if not isinstance(final_images, list):
            final_images = []
    except Exception:
        final_images = []

    for f in image_files:
        if f and f.filename:
            ext = os.path.splitext(f.filename)[1].lower()
            raw_bytes = await f.read()
            final_images.append(encode_image_to_base64(raw_bytes, ext))

    if not final_images:
        raise HTTPException(status_code=400, detail="At least one photo must remain in this event/client highlight.")

    item.title = title.strip()
    item.category = category.strip() or "Client Milestone"
    item.event_date = event_date.strip()
    item.location = location.strip() or None
    item.description = description.strip() or None
    item.display_order = display_order
    item.image_data = final_images[0]
    item.images_json = json.dumps(final_images)
    db.commit()
    db.refresh(item)
    return serialize_highlight(item)

@app.delete("/highlights/{highlight_id}")
def delete_highlight(highlight_id: int, db: Session = Depends(get_db), token: str = Depends(verify_admin)):
    item = db.query(models.Highlight).filter(models.Highlight.id == highlight_id).first()
    if not item:
        raise HTTPException(status_code=404, detail="Highlight not found")
    db.delete(item)
    db.commit()
    return {"message": "Highlight deleted"}

# ==================== SKILLS CRUD ====================
@app.get("/skills")
def get_skills(db: Session = Depends(get_db)):
    return db.query(models.SkillGroup).order_by(models.SkillGroup.display_order.asc(), models.SkillGroup.id.asc()).all()

@app.post("/skills")
def create_skill_group(skill: SkillGroupCreate, db: Session = Depends(get_db), token: str = Depends(verify_admin)):
    db_skill = models.SkillGroup(**skill.model_dump())
    db.add(db_skill)
    db.commit()
    db.refresh(db_skill)
    return db_skill

@app.put("/skills/{skill_id}")
def update_skill_group(skill_id: int, skill: SkillGroupCreate, db: Session = Depends(get_db), token: str = Depends(verify_admin)):
    item = db.query(models.SkillGroup).filter(models.SkillGroup.id == skill_id).first()
    if not item:
        raise HTTPException(status_code=404, detail="Skill group not found")
    for key, value in skill.model_dump().items():
        setattr(item, key, value)
    db.commit()
    db.refresh(item)
    return item

@app.delete("/skills/{skill_id}")
def delete_skill_group(skill_id: int, db: Session = Depends(get_db), token: str = Depends(verify_admin)):
    item = db.query(models.SkillGroup).filter(models.SkillGroup.id == skill_id).first()
    if not item:
        raise HTTPException(status_code=404, detail="Skill group not found")
    db.delete(item)
    db.commit()
    return {"message": "Skill group deleted"}

# ==================== EXPERIENCES CRUD ====================
@app.get("/experiences")
def get_experiences(db: Session = Depends(get_db)):
    return db.query(models.Experience).order_by(models.Experience.display_order.asc(), models.Experience.id.asc()).all()

@app.post("/experiences")
def create_experience(exp: ExperienceCreate, db: Session = Depends(get_db), token: str = Depends(verify_admin)):
    db_exp = models.Experience(**exp.model_dump())
    db.add(db_exp)
    db.commit()
    db.refresh(db_exp)
    return db_exp

@app.put("/experiences/{exp_id}")
def update_experience(exp_id: int, exp: ExperienceCreate, db: Session = Depends(get_db), token: str = Depends(verify_admin)):
    item = db.query(models.Experience).filter(models.Experience.id == exp_id).first()
    if not item:
        raise HTTPException(status_code=404, detail="Experience not found")
    for key, value in exp.model_dump().items():
        setattr(item, key, value)
    db.commit()
    db.refresh(item)
    return item

@app.delete("/experiences/{exp_id}")
def delete_experience(exp_id: int, db: Session = Depends(get_db), token: str = Depends(verify_admin)):
    item = db.query(models.Experience).filter(models.Experience.id == exp_id).first()
    if not item:
        raise HTTPException(status_code=404, detail="Experience not found")
    db.delete(item)
    db.commit()
    return {"message": "Experience deleted"}

# ==================== CERTIFICATIONS CRUD ====================
@app.get("/certifications")
def get_certifications(db: Session = Depends(get_db)):
    return db.query(models.Certification).order_by(models.Certification.id.desc()).all()

@app.post("/certifications")
async def create_certification(
    title: str = Form(...),
    issuer: str = Form(...),
    issue_date: str = Form(...),
    credential_url: str = Form(""),
    certificate_file: UploadFile | None = File(None),
    db: Session = Depends(get_db),
    token: str = Depends(verify_admin)
):
    cert_b64 = None
    ext_url = credential_url.strip() or None

    if certificate_file and certificate_file.filename:
        ext = os.path.splitext(certificate_file.filename)[1].lower()
        if ext not in {".pdf", ".jpg", ".jpeg", ".png", ".webp"}:
            raise HTTPException(status_code=400, detail="Only PDF, JPG, JPEG, PNG, or WEBP files allowed.")
        raw_bytes = await certificate_file.read()
        cert_b64 = encode_certificate_to_base64(raw_bytes, ext)
        ext_url = None

    db_cert = models.Certification(
        title=title.strip(),
        issuer=issuer.strip(),
        issue_date=issue_date.strip(),
        credential_url=ext_url,
        certificate_data=cert_b64
    )
    db.add(db_cert)
    db.commit()
    db.refresh(db_cert)
    return db_cert

@app.put("/certifications/{cert_id}")
async def update_certification(
    cert_id: int,
    title: str = Form(...),
    issuer: str = Form(...),
    issue_date: str = Form(...),
    credential_url: str = Form(""),
    certificate_file: UploadFile | None = File(None),
    db: Session = Depends(get_db),
    token: str = Depends(verify_admin)
):
    item = db.query(models.Certification).filter(models.Certification.id == cert_id).first()
    if not item:
        raise HTTPException(status_code=404, detail="Certification not found")

    if certificate_file and certificate_file.filename:
        ext = os.path.splitext(certificate_file.filename)[1].lower()
        if ext not in {".pdf", ".jpg", ".jpeg", ".png", ".webp"}:
            raise HTTPException(status_code=400, detail="Only PDF, JPG, JPEG, PNG, or WEBP files allowed.")
        raw_bytes = await certificate_file.read()
        item.certificate_data = encode_certificate_to_base64(raw_bytes, ext)
        item.credential_url = None
    elif credential_url.strip():
        item.credential_url = credential_url.strip()

    item.title = title.strip()
    item.issuer = issuer.strip()
    item.issue_date = issue_date.strip()
    db.commit()
    db.refresh(item)
    return item

@app.delete("/certifications/{cert_id}")
def delete_certification(cert_id: int, db: Session = Depends(get_db), token: str = Depends(verify_admin)):
    item = db.query(models.Certification).filter(models.Certification.id == cert_id).first()
    if not item:
        raise HTTPException(status_code=404, detail="Certification not found")
    db.delete(item)
    db.commit()
    return {"message": "Certification deleted"}

# ==================== MESSAGES CRUD ====================
@app.get("/messages")
def get_messages(db: Session = Depends(get_db), token: str = Depends(verify_admin)):
    return db.query(models.Message).order_by(models.Message.id.desc()).all()

@app.post("/messages")
def create_message(msg: MessageCreate, db: Session = Depends(get_db)):
    db_msg = models.Message(**msg.model_dump())
    db.add(db_msg)
    db.commit()
    db.refresh(db_msg)
    return db_msg

@app.delete("/messages/{msg_id}")
def delete_message(msg_id: int, db: Session = Depends(get_db), token: str = Depends(verify_admin)):
    item = db.query(models.Message).filter(models.Message.id == msg_id).first()
    if not item:
        raise HTTPException(status_code=404, detail="Message not found")
    db.delete(item)
    db.commit()
    return {"message": "Message deleted"}