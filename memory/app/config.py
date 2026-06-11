from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        extra="ignore",
        case_sensitive=False,
    )

    database_url: str = "postgresql+asyncpg://appuser:changeme_app@postgres:5432/myservices"
    log_level: str = "info"

    # Retention: working memory older than this many days is eligible for cleanup
    working_memory_retention_days: int = 7


settings = Settings()
