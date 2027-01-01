import logging
from pathlib import Path
from typing import Optional
from pydantic import field_validator
from pydantic_settings import SettingsConfigDict, BaseSettings

BASE_DIR = Path(__file__).resolve().parent.parent

class Settings(BaseSettings):
    database_url: str
    secret_key: str
    cors_origins: str = "http://localhost:5173"
    redis_url: Optional[str] = None

    # Connection pooling. 0 disables the pool (one connection per request,
    # which is what serverless platforms need). Local dev / long-lived
    # processes should keep a pool so requests reuse connections.
    database_pool_size: int = 10
    database_max_overflow: int = 5

    # Logging and timing. See app/logging_config.py and docs/LOGGING.md.
    log_level: str = "INFO"
    log_format: str = "json"  # "json" for collectors, "text" for a terminal
    log_console_level: str = "INFO"  # what the terminal shows; files use log_level
    log_to_file: bool = True
    log_dir: str = "logs"  # relative paths are inside backend/
    log_file_max_mb: int = 10  # a file rotates when it reaches this size
    log_backup_count: int = 5  # old files kept per log
    log_sql: bool = False  # log every SQL statement at INFO (no parameters)
    slow_query_ms: float = 200
    slow_request_ms: float = 1000
    sql_query_warn_count: int = 10  # requests at or above this count log a warning

    # Mail delivery. See docs/MAIL-SYSTEM-PLAN.md and app/services/mail.py.
    # SMTP_HOST + MAIL_FROM are enough to enable email sending.
    frontend_url: str = "http://localhost:5173"
    mail_from: str = ""
    smtp_host: str = ""
    smtp_port: int = 587
    smtp_username: str = ""
    smtp_password: str = ""
    smtp_use_tls: bool = True

    # Password reset links.
    password_reset_expire_minutes: int = 30
    # Local development only: when no SMTP server is configured, return the
    # reset link in the API response so the reset page can be opened. Never
    # enable this in production.
    expose_password_reset_link: bool = False

    @field_validator("secret_key")
    @classmethod
    def _warn_weak_secret(cls, value: str) -> str:
        # A short HS256 key is brute-forceable. Do not hard-fail (that would
        # take down an existing deployment on upgrade), but make it loud.
        if len(value.encode()) < 32:
            logging.getLogger(__name__).warning(
                "SECRET_KEY is shorter than 32 bytes. Generate one with: openssl rand -hex 32"
            )
        return value

    model_config = SettingsConfigDict(
                    env_file=BASE_DIR / ".env",
                    env_file_encoding="utf-8",
                    extra="ignore")

settings = Settings()