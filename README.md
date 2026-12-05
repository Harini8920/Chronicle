# CHRONICLE
**Club Documentation & Intelligence Platform**

A multi-user event documentation platform for the AR/VR Club. Includes event drafting, approval workflow, leadership profile management, soft-delete/restore, PDF/DOCX export, and dark/light mode.

## Stack
- React + Vite frontend
- FastAPI backend
- SQLite by default (easy local start); PostgreSQL URL supported through `DATABASE_URL`
- Local file storage by default; configure persistent storage for deployment
- ReportLab + python-docx for document generation

## Quick start (Windows)
1. Install Python 3.11+ and Node.js 20+.
2. Open this folder in VS Code.
3. Backend:
   ```powershell
   cd backend
   py -m venv .venv
   .venv\Scripts\activate
   pip install -r requirements.txt
   copy .env.example .env
   uvicorn app.main:app --reload --port 8000
   ```
4. Frontend (new terminal):
   ```powershell
   cd frontend
   npm install
   copy .env.example .env
   npm run dev
   ```
5. Open http://localhost:5173

## First login
The backend creates an initial admin account from `.env`:
- Email: `admin@chronicle.local`
- Password: `ChangeMe123!`

Change `ADMIN_EMAIL` and `ADMIN_PASSWORD` before first production launch. Change the JWT secret too.

## Deploy
- Push this folder to GitHub.
- Create a Render **Web Service** using the repository root.
- Build command: `pip install -r backend/requirements.txt && cd frontend && npm install && npm run build`
- Start command: `cd backend && uvicorn app.main:app --host 0.0.0.0 --port $PORT`
- Add a Render persistent disk mounted at `/var/data`.
- Environment variables:
  - `DATABASE_URL=sqlite:////var/data/chronicle.db`
  - `UPLOAD_DIR=/var/data/uploads`
  - `FRONTEND_DIST=../frontend/dist`
  - `JWT_SECRET` = long random secret
  - `ADMIN_EMAIL`, `ADMIN_PASSWORD`
- For production, use HTTPS and a strong unique admin password.

The included `render.yaml` provides a starting blueprint. Confirm the persistent disk and environment variables in Render before deploying.

## Important master-PDF workflow
Upload the existing 49-page `AR-VR Club All Reports.pdf` in **Settings → Master PDF**. Keep the original untouched. This starter stores it as the protected source and records new events separately. The export engine generates a fresh cover/index and newly authored event pages; preserving the exact visual appearance and page ranges of every legacy page requires a page-by-page template mapping of the original PDF. Do not assume a generic PDF-to-DOCX conversion will preserve the original layout.

## Roles
- Admin: manage users, approve/reject, delete/restore any event, manage master profile and exports.
- Editor: create/edit own events and submit for approval.
- Viewer: view approved events and download available exports.

## Notes
- This is a working starter, not a finished replica of the legacy PDF's exact 49-page design.
- AI-assisted writing is represented by an approval-ready workflow placeholder; connect an AI provider only after adding an API key and explicit approval controls.
- Configure backups for `/var/data`; a persistent disk is not a backup.
