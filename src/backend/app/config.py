"""Application configuration loaded from .env file."""
from functools import lru_cache
from pydantic_settings import BaseSettings


class Settings(BaseSettings):
    app_name: str = "TechBit Manufacturing AI"
    app_env: str = "development"
    app_debug: bool = False
    secret_key: str = "change-this-to-a-random-secret-key-in-production"
    database_url: str = "sqlite:///./techbit.db"
    access_token_expire_minutes: int = 30
    algorithm: str = "HS256"
    default_currency: str = "MYR"
    default_timezone: str = "Asia/Kuala_Lumpur"
    ai_provider: str = "none"
    ai_api_key: str = ""
    ai_model: str = ""
    ai_base_url: str = ""
    ocr_provider: str = "glm_ocr"
    ollama_url: str = "http://127.0.0.1:11434"
    ollama_model: str = "qwen2.5:1.5b"
    glm_ocr_model: str = "glm-ocr:q8_0"
    match_tolerance_pct: float = 0.02
    match_tolerance_abs: float = 25.00
    host: str = "127.0.0.1"
    port: int = 8000

    class Config:
        env_file = ".env"
        env_file_encoding = "utf-8"


@lru_cache
def get_settings() -> Settings:
    return Settings()


settings = get_settings()
