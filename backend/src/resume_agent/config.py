from functools import lru_cache

from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    # LLM
    openai_api_key: SecretStr          # required
    openai_model: str = "gpt-4o-mini"

    # S3 (resume storage)
    aws_region: str = "ap-south-1"
    s3_bucket: str                     # required

    # Postgres (candidates table + chat memory)
    database_url: str = "postgresql://postgres:postgres@localhost:5432/resume_agent"

    # App
    max_upload_mb: int = 5


@lru_cache
def get_settings() -> Settings:
    # read settings once and reuse the same object everywhere
    return Settings()