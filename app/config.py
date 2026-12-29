from functools import lru_cache

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")
    database_url: str = "postgresql+asyncpg://postgres:postgres@localhost:5432/company_intelligence"
    google_sheet_id: str = ""
    google_worksheet_name: str = "Sheet1"
    google_service_account_json: str = ""
    google_service_account_file: str = ""
    llm_provider: str = "groq"
    llm_api_key: str = ""
    llm_model: str = ""
    pipeline_api_key: str = ""
    enable_internal_scheduler: bool = False
    schedule_cron: str = "0 */6 * * *"
    schedule_interval_seconds: int = Field(default=0, ge=0)
    request_timeout_seconds: int = 20


@lru_cache
def get_settings() -> Settings:
    return Settings()
