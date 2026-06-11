from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        extra="ignore",
        case_sensitive=False,
    )

    database_url: str = "postgresql+asyncpg://appuser:changeme_app@postgres:5432/myservices"
    gateway_url: str = "http://gateway:8000"
    workers_url: str = "http://workers:8001"
    log_level: str = "info"
    reset_state_on_startup: bool = False

    # LLM provider keys (same env vars as all other services)
    anthropic_api_key: str = ""
    google_api_key: str = ""
    openai_api_key: str = ""

    # How long to wait for user approval of global decomposition before auto-proceeding (seconds)
    orchestrator_approval_timeout_seconds: int = 300

    # Per-division approval timeout override (seconds); 0 = use global default
    division_approval_timeout_seconds: int = 0

    # Internal orchestrator task-bus monitor to Discord
    orchestrator_task_bus_monitor_enabled: bool = True
    orchestrator_task_bus_monitor_channel_name: str = "agent-bus-monitor"


settings = Settings()
