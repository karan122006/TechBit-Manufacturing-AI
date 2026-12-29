"""Application configuration loaded from the environment (and a .env file in development)."""
from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

PLACEHOLDER_SECRET = "change-this-to-a-random-secret-key-in-production"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    app_name: str = "Eunomic"
    app_env: str = "development"
    app_debug: bool = False
    secret_key: str = PLACEHOLDER_SECRET
    database_url: str = "sqlite:///./techbit.db"
    access_token_expire_minutes: int = 30
    algorithm: str = "HS256"
    default_currency: str = "MYR"
    default_timezone: str = "Asia/Kuala_Lumpur"
    ai_provider: str = "none"
    ai_api_key: str = ""
    ai_model: str = ""
    ai_base_url: str = ""
    ocr_provider: str = "hybrid"
    ollama_url: str = "http://127.0.0.1:11434"
    ollama_model: str = "qwen2.5:1.5b"
    glm_ocr_model: str = "glm-ocr:q8_0"
    match_tolerance_pct: float = 0.02
    match_tolerance_abs: float = 25.00
    host: str = "127.0.0.1"
    port: int = 8000

    # Hosting
    # Where uploaded invoice files are kept. Empty = next to the SQLite file (local installs), or
    # ./uploads for any other database.
    upload_dir: str = ""
    # Browser origins allowed to call the API, comma-separated.
    cors_origins: str = "http://localhost:3000,http://127.0.0.1:3000"
    # Largest file accepted on upload, in megabytes.
    max_upload_mb: int = 10

    # Sign-in protection: this many failed sign-ins for one email (or from one address) inside the
    # window locks further attempts until the window passes.
    login_max_failures: int = 5
    login_window_minutes: int = 15
    # Password reset and invitation links
    password_reset_minutes: int = 60
    invite_days: int = 7
    public_app_url: str = "http://localhost:3000"

    # Outgoing email (password reset, invitations). Empty host = links are shown to admins instead.
    smtp_host: str = ""
    smtp_port: int = 587
    smtp_user: str = ""
    smtp_password: str = ""
    smtp_from: str = "Eunomic <no-reply@eunomic.example>"
    smtp_starttls: bool = True
    # Sign in with Google or Microsoft. Empty = that button is off. Redirect address to register with each:
    # {public_app_url}/api/v1/auth/oauth/google/callback (or /microsoft/callback)
    google_client_id: str = ""
    google_client_secret: str = ""
    microsoft_client_id: str = ""
    microsoft_client_secret: str = ""
    # Failed sign-ins from one network address inside the window before it must wait.
    login_max_failures_per_ip: int = 20
    # Any auth call (sign-in, sign-up, reset...) from one address per minute before it gets 429. 0 = off.
    auth_rate_limit_per_minute: int = 60

    # Batch invoice processing: "inline" runs in the API process after answering (local installs);
    # "worker" only queues, and `python -m app.worker` runs the jobs (hosted).
    job_runner: str = "inline"

    # Subscription: days of free trial for a new company, and days of grace after paid-until before
    # the company becomes read-only. Monthly price shown to customers.
    trial_days: int = 14
    grace_days: int = 7
    plan_price_usd: int = 300

    # MyInvois (LHDN e-invoicing). Empty client id = not connected.
    myinvois_env: str = "sandbox"  # sandbox | production
    myinvois_client_id: str = ""
    myinvois_client_secret: str = ""

    @property
    def is_production(self) -> bool:
        return self.app_env.strip().lower() in ("production", "prod")

    @property
    def is_sqlite(self) -> bool:
        return self.database_url.startswith("sqlite")

    @property
    def cors_origin_list(self) -> list[str]:
        return [o.strip() for o in self.cors_origins.split(",") if o.strip()]

    @property
    def uploads_root(self) -> Path:
        if self.upload_dir.strip():
            return Path(self.upload_dir.strip())
        if self.is_sqlite:
            return Path(self.database_url.replace("sqlite:///", "")).parent / "uploads"
        return Path("uploads")


def check_production_settings(s: "Settings") -> list[str]:
    """Problems that make the settings unsafe to run in production. Empty list = fine."""
    problems: list[str] = []
    if not s.is_production:
        return problems
    if s.secret_key == PLACEHOLDER_SECRET or len(s.secret_key) < 32:
        problems.append("SECRET_KEY must be set to a random value of at least 32 characters")
    if s.is_sqlite:
        problems.append("DATABASE_URL must point to PostgreSQL in production (SQLite is for local installs)")
    if s.app_debug:
        problems.append("APP_DEBUG must be false in production")
    if any(o.startswith("http://") and "localhost" not in o and "127.0.0.1" not in o for o in s.cors_origin_list):
        problems.append("CORS_ORIGINS must use https:// in production")
    return problems


@lru_cache
def get_settings() -> Settings:
    return Settings()


settings = get_settings()
