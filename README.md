# Enterprise AI Employee Handbook — HCL Capital

A full-stack learning/demo project with React + TypeScript + Tailwind + Material UI dependencies, FastAPI, PostgreSQL, SQLAlchemy, JWT, role-based access, document upload/versioning, acknowledgements, audit logs and an LLM-backed handbook assistant using Ollama (local) or optional OpenAI.

> This is a portfolio/demo implementation. The included handbook and employee CSV are sample project data, not verified company policy or production employee records. Do not deploy with real personal data until security review is complete.

## 1. Requirements
- Docker Desktop (recommended), or Python 3.11+, Node.js 20+ and PostgreSQL 16
- For local AI: Ollama installed on your Mac

## 2. Run the complete app with Docker
From this folder:

```bash
cp .env.example .env
# Change SECRET_KEY in .env before using beyond local demo
docker compose up --build
```

Open:
- Frontend: http://localhost:5173
- API docs: http://localhost:8000/docs
- Health: http://localhost:8000/api/health

Demo admin login:
- Email: `admin@hclcapital.local`
- Password: `Admin@123`

The backend creates the admin and imports the included sample employee CSV on first startup. Imported demo employee password: `Welcome@123`.

## 3. Enable the local LLM (Ollama)
Install Ollama from https://ollama.com/download, then in a Mac Terminal run:

```bash
ollama pull llama3.2:3b
ollama run llama3.2:3b
```

Keep Ollama running. The Docker backend reaches it through `host.docker.internal:11434`. Restart the app if needed. The assistant retrieves relevant passages from uploaded handbook documents and sends those passages with the question to the model. If Ollama is unavailable, the API returns a clear connection message and any matching handbook text it found.

### Optional OpenAI
Add your own key to `.env`:

```env
OPENAI_API_KEY=your_real_api_key_here
OPENAI_MODEL=gpt-4o-mini
```

Never commit `.env` or expose an API key in frontend code. OpenAI API usage may incur charges.

## 4. Features
- JWT login and bcrypt password hashing
- Admin, HR and Employee roles (backend RBAC)
- Employee directory; Admin/HR create and update; Admin deactivates
- PDF/TXT handbook upload, extracted text and version numbering
- Handbook-aware LLM Q&A with retrieved context and source title
- Voice assistant: microphone speech-to-text input and spoken AI answers using browser Web Speech APIs (Chrome/Edge recommended)
- HCL wordmark image supplied for the project login and sidebar branding
- Employee policy acknowledgement tracking
- Dashboard metrics and department summary
- Admin/HR audit log viewer
- PostgreSQL + SQLAlchemy; SQLite fallback for simple local backend runs; Alembic migration environment included
- Docker Compose environment

## 5. Voice assistant
Open **AI Handbook Assistant** in the portal. Select the microphone button and speak your question; the recognized words appear in the input box. Submit the question to the LLM, and the answer is read aloud while **Voice on** is enabled. Use the Voice on/off control to mute spoken answers. This uses the browser's speech recognition and speech synthesis support; microphone permission and an internet connection may be required by the browser. Google Chrome or Microsoft Edge is recommended.

## 6. API quick reference
`POST /api/auth/login` (OAuth2 form fields: username=email, password), `GET /api/auth/me`, `GET /api/dashboard`, `GET/POST /api/employees`, `PUT/DELETE /api/employees/{id}`, `GET /api/policies`, `POST /api/policies/upload`, `POST /api/policies/{id}/acknowledge`, `POST /api/assistant/chat`, `GET /api/audit-logs`.

## 7. Current implementation scope and limitations
- The UI includes login, dashboard, employee directory (read-only), handbook document upload/listing, acknowledgement actions, AI assistant with voice input/output, and audit log viewing.
- Admin/HR employee create/update and Admin deactivation are available through the FastAPI endpoints in Swagger `/docs`; a full employee CRUD screen is not included yet.
- Alembic configuration is included, but the demo initializes tables with SQLAlchemy `create_all`; there is no committed migration revision yet.
- The HCL wordmark asset is the image supplied for this project. This is a student portfolio/demo and is not an official HCL Capital product or endorsement.
- The included handbook and employee records are sample data. They are not verified company policy or real employee records.
- This archive has passed ZIP integrity checking and Python syntax compilation. A complete Docker deployment and frontend production build could not be run in the packaging environment because Docker was unavailable and npm dependencies could not be downloaded. Run the steps below on your Mac and resolve any machine-specific setup issues before presenting it as fully tested.
- Before production: replace demo credentials and secrets, add password reset and rate limiting, enforce stricter role/ownership checks, add file size/type scanning, backups, HTTPS, automated tests, and formal Alembic migrations.
