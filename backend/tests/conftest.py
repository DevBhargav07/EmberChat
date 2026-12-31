"""Test bootstrap.

Everything is configured through environment variables *before* importing the
app, because app.config reads them at import time.
"""

import os
import pathlib
import sys

BACKEND_DIR = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND_DIR))

# Default to SQLite. The CI Postgres job sets a real Postgres URL instead.
os.environ.setdefault("DATABASE_URL", "sqlite+aiosqlite:///./test_ci.db")
os.environ["SECRET_KEY"] = "ci-only-secret-key-0123456789abcdef0123456789"
# Default to no Redis (database path). The CI cache job sets a real URL instead.
os.environ.setdefault("REDIS_URL", "")
os.environ["DATABASE_POOL_SIZE"] = "0"
os.environ["CORS_ORIGINS"] = "http://testserver,http://localhost:5173"
# Keep test output clean; tests that check log format build it directly.
os.environ.setdefault("LOG_LEVEL", "WARNING")
os.environ.pop("VERCEL", None)

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app.main import app  # noqa: E402
from app.rate_limit import (  # noqa: E402
    login_limiter,
    password_reset_confirm_limiter,
    password_reset_limiter,
    register_limiter,
)


@pytest.fixture(scope="session")
def client():
    db_file = BACKEND_DIR / "test_ci.db"
    db_file.unlink(missing_ok=True)
    with TestClient(app) as test_client:
        yield test_client
    db_file.unlink(missing_ok=True)


@pytest.fixture(autouse=True)
def reset_rate_limiters():
    """Limiter state is process-global; keep tests independent."""
    login_limiter._hits.clear()
    register_limiter._hits.clear()
    password_reset_limiter._hits.clear()
    password_reset_confirm_limiter._hits.clear()
    yield
