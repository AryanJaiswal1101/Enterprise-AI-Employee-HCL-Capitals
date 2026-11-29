import os
import csv
import shutil
import datetime
import requests
import logging
import re

from pathlib import Path

from fastapi import FastAPI, Depends, HTTPException, UploadFile, File
from fastapi.middleware.cors import CORSMiddleware
from fastapi.security import OAuth2PasswordBearer, OAuth2PasswordRequestForm
from pydantic import BaseModel, EmailStr
from sqlalchemy import (
    create_engine, Column, Integer, String, Boolean,
    DateTime, Text, ForeignKey, func
)
from sqlalchemy.orm import declarative_base, sessionmaker, Session
from passlib.context import CryptContext
from jose import jwt
from pypdf import PdfReader


# ==================================================
# CONFIGURATION
# ==================================================

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("employee_handbook")

BASE = Path(__file__).resolve().parent.parent

DATABASE_URL = os.getenv(
    "DATABASE_URL",
    "sqlite:///./employee_handbook.db"
)

if DATABASE_URL.startswith("postgres://"):
    DATABASE_URL = DATABASE_URL.replace(
        "postgres://", "postgresql://", 1
    )

connect_args = (
    {"check_same_thread": False}
    if DATABASE_URL.startswith("sqlite")
    else {}
)

engine = create_engine(
    DATABASE_URL,
    connect_args=connect_args,
    pool_pre_ping=True
)

SessionLocal = sessionmaker(
    autocommit=False,
    autoflush=False,
    bind=engine
)

Base = declarative_base()

SECRET_KEY = os.getenv(
    "SECRET_KEY",
    "temporary-development-secret-change-this"
)
ALGORITHM = "HS256"

ADMIN_EMAIL = os.getenv(
    "ADMIN_EMAIL",
    "admin@hclcapital.local"
).strip().lower()

ADMIN_PASSWORD = os.getenv("ADMIN_PASSWORD", "Admin@123")

# Gemini is the default provider. Configure these in Render.
LLM_PROVIDER = os.getenv("LLM_PROVIDER", "gemini").strip().lower()

GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "").strip()
GEMINI_MODEL = os.getenv(
    "LLM_MODEL",
    "gemini-3.5-flash-lite"
).strip()

# Optional legacy OpenAI provider
OPENAI_API_KEY = os.getenv("OPENAI_API_KEY", "").strip()
OPENAI_MODEL = os.getenv("OPENAI_MODEL", "gpt-4o-mini").strip()

# Optional local Ollama provider
OLLAMA_URL = os.getenv(
    "OLLAMA_URL", "http://localhost:11434"
).strip()
OLLAMA_MODEL = os.getenv("OLLAMA_MODEL", "llama3.2:3b").strip()

pwd = CryptContext(schemes=["bcrypt"], deprecated="auto")
oauth = OAuth2PasswordBearer(tokenUrl="/api/auth/login")


# ==================================================
# DATABASE MODELS
# ==================================================

class User(Base):
    __tablename__ = "users"

    id = Column(Integer, primary_key=True)
    name = Column(String(120), nullable=False)
    email = Column(String(180), unique=True, index=True, nullable=False)
    password_hash = Column(String(255), nullable=False)
    role = Column(String(30), default="employee")
    department = Column(String(100), default="General")
    is_active = Column(Boolean, default=True)
    created_at = Column(DateTime, default=datetime.datetime.utcnow)


class Policy(Base):
    __tablename__ = "policies"

    id = Column(Integer, primary_key=True)
    title = Column(String(250), nullable=False)
    filename = Column(String(255))
    content = Column(Text, default="")
    version = Column(Integer, default=1)
    uploaded_by = Column(Integer, ForeignKey("users.id"))
    created_at = Column(DateTime, default=datetime.datetime.utcnow)


class Acknowledgement(Base):
    __tablename__ = "acknowledgements"

    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, ForeignKey("users.id"))
    policy_id = Column(Integer, ForeignKey("policies.id"))
    acknowledged_at = Column(DateTime, default=datetime.datetime.utcnow)


class AuditLog(Base):
    __tablename__ = "audit_logs"

    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, ForeignKey("users.id"))
    action = Column(String(180))
    details = Column(Text)
    created_at = Column(DateTime, default=datetime.datetime.utcnow)


Base.metadata.create_all(bind=engine)


# ==================================================
# FASTAPI APPLICATION
# ==================================================

app = FastAPI(
    title="Enterprise AI Employee Handbook API",
    version="2.3.0"
)

allowed_origins = [
    origin.strip()
    for origin in os.getenv(
        "CORS_ORIGINS", "http://localhost:5173"
    ).split(",")
    if origin.strip()
]

app.add_middleware(
    CORSMiddleware,
    allow_origins=allowed_origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"]
)


# ==================================================
# DATABASE HELPERS
# ==================================================

def db():
    session = SessionLocal()
    try:
        yield session
    finally:
        session.close()


def log(session, user, action, details=""):
    session.add(
        AuditLog(
            user_id=user.id,
            action=action,
            details=details
        )
    )
    session.commit()


# ==================================================
# AUTHENTICATION
# ==================================================

def token_for(user):
    payload = {
        "sub": str(user.id),
        "exp": datetime.datetime.utcnow()
        + datetime.timedelta(hours=12)
    }
    return jwt.encode(payload, SECRET_KEY, algorithm=ALGORITHM)


def current_user(
    token: str = Depends(oauth),
    session: Session = Depends(db)
):
    try:
        payload = jwt.decode(
            token, SECRET_KEY, algorithms=[ALGORITHM]
        )
        user_id = int(payload["sub"])
    except Exception:
        raise HTTPException(
            status_code=401,
            detail="Invalid or expired token"
        )

    user = session.get(User, user_id)
    if not user or not user.is_active:
        raise HTTPException(
            status_code=401,
            detail="User not found or inactive"
        )
    return user


def roles(*allowed_roles):
    def check(user: User = Depends(current_user)):
        if user.role not in allowed_roles:
            raise HTTPException(
                status_code=403,
                detail="You do not have permission"
            )
        return user
    return check


# ==================================================
# REQUEST SCHEMAS
# ==================================================

class UserIn(BaseModel):
    name: str
    email: EmailStr
    password: str
    role: str = "employee"
    department: str = "General"


class UserOut(BaseModel):
    id: int
    name: str
    email: str
    role: str
    department: str
    is_active: bool


class ChatIn(BaseModel):
    question: str


# ==================================================
# STARTUP
# ==================================================

@app.on_event("startup")
def startup():
    session = SessionLocal()
    try:
        admin = session.query(User).filter(
            func.lower(User.email) == ADMIN_EMAIL
        ).first()

        if admin:
            admin.name = "System Admin"
            admin.email = ADMIN_EMAIL
            admin.password_hash = pwd.hash(ADMIN_PASSWORD)
            admin.role = "admin"
            admin.department = "IT"
            admin.is_active = True
        else:
            admin = User(
                name="System Admin",
                email=ADMIN_EMAIL,
                password_hash=pwd.hash(ADMIN_PASSWORD),
                role="admin",
                department="IT",
                is_active=True
            )
            session.add(admin)

        session.commit()

        # Import employees without creating duplicates.
        csv_path = BASE / "data" / "employees.csv"
        if csv_path.exists():
            with csv_path.open(
                newline="", encoding="utf-8-sig"
            ) as file:
                for row in csv.DictReader(file):
                    name = (
                        row.get("name") or row.get("Name") or "Employee"
                    )
                    email = (
                        row.get("email") or row.get("Email") or ""
                    ).strip().lower()

                    if email and not session.query(User).filter_by(
                        email=email
                    ).first():
                        session.add(
                            User(
                                name=name,
                                email=email,
                                password_hash=pwd.hash("Welcome@123"),
                                role="employee",
                                department=(
                                    row.get("department")
                                    or row.get("Department")
                                    or "General"
                                )
                            )
                        )
            session.commit()

        # Preserve uploaded handbook records. Import TXT only if no policy exists.
        if session.query(Policy).count() == 0:
            handbook = (
                BASE / "handbook" /
                "HCL_Capital_Employee_Handbook.txt"
            )
            if handbook.exists():
                session.add(
                    Policy(
                        title="HCL Capital Employee Handbook",
                        filename=handbook.name,
                        content=handbook.read_text(errors="ignore"),
                        version=1
                    )
                )
                session.commit()

        logger.info("Employee Handbook API started.")
        logger.info("AI provider configured: %s", LLM_PROVIDER)
        if LLM_PROVIDER == "gemini":
            logger.info("AI model configured: %s", GEMINI_MODEL)
        elif LLM_PROVIDER == "openai":
            logger.info("AI model configured: %s", OPENAI_MODEL)
        else:
            logger.info("AI model configured: %s", OLLAMA_MODEL)
    finally:
        session.close()


# ==================================================
# HEALTH CHECK
# ==================================================

@app.get("/")
def home():
    return {
        "message": "Enterprise AI Employee Handbook API is running"
    }


@app.get("/api/health")
def health():
    if LLM_PROVIDER == "gemini":
        model = GEMINI_MODEL
        key_configured = bool(GEMINI_API_KEY)
    elif LLM_PROVIDER == "openai":
        model = OPENAI_MODEL
        key_configured = bool(OPENAI_API_KEY)
    else:
        model = OLLAMA_MODEL
        key_configured = None

    return {
        "status": "ok",
        "llm_provider": LLM_PROVIDER,
        "llm_model": model,
        "api_key_configured": key_configured,
        "database": "configured"
    }


# ==================================================
# LOGIN
# ==================================================

@app.post("/api/auth/login")
def login(
    form: OAuth2PasswordRequestForm = Depends(),
    session: Session = Depends(db)
):
    email = form.username.strip().lower()
    user = session.query(User).filter(
        func.lower(User.email) == email
    ).first()

    if not user or not user.is_active:
        raise HTTPException(
            status_code=401,
            detail="Incorrect email or password"
        )

    try:
        password_valid = pwd.verify(
            form.password, user.password_hash
        )
    except Exception:
        password_valid = False

    if not password_valid:
        raise HTTPException(
            status_code=401,
            detail="Incorrect email or password"
        )

    return {
        "access_token": token_for(user),
        "token_type": "bearer",
        "user": {
            "id": user.id,
            "name": user.name,
            "email": user.email,
            "role": user.role,
            "department": user.department
        }
    }


@app.get("/api/auth/me")
def me(user: User = Depends(current_user)):
    return {
        "id": user.id,
        "name": user.name,
        "email": user.email,
        "role": user.role,
        "department": user.department
    }


# ==================================================
# DASHBOARD
# ==================================================

@app.get("/api/dashboard")
def dashboard(
    user: User = Depends(current_user),
    session: Session = Depends(db)
):
    departments = session.query(
        User.department, func.count(User.id)
    ).group_by(User.department).all()

    return {
        "employees": session.query(User).count(),
        "policies": session.query(Policy).count(),
        "acknowledgements": session.query(
            Acknowledgement
        ).filter_by(user_id=user.id).count(),
        "my_role": user.role,
        "departments": [
            {"department": department, "count": count}
            for department, count in departments
        ]
    }


# ==================================================
# EMPLOYEE MANAGEMENT
# ==================================================

@app.get("/api/employees", response_model=list[UserOut])
def employees(
    user: User = Depends(current_user),
    session: Session = Depends(db)
):
    return session.query(User).order_by(User.name).all()


@app.post("/api/employees", response_model=UserOut)
def add_employee(
    data: UserIn,
    user: User = Depends(roles("admin", "hr")),
    session: Session = Depends(db)
):
    if data.role not in ("admin", "hr", "employee"):
        raise HTTPException(400, "Invalid role")

    email = str(data.email).lower()
    if session.query(User).filter_by(email=email).first():
        raise HTTPException(409, "Email already exists")

    employee = User(
        name=data.name,
        email=email,
        password_hash=pwd.hash(data.password),
        role=data.role,
        department=data.department
    )
    session.add(employee)
    session.commit()
    session.refresh(employee)
    log(session, user, "employee_created", email)
    return employee


@app.put("/api/employees/{uid}", response_model=UserOut)
def update_employee(
    uid: int,
    data: UserIn,
    user: User = Depends(roles("admin", "hr")),
    session: Session = Depends(db)
):
    employee = session.get(User, uid)
    if not employee:
        raise HTTPException(404, "Employee not found")

    if data.role not in ("admin", "hr", "employee"):
        raise HTTPException(400, "Invalid role")

    employee.name = data.name
    employee.email = str(data.email).lower()
    employee.role = data.role
    employee.department = data.department
    if data.password:
        employee.password_hash = pwd.hash(data.password)

    session.commit()
    session.refresh(employee)
    log(session, user, "employee_updated", employee.email)
    return employee


@app.delete("/api/employees/{uid}")
def delete_employee(
    uid: int,
    user: User = Depends(roles("admin")),
    session: Session = Depends(db)
):
    employee = session.get(User, uid)
    if not employee:
        raise HTTPException(404, "Employee not found")
    if employee.id == user.id:
        raise HTTPException(
            400, "You cannot delete your own account"
        )

    # Soft delete: keep the employee record in the database.
    employee.is_active = False
    session.commit()
    log(session, user, "employee_deactivated", employee.email)
    return {"message": "Employee deactivated"}


# ==================================================
# HANDBOOK POLICIES
# ==================================================

@app.get("/api/policies")
def policies(
    user: User = Depends(current_user),
    session: Session = Depends(db)
):
    rows = session.query(Policy).order_by(
        Policy.created_at.desc()
    ).all()

    result = []
    for policy in rows:
        acknowledged = session.query(
            Acknowledgement
        ).filter_by(
            user_id=user.id,
            policy_id=policy.id
        ).first()

        result.append({
            "id": policy.id,
            "title": policy.title,
            "filename": policy.filename,
            "version": policy.version,
            "created_at": policy.created_at.isoformat(),
            "acknowledged": bool(acknowledged)
        })
    return result


@app.post("/api/policies/upload")
def upload_policy(
    file: UploadFile = File(...),
    user: User = Depends(roles("admin", "hr")),
    session: Session = Depends(db)
):
    filename = file.filename or ""
    if not filename.lower().endswith((".pdf", ".txt")):
        raise HTTPException(
            400, "Only PDF and TXT files are supported"
        )

    destination = BASE / "uploads"
    destination.mkdir(exist_ok=True)

    safe_name = (
        str(int(datetime.datetime.utcnow().timestamp()))
        + "_" + Path(filename).name
    )
    path = destination / safe_name

    with path.open("wb") as output:
        shutil.copyfileobj(file.file, output)

    try:
        if safe_name.lower().endswith(".pdf"):
            content = "\n".join(
                page.extract_text() or ""
                for page in PdfReader(str(path)).pages
            )
        else:
            content = path.read_text(errors="ignore")
    except Exception:
        path.unlink(missing_ok=True)
        raise HTTPException(
            400, "Could not read uploaded document"
        )

    title = Path(filename).stem
    old_policy = session.query(Policy).filter_by(
        title=title
    ).order_by(Policy.version.desc()).first()
    version = old_policy.version + 1 if old_policy else 1

    policy = Policy(
        title=title,
        filename=safe_name,
        content=content,
        version=version,
        uploaded_by=user.id
    )
    session.add(policy)
    session.commit()
    session.refresh(policy)
    log(session, user, "policy_uploaded", safe_name)

    return {
        "id": policy.id,
        "title": policy.title,
        "version": policy.version
    }


@app.post("/api/policies/{pid}/acknowledge")
def acknowledge(
    pid: int,
    user: User = Depends(current_user),
    session: Session = Depends(db)
):
    policy = session.get(Policy, pid)
    if not policy:
        raise HTTPException(404, "Policy not found")

    existing = session.query(Acknowledgement).filter_by(
        user_id=user.id,
        policy_id=pid
    ).first()

    if not existing:
        session.add(
            Acknowledgement(
                user_id=user.id,
                policy_id=pid
            )
        )
        session.commit()
        log(session, user, "policy_acknowledged", str(pid))

    return {"message": "Policy acknowledged"}


# ==================================================
# AUDIT LOGS
# ==================================================

@app.get("/api/audit-logs")
def audit(
    user: User = Depends(roles("admin", "hr")),
    session: Session = Depends(db)
):
    rows = session.query(AuditLog).order_by(
        AuditLog.created_at.desc()
    ).limit(200).all()

    return [
        {
            "id": row.id,
            "user_id": row.user_id,
            "action": row.action,
            "details": row.details,
            "created_at": row.created_at.isoformat()
        }
        for row in rows
    ]


# ==================================================
# HANDBOOK SEARCH
# ==================================================

SEARCH_SYNONYMS = {
    "absence": ["leave", "sick", "emergency", "attendance", "absent"],
    "absent": ["absence", "leave", "attendance"],
    "report": ["communicate", "inform", "notify", "apply"],
    "reporting": ["communicate", "inform", "notify", "apply"],
    "hours": ["working", "schedule", "timing", "shift"],
    "timings": ["hours", "working", "schedule"],
    "holiday": ["leave", "time", "off"],
    "vacation": ["leave", "time", "off"],
    "sick": ["illness", "medical", "emergency", "leave"],
    "ill": ["sick", "medical", "leave"],
    "manager": ["reporting", "supervisor", "team"],
    "workhome": ["hybrid", "remote", "work"],
    "remote": ["hybrid", "work", "home"],
    "salary": ["payroll", "payslip", "payment"],
    "pay": ["salary", "payroll", "deductions"],
}


def normalize_words(text):
    return re.findall(r"[a-z0-9]+", text.lower())


def find_context(question, session):
    policies = session.query(Policy).all()
    question_words = normalize_words(question)
    expanded_terms = set(question_words)

    for word in question_words:
        expanded_terms.update(SEARCH_SYNONYMS.get(word, []))

    question_lower = question.lower()

    if any(word in question_lower for word in [
        "absence", "absent", "sick", "not coming", "not attend"
    ]):
        expanded_terms.update([
            "leave", "emergency", "reporting", "manager",
            "attendance", "communicated"
        ])

    if any(word in question_lower for word in [
        "working hours", "office timing", "work time", "schedule"
    ]):
        expanded_terms.update([
            "working", "hours", "monday", "friday",
            "flexible", "shift"
        ])

    ranked = []
    for policy in policies:
        content = policy.content or ""
        if not content.strip():
            continue

        chunks = [
            content[index:index + 1200]
            for index in range(0, len(content), 900)
        ]

        for chunk in chunks:
            chunk_words = set(normalize_words(chunk))
            score = sum(
                1 for term in expanded_terms
                if term in chunk_words
            )
            if score > 0:
                ranked.append((score, policy.title, chunk))

    ranked.sort(key=lambda item: item[0], reverse=True)
    return "\n\n".join(
        f"Source: {title}\n{chunk}"
        for _, title, chunk in ranked[:4]
    )


# ==================================================
# GEMINI AI SERVICE
# ==================================================

def ask_gemini(question, context):
    if not GEMINI_API_KEY:
        raise RuntimeError(
            "GEMINI_API_KEY is missing in the server environment."
        )

    url = (
        "https://generativelanguage.googleapis.com/"
        f"v1beta/models/{GEMINI_MODEL}:generateContent"
    )

    system_instruction = (
        "You are the HCL Capital Employee Handbook Assistant. "
        "Answer employee questions using only the handbook context "
        "supplied by the application. Do not invent policies or benefits. "
        "If the context does not contain the answer, say that the handbook "
        "does not specify it and recommend contacting HR. "
        "Use clear, simple and professional language."
    )

    response = requests.post(
        url,
        headers={
            "x-goog-api-key": GEMINI_API_KEY,
            "Content-Type": "application/json"
        },
        json={
            "systemInstruction": {
                "parts": [{"text": system_instruction}]
            },
            "contents": [
                {
                    "role": "user",
                    "parts": [{
                        "text": (
                            f"HANDBOOK CONTEXT:\n{context}\n\n"
                            f"EMPLOYEE QUESTION:\n{question}"
                        )
                    }]
                }
            ],
            "generationConfig": {
                "temperature": 0.2,
                "maxOutputTokens": 1024
            }
        },
        timeout=60
    )

    if not response.ok:
        # Do not log the API key.
        logger.error(
            "Gemini HTTP error %s: %s",
            response.status_code,
            response.text[:1000]
        )
        raise RuntimeError(
            f"Gemini returned HTTP {response.status_code}."
        )

    result = response.json()
    candidates = result.get("candidates", [])
    if not candidates:
        raise RuntimeError(
            "Gemini did not return any answer candidates."
        )

    parts = candidates[0].get("content", {}).get("parts", [])
    answer = "\n".join(
        part.get("text", "")
        for part in parts
        if part.get("text")
    ).strip()

    if not answer:
        raise RuntimeError("Gemini returned an empty answer.")
    return answer


# ==================================================
# OPTIONAL OPENAI AI SERVICE
# ==================================================

def ask_openai(question, context):
    if not OPENAI_API_KEY:
        raise RuntimeError(
            "OPENAI_API_KEY is missing in the server environment."
        )

    response = requests.post(
        "https://api.openai.com/v1/chat/completions",
        headers={
            "Authorization": f"Bearer {OPENAI_API_KEY}",
            "Content-Type": "application/json"
        },
        json={
            "model": OPENAI_MODEL,
            "messages": [
                {
                    "role": "system",
                    "content": (
                        "You are the HCL Capital Employee Handbook Assistant. "
                        "Answer only using the handbook context. Do not invent "
                        "policies. If missing, recommend contacting HR."
                    )
                },
                {
                    "role": "user",
                    "content": (
                        f"HANDBOOK CONTEXT:\n{context}\n\n"
                        f"EMPLOYEE QUESTION:\n{question}"
                    )
                }
            ],
            "temperature": 0.2
        },
        timeout=45
    )

    if not response.ok:
        logger.error(
            "OpenAI HTTP error %s: %s",
            response.status_code,
            response.text[:1000]
        )
        raise RuntimeError(
            f"OpenAI returned HTTP {response.status_code}."
        )

    result = response.json()
    answer = (
        result.get("choices", [{}])[0]
        .get("message", {})
        .get("content", "")
        .strip()
    )
    if not answer:
        raise RuntimeError("OpenAI returned an empty answer.")
    return answer


# ==================================================
# OPTIONAL OLLAMA AI SERVICE
# ==================================================

def ask_ollama(question, context):
    response = requests.post(
        f"{OLLAMA_URL}/api/generate",
        json={
            "model": OLLAMA_MODEL,
            "prompt": (
                "You are an employee handbook assistant. "
                "Answer only using the supplied handbook context. "
                "Do not invent company policies.\n\n"
                f"HANDBOOK CONTEXT:\n{context}\n\n"
                f"QUESTION:\n{question}"
            ),
            "stream": False
        },
        timeout=90
    )
    response.raise_for_status()
    answer = response.json().get("response", "").strip()
    if not answer:
        raise RuntimeError("Ollama returned an empty answer.")
    return answer


# ==================================================
# AI HANDBOOK ASSISTANT
# ==================================================

@app.post("/api/assistant/chat")
def chat(
    data: ChatIn,
    user: User = Depends(current_user),
    session: Session = Depends(db)
):
    question = data.question.strip()
    if not question:
        raise HTTPException(400, "Enter a question")

    context = find_context(question, session)

    if not context:
        answer = (
            "I could not find a matching answer in the currently "
            "available handbook documents. Please contact HR "
            "for clarification."
        )
        provider = "none"
    else:
        try:
            if LLM_PROVIDER == "gemini":
                answer = ask_gemini(question, context)
                provider = "gemini"
            elif LLM_PROVIDER == "openai":
                answer = ask_openai(question, context)
                provider = "openai"
            elif LLM_PROVIDER == "ollama":
                answer = ask_ollama(question, context)
                provider = "ollama"
            else:
                raise RuntimeError(
                    f"Unsupported LLM_PROVIDER: {LLM_PROVIDER}"
                )
        except Exception:
            logger.exception("AI assistant request failed")
            answer = (
                "The AI service could not process your question. "
                "Please contact the administrator. "
                "The relevant handbook information is shown below:\n\n"
                + context[:2500]
            )
            provider = "error"

    log(session, user, "assistant_question", question[:250])

    sources = list(dict.fromkeys(
        policy.title
        for policy in session.query(Policy).all()
        if policy.title.lower() in context.lower()
    ))

    return {
        "answer": answer,
        "provider": provider,
        "sources": sources,
        "context_found": bool(context)
    }
