# EmberChat

A full-stack real-time chat application built to practice backend architecture, system design, authentication, authorization, database modeling, and modern frontend development.

**Live demo:** https://project-chat-app-alpha.vercel.app

## Overview

EmberChat uses a FastAPI backend and a React/Vite frontend. The backend provides REST APIs and WebSocket endpoints for authentication, users, permissions, groups, conversations, messages, and real-time chat. PostgreSQL is used in production, with SQLAlchemy/Alembic handling database access and migrations.

## Features

### Authentication and authorization

- User registration and login
- JWT-based authentication
- Password hashing with Argon2
- Role and permission-based access control
- Active and superuser status checks
- Group and permission management

### Real-time messaging

- WebSocket chat connections
- Multiple conversation and chat room support
- Message sending and retrieval
- Temporary message expiration support
- Message-level and room-level visibility controls
- Real-time connection and participant management

### Database and backend architecture

- FastAPI with asynchronous request handling
- SQLAlchemy async models and queries
- PostgreSQL/asyncpg database support
- SQLite support for local development
- Alembic schema migrations
- Pydantic request and response validation
- Redis integration for caching and chat-related state
- REST route modules for authentication, users, groups, permissions, and chat

### Frontend

- React 19
- Vite 8
- React Router
- Axios API integration
- Tailwind CSS 4
- Radix UI and Lucide components
- Sonner notifications
- WebSocket hooks and chat context

## Tech Stack

### Backend

- Python 3.10+
- FastAPI
- SQLAlchemy async
- Asyncpg
- PostgreSQL
- SQLite
- Redis
- Alembic
- Pydantic
- Python-JOSE
- Passlib and Argon2
- Uvicorn
- UV

### Frontend

- JavaScript
- React
- Vite
- Tailwind CSS
- React Router
- Axios
- Radix UI
- Lucide React
- Sonner

### Deployment

- Vercel for frontend and serverless API deployment
- PostgreSQL-compatible production database

## Project Structure

```text
EmberChat/
├── api/
│   └── index.py             # Vercel API entry point
├── backend/
│   ├── app/
│   │   ├── auth/            # Authentication dependencies and utilities
│   │   ├── routers/         # API route modules
│   │   ├── services/        # Backend service logic
│   │   ├── cache.py         # Cache and Redis helpers
│   │   ├── chat_manager.py  # WebSocket connection management
│   │   ├── main.py          # FastAPI application
│   │   ├── models.py        # SQLAlchemy models
│   │   ├── schemas.py       # Pydantic schemas
│   │   └── database.py      # Database configuration
│   ├── alembic/             # Database migrations
│   ├── pyproject.toml       # Backend dependencies and metadata
│   └── uv.lock              # Locked Python dependencies
├── frontend/
│   ├── src/
│   │   ├── api/             # API client modules
│   │   ├── components/      # Reusable UI components
│   │   ├── context/         # React application context
│   │   ├── hooks/           # Reusable React hooks
│   │   ├── pages/           # Application pages
│   │   └── styles/          # Additional styles
│   ├── package.json
│   └── vite.config.js
├── requirements.txt         # Root Python dependencies
└── vercel.json              # Vercel build and routing configuration
```

## Prerequisites

- Python 3.10 or newer
- Node.js 18 or newer
- npm
- PostgreSQL, or SQLite for a local setup
- Redis if Redis-backed features are enabled
- Optional: UV for Python environment and dependency management

## Clone the Repository

```bash
git clone https://github.com/DevBhargav07/EmberChat.git
cd EmberChat
```

## Backend Setup

```bash
cd backend
cp ../.env.example .env
uv sync
uv run uvicorn app.main:app --reload --port 8000
```

The `.env.example` file is not currently present in the repository. Create a `.env` file inside `backend/` manually using the variables below.

The backend API is available at:

```text
http://localhost:8000
```

Interactive API documentation is available at:

```text
http://localhost:8000/docs
```

### Environment Variables

Configure the backend with a `.env` file. Typical settings include:

```env
DATABASE_URL=postgresql+asyncpg://username:password@localhost:5432/emberchat
SECRET_KEY=replace-with-a-long-random-secret
CORS_ORIGINS=http://localhost:5173
<<<<<<< HEAD
REDIS_URL=redis://localhost:6379/0
=======
FRONTEND_URL=http://localhost:5173
# Optional: SMTP settings for password reset emails (see Email setup below)
>>>>>>> dev-1
```

Check `backend/app/config.py` and `backend/app/database.py` to confirm the exact variable names used in the current implementation.

### Run with pip

```bash
cd backend
python -m venv .venv

# macOS/Linux
source .venv/bin/activate

# Windows
.venv\Scripts\activate

pip install -r ../requirements.txt
uvicorn app.main:app --reload --port 8000
```

### Database Migrations

From the `backend` directory:

```bash
alembic revision --autogenerate -m "describe the change"
alembic upgrade head
```

<<<<<<< HEAD
## Frontend Setup
=======
### Email setup (password reset links)

The backend sends password reset emails with SMTP. Copy the example file
`backend/.env.example` to `backend/.env` and set these values:

```env
SMTP_HOST=smtp.gmail.com
SMTP_PORT=587
SMTP_USE_TLS=true
SMTP_USERNAME=you@gmail.com
SMTP_PASSWORD=your-google-app-password
MAIL_FROM=you@gmail.com
FRONTEND_URL=https://your-frontend-url
```

- `SMTP_HOST` and `MAIL_FROM` turn email sending on. When both are set, the
  reset email is sent and the link is never returned by the API.
- For Gmail, turn on 2-Step Verification and create a **Google App Password**.
  Use that 16-character password for `SMTP_PASSWORD`, not the normal account
  password.
- Port `465` uses SSL; port `587` uses STARTTLS when `SMTP_USE_TLS=true`.
- `FRONTEND_URL` is the public frontend address. The reset link in the email
  points to `<FRONTEND_URL>/reset-password?token=...`.
- For local testing without SMTP, set `EXPOSE_PASSWORD_RESET_LINK=true` and
  leave SMTP empty. The reset page opens directly. Keep this `false` in
  production.
- On Vercel, add the same values in the project **Settings → Environment
  Variables**, then redeploy.

### 3. Frontend Setup
>>>>>>> dev-1

Open a separate terminal:

```bash
cd frontend
npm install
npm run dev
```

The frontend is available at:

```text
http://localhost:5173
```

### Frontend Scripts

```bash
npm run dev      # Start the Vite development server
npm run build    # Build for production
npm run preview  # Preview the production build
npm run lint     # Run Oxlint
```

## Vercel Deployment

The repository includes `vercel.json` for a combined deployment:

- Builds the React application from `frontend/`
- Outputs the build to `frontend/dist`
- Routes `/api/*` requests to `api/index.py`
- Rewrites non-API routes to `frontend/dist/index.html`

The production environment must provide the backend database and secret configuration variables used by `backend/app/config.py`.

For a Vercel deployment, also ensure the production database and Redis services allow connections from Vercel.

## API and WebSocket Flow

```text
React frontend
     ↓ REST or WebSocket request
FastAPI application
     ↓
Authentication and authorization dependencies
     ↓
Business services and chat manager
     ↓
SQLAlchemy async models
     ↓
PostgreSQL or SQLite
```

The backend exposes interactive REST documentation through FastAPI's Swagger UI. WebSocket routes should be used through the frontend hooks and chat context rather than as standalone REST requests.

## Development Notes

This repository is a learning project for exploring:

- Async Python APIs
- JWT authentication
- Role-based and permission-based authorization
- SQLAlchemy and Alembic
- PostgreSQL data modeling
- Redis-backed application state
- WebSocket connection management
- React state and routing
- Full-stack deployment

## Learning Documentation

Additional implementation notes are available in:

- `learning.md`
- `frontend/README.md`

## Known Improvements

Possible future improvements include:

- Automated API and frontend test suites
- Docker Compose for local services
- CI/CD workflows
- Improved WebSocket reconnection handling
- Message read receipts and notifications
- Pagination and filtering refinements
- API rate limiting
- Production logging and metrics
- Expanded deployment documentation

## Author

Developed by [DevBhargav07](https://github.com/DevBhargav07).
