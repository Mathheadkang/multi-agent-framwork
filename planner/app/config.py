from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        extra="ignore",
        case_sensitive=False,
    )

    anthropic_api_key: str = ""
    openai_api_key: str = ""
    google_api_key: str = ""

    database_url: str = "postgresql+asyncpg://appuser:changeme_app@postgres:5432/myservices"
    gateway_url: str = "http://gateway:8000"
    orchestrator_url: str = "http://orchestrator:8003"
    log_level: str = "info"
    reset_state_on_startup: bool = False

    # Telegram supergroup for forum topics (planning sessions)
    # Set to the chat_id of the supergroup (negative number)
    telegram_forum_chat_id: str = ""


settings = Settings()
