# Image for the FastAPI backend. Build from the repository root:
#   docker build -t emberchat-api .
# Every setting comes from environment variables (see docs/CI-CD.md section 4).
FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /app

# A normal user, not root. If the app is ever broken into, the attacker
# does not own the container filesystem.
RUN useradd --create-home --uid 10001 appuser

# Requirements first, so a code change does not reinstall the packages.
COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt

COPY backend/ ./

USER appuser

EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=3s --start-period=10s --retries=3 \
  CMD python -c "import sys, urllib.request; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8000/chat/health', timeout=2).status == 200 else 1)"

# Apply pending migrations first, then start the server. 0.0.0.0, not
# 127.0.0.1: the port must be reachable from outside the container.
CMD ["sh", "-c", "alembic upgrade head && exec uvicorn app.main:app --host 0.0.0.0 --port 8000"]
