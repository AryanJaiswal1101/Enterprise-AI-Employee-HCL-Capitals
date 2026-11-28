import os, csv, shutil, hashlib, datetime, requests
from pathlib import Path
from typing import Optional
from fastapi import FastAPI, Depends, HTTPException, UploadFile, File
from fastapi.middleware.cors import CORSMiddleware
from fastapi.security import OAuth2PasswordBearer, OAuth2PasswordRequestForm
from pydantic import BaseModel, EmailStr
from sqlalchemy import create_engine, Column, Integer, String, Boolean, DateTime, Text, ForeignKey
from sqlalchemy.orm import declarative_base, sessionmaker, Session, relationship
from passlib.context import CryptContext
from jose import jwt, JWTError
from pypdf import PdfReader

BASE = Path(__file__).resolve().parent.parent
DATABASE_URL = os.getenv('DATABASE_URL', 'sqlite:///./employee_handbook.db')
connect_args = {'check_same_thread': False} if DATABASE_URL.startswith('sqlite') else {}
engine = create_engine(DATABASE_URL, connect_args=connect_args, pool_pre_ping=True)
SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)
Base = declarative_base()
SECRET_KEY = os.getenv('SECRET_KEY', 'change-this-secret-before-production')
ALGORITHM = 'HS256'
OLLAMA_URL = os.getenv('OLLAMA_URL', 'http://host.docker.internal:11434')
OLLAMA_MODEL = os.getenv('OLLAMA_MODEL', 'llama3.2:3b')
OPENAI_API_KEY = os.getenv('OPENAI_API_KEY', '')
pwd = CryptContext(schemes=['bcrypt'], deprecated='auto')
oauth = OAuth2PasswordBearer(tokenUrl='/api/auth/login')

class User(Base):
    __tablename__='users'
    id=Column(Integer, primary_key=True); name=Column(String(120), nullable=False); email=Column(String(180), unique=True, index=True, nullable=False)
    password_hash=Column(String(255), nullable=False); role=Column(String(30), default='employee'); department=Column(String(100), default='General'); is_active=Column(Boolean, default=True)
    created_at=Column(DateTime, default=datetime.datetime.utcnow)
class Policy(Base):
    __tablename__='policies'
    id=Column(Integer, primary_key=True); title=Column(String(250), nullable=False); filename=Column(String(255)); content=Column(Text, default=''); version=Column(Integer, default=1); uploaded_by=Column(Integer, ForeignKey('users.id')); created_at=Column(DateTime, default=datetime.datetime.utcnow)
class Acknowledgement(Base):
    __tablename__='acknowledgements'
    id=Column(Integer, primary_key=True); user_id=Column(Integer, ForeignKey('users.id')); policy_id=Column(Integer, ForeignKey('policies.id')); acknowledged_at=Column(DateTime, default=datetime.datetime.utcnow)
class AuditLog(Base):
    __tablename__='audit_logs'
    id=Column(Integer, primary_key=True); user_id=Column(Integer, ForeignKey('users.id')); action=Column(String(180)); details=Column(Text); created_at=Column(DateTime, default=datetime.datetime.utcnow)
Base.metadata.create_all(bind=engine)

app=FastAPI(title='Enterprise AI Employee Handbook API', version='2.0.0')
app.add_middleware(CORSMiddleware, allow_origins=os.getenv('CORS_ORIGINS','http://localhost:5173').split(','), allow_credentials=True, allow_methods=['*'], allow_headers=['*'])

def db():
    s=SessionLocal()
    try: yield s
    finally: s.close()
def log(db, user, action, details=''):
    db.add(AuditLog(user_id=user.id, action=action, details=details)); db.commit()
def token_for(user): return jwt.encode({'sub':str(user.id),'exp':datetime.datetime.utcnow()+datetime.timedelta(hours=12)}, SECRET_KEY, algorithm=ALGORITHM)
def current_user(token:str=Depends(oauth), db:Session=Depends(db)):
    try: uid=int(jwt.decode(token, SECRET_KEY, algorithms=[ALGORITHM])['sub'])
    except Exception: raise HTTPException(401,'Invalid or expired token')
    user=db.get(User,uid)
    if not user or not user.is_active: raise HTTPException(401,'User not found or inactive')
    return user
def roles(*allowed):
    def check(user:User=Depends(current_user)):
        if user.role not in allowed: raise HTTPException(403,'You do not have permission for this action')
        return user
    return check

class UserIn(BaseModel): name:str; email:EmailStr; password:str; role:str='employee'; department:str='General'
class UserOut(BaseModel): id:int; name:str; email:str; role:str; department:str; is_active:bool
class ChatIn(BaseModel): question:str

@app.on_event('startup')
def seed():
    s=SessionLocal()
    try:
        if not s.query(User).filter_by(email='admin@hclcapital.local').first():
            s.add(User(name='System Admin',email='admin@hclcapital.local',password_hash=pwd.hash('Admin@123'),role='admin',department='IT')); s.commit()
        if s.query(Policy).count()==0:
            f=BASE/'handbook'/'HCL_Capital_Employee_Handbook.txt'
            if f.exists(): s.add(Policy(title='HCL Capital Employee Handbook',filename=f.name,content=f.read_text(errors='ignore'),version=1)); s.commit()
        csv_path=BASE/'data'/'employees.csv'
        if csv_path.exists() and s.query(User).count()==1:
            with csv_path.open(newline='',encoding='utf-8-sig') as fh:
                for row in csv.DictReader(fh):
                    name=row.get('name') or row.get('Name') or 'Employee'; email=row.get('email') or row.get('Email')
                    if email and not s.query(User).filter_by(email=email).first():
                        s.add(User(name=name,email=email,password_hash=pwd.hash('Welcome@123'),role='employee',department=row.get('department') or row.get('Department') or 'General'))
                s.commit()
    finally: s.close()

@app.get('/api/health')
def health():
    llm='openai' if OPENAI_API_KEY else 'ollama'
    return {'status':'ok','llm_provider':llm,'llm_model':OLLAMA_MODEL if llm=='ollama' else 'OpenAI','database':'configured'}
@app.post('/api/auth/login')
def login(form:OAuth2PasswordRequestForm=Depends(), db:Session=Depends(db)):
    u=db.query(User).filter_by(email=form.username.lower()).first()
    if not u or not pwd.verify(form.password,u.password_hash): raise HTTPException(401,'Incorrect email or password')
    return {'access_token':token_for(u),'token_type':'bearer','user':{'id':u.id,'name':u.name,'email':u.email,'role':u.role,'department':u.department}}
@app.get('/api/auth/me')
def me(u:User=Depends(current_user)): return {'id':u.id,'name':u.name,'email':u.email,'role':u.role,'department':u.department}
@app.get('/api/dashboard')
def dashboard(u:User=Depends(current_user), db:Session=Depends(db)):
    return {'employees':db.query(User).count(),'policies':db.query(Policy).count(),'acknowledgements':db.query(Acknowledgement).filter_by(user_id=u.id).count(),'my_role':u.role,'departments':[{ 'department':d, 'count':c } for d,c in db.query(User.department, __import__('sqlalchemy').func.count(User.id)).group_by(User.department).all()]}
@app.get('/api/employees',response_model=list[UserOut])
def employees(u:User=Depends(current_user),db:Session=Depends(db)):
    return db.query(User).order_by(User.name).all()
@app.post('/api/employees',response_model=UserOut)
def add_employee(data:UserIn,u:User=Depends(roles('admin','hr')),db:Session=Depends(db)):
    if data.role not in ('admin','hr','employee'): raise HTTPException(400,'Invalid role')
    if db.query(User).filter_by(email=data.email).first(): raise HTTPException(409,'Email already exists')
    x=User(name=data.name,email=data.email,password_hash=pwd.hash(data.password),role=data.role,department=data.department); db.add(x); db.commit(); db.refresh(x); log(db,u,'employee_created',x.email); return x
@app.put('/api/employees/{uid}',response_model=UserOut)
def update_employee(uid:int,data:UserIn,u:User=Depends(roles('admin','hr')),db:Session=Depends(db)):
    x=db.get(User,uid)
    if not x: raise HTTPException(404,'Employee not found')
    x.name=data.name; x.email=data.email; x.role=data.role; x.department=data.department
    if data.password: x.password_hash=pwd.hash(data.password)
    db.commit(); db.refresh(x); log(db,u,'employee_updated',x.email); return x
@app.delete('/api/employees/{uid}')
def delete_employee(uid:int,u:User=Depends(roles('admin')),db:Session=Depends(db)):
    x=db.get(User,uid)
    if not x: raise HTTPException(404,'Employee not found')
    if x.id==u.id: raise HTTPException(400,'You cannot delete your own account')
    x.is_active=False; db.commit(); log(db,u,'employee_deactivated',x.email); return {'message':'Employee deactivated'}
@app.get('/api/policies')
def policies(u:User=Depends(current_user),db:Session=Depends(db)):
    rows=db.query(Policy).order_by(Policy.created_at.desc()).all()
    return [{'id':p.id,'title':p.title,'filename':p.filename,'version':p.version,'created_at':p.created_at.isoformat(),'acknowledged':bool(db.query(Acknowledgement).filter_by(user_id=u.id,policy_id=p.id).first())} for p in rows]
@app.post('/api/policies/upload')
def upload_policy(file:UploadFile=File(...),u:User=Depends(roles('admin','hr')),db:Session=Depends(db)):
    if not file.filename.lower().endswith(('.pdf','.txt')): raise HTTPException(400,'Only PDF and TXT files are supported')
    dest=BASE/'uploads'; dest.mkdir(exist_ok=True); safe=f'{int(datetime.datetime.utcnow().timestamp())}_{Path(file.filename).name}'; path=dest/safe
    with path.open('wb') as out: shutil.copyfileobj(file.file,out)
    try:
        content='\n'.join(p.extract_text() or '' for p in PdfReader(str(path)).pages) if safe.lower().endswith('.pdf') else path.read_text(errors='ignore')
    except Exception as e: path.unlink(missing_ok=True); raise HTTPException(400,f'Could not read document: {e}')
    old=db.query(Policy).filter_by(title=Path(file.filename).stem).order_by(Policy.version.desc()).first(); version=(old.version+1) if old else 1
    p=Policy(title=Path(file.filename).stem,filename=safe,content=content,version=version,uploaded_by=u.id); db.add(p); db.commit(); db.refresh(p); log(db,u,'policy_uploaded',safe); return {'id':p.id,'title':p.title,'version':p.version}
@app.post('/api/policies/{pid}/acknowledge')
def acknowledge(pid:int,u:User=Depends(current_user),db:Session=Depends(db)):
    if not db.get(Policy,pid): raise HTTPException(404,'Policy not found')
    if not db.query(Acknowledgement).filter_by(user_id=u.id,policy_id=pid).first(): db.add(Acknowledgement(user_id=u.id,policy_id=pid)); db.commit(); log(db,u,'policy_acknowledged',str(pid))
    return {'message':'Policy acknowledged'}
@app.get('/api/audit-logs')
def audit(u:User=Depends(roles('admin','hr')),db:Session=Depends(db)):
    return [{'id':x.id,'user_id':x.user_id,'action':x.action,'details':x.details,'created_at':x.created_at.isoformat()} for x in db.query(AuditLog).order_by(AuditLog.created_at.desc()).limit(200).all()]

def find_context(question, db):
    policies=db.query(Policy).all(); terms=[w.lower() for w in question.split() if len(w)>2]
    ranked=[]
    for p in policies:
        chunks=[p.content[i:i+1100] for i in range(0,len(p.content),850)]
        for chunk in chunks:
            score=sum(chunk.lower().count(t) for t in terms)
            if score: ranked.append((score,p.title,chunk))
    ranked.sort(reverse=True,key=lambda x:x[0])
    return '\n\n'.join(f'Source: {t}\n{c}' for _,t,c in ranked[:4])
@app.post('/api/assistant/chat')
def chat(data:ChatIn,u:User=Depends(current_user),db:Session=Depends(db)):
    if not data.question.strip(): raise HTTPException(400,'Enter a question')
    context=find_context(data.question,db)
    system='You are an employee handbook assistant. Answer only from the provided handbook context. If the answer is not present, clearly say you could not find it and suggest contacting HR. Do not invent company policies. Cite the source title when possible.'
    prompt=f'{system}\n\nHANDBOOK CONTEXT:\n{context or "No matching handbook passage found."}\n\nEMPLOYEE QUESTION: {data.question}'
    answer=None; provider='none'
    try:
        if OPENAI_API_KEY:
            r=requests.post('https://api.openai.com/v1/chat/completions',headers={'Authorization':f'Bearer {OPENAI_API_KEY}'},json={'model':os.getenv('OPENAI_MODEL','gpt-4o-mini'),'messages':[{'role':'system','content':system},{'role':'user','content':f'Context:\n{context}\n\nQuestion: {data.question}'}],'temperature':0.2},timeout=45); r.raise_for_status(); answer=r.json()['choices'][0]['message']['content']; provider='openai'
        else:
            r=requests.post(f'{OLLAMA_URL}/api/generate',json={'model':OLLAMA_MODEL,'prompt':prompt,'stream':False},timeout=90); r.raise_for_status(); answer=r.json().get('response','').strip(); provider='ollama'
    except Exception as e:
        answer=('I could not connect to the configured LLM. Start Ollama and download the model, or configure an OpenAI API key.\n\n' + ('Relevant handbook text:\n'+context[:1800] if context else 'No matching handbook passage was found.'))
    log(db,u,'assistant_question',data.question[:250])
    return {'answer':answer,'provider':provider,'sources':list(dict.fromkeys([p.title for p in db.query(Policy).all() if p.title.lower() in (context or '').lower()])),'context_found':bool(context)}
