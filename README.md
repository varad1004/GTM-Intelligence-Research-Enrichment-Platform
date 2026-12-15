# Outmate.ai — Evidence-Backed B2B GTM Research & Enrichment Workspace

A compact, reliable, evidence-backed B2B company research and enrichment workspace built for the Outmate.ai AI Engineer Intern assessment.

> **Current status:** Phases 0–9 Complete (Full-stack evidence-backed GTM research, deterministic scoring, async enrichment with safe retries, React workspace UI, CSV export, evaluation harness, and 49+ automated tests).

## Tech Stack

- **Frontend:** React 19, TypeScript, Vite (managed with Node.js & npm)
- **Backend:** Python 3.12, FastAPI, Pydantic v2, pydantic-settings, SQLAlchemy 2.0, psycopg v3, Pytest (managed inside `backend/venv`)
- **Database:** SQLite for quick local development; PostgreSQL via `DATABASE_URL` for production

---

## Local Setup & Run Instructions

### 1. Environment Variables

Copy `.env.example` to `.env` at the repository root (and optionally `frontend/.env` if overriding `VITE_API_BASE_URL`):

**Windows PowerShell:**
```powershell
Copy-Item .env.example .env
```

**macOS / Linux:**
```bash
cp .env.example .env
```

Never commit `.env` or API keys. Demo mode works out of the box with `DEMO_MODE=true` and `LLM_API_KEY` empty.

---

### 2. Backend Setup (Python Virtual Environment)

All Python dependencies live exclusively inside `backend/venv`. Do not install project packages globally.

**Windows PowerShell:**
```powershell
cd backend
python -m venv venv
.\venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
pip install -r requirements.txt
```

**macOS / Linux:**
```bash
cd backend
python3 -m venv venv
source venv/bin/activate
python -m pip install --upgrade pip
pip install -r requirements.txt
```

#### Run the Backend Server (from `backend/` with venv active)
```powershell
uvicorn app.main:app --reload --host 127.0.0.1 --port 8000
```

- Health endpoint: `http://127.0.0.1:8000/api/health`
- Interactive OpenAPI docs: `http://127.0.0.1:8000/docs`
- API examples & error convention: [docs/api-examples.md](docs/api-examples.md)

#### Run Evaluation Harness (from `backend/` with venv active)
```powershell
python -m app.evaluation.run_eval
```
See [docs/architecture.md](docs/architecture.md), [docs/scoring.md](docs/scoring.md), and [docs/evaluation.md](docs/evaluation.md) for full details.

#### Initialize Database & Seed Deterministic Demo Corpus (from `backend/` with venv active)
```powershell
python -m app.database.seed
```
This creates all relational tables and idempotently upserts 20 demo companies, 34 demo people, 73 demo evidence records, and 26 positive/negative/ambiguous signals. Re-running it produces zero duplicates. See [docs/data-model.md](docs/data-model.md) for schema details.

---

### 3. Frontend Setup (Node.js & npm)

Frontend dependencies are managed separately via `npm` in `frontend/`.

```bash
cd frontend
npm install
npm run dev
```

- Frontend dev server: `http://localhost:5173`

#### Build Frontend for Production
```bash
cd frontend
npm run build
```

---

## Project Structure (Phase 1)

```text
outmate/
├── .env.example
├── .gitignore
├── README.md
├── backend/
│   ├── app/
│   │   ├── api/routes/health.py
│   │   ├── core/config.py
│   │   └── main.py
│   ├── tests/
│   │   └── test_health.py
│   └── requirements.txt
└── frontend/
    ├── src/
    │   ├── services/api.ts
    │   ├── types/api.ts
    │   ├── App.tsx
    │   └── main.tsx
    ├── index.html
    ├── package.json
    ├── tsconfig.json
    └── vite.config.ts
```

---

## Technical Decisions & AI Coding Disclosure

- **Why separate `backend/venv` and `frontend/node_modules`?** Isolates Python runtime dependencies from Node.js tooling so backend deployments remain lightweight and reproducible via `requirements.txt`.
- **Why `pydantic-settings`?** Centralizes configuration with strict type validation and safe defaults, keeping secrets out of source code and preventing accidental secret exposure in `/api/health`.
- **AI Coding Disclosure:** Developed phase-by-phase with Antigravity AI coding assistance; all architecture boundaries, dependency choices, environment configs, and verification tests were reviewed and executed locally.
