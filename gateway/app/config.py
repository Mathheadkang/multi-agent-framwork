from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    secret_key: str = "dev-secret-change-me"
    log_level: str = "info"
    reset_state_on_startup: bool = False

    # Tailscale — base URL of this machine on the Tailscale network
    # Used for webhook registration (Telegram, etc.) and internal service URLs.
    # Example: https://your-machine.tail6c059c.ts.net
    tailscale_base_url: str = ""

    # Telegram
    telegram_bot_token: str = ""
    telegram_webhook_secret: str = ""
    # Optional Telegram supergroup forum chat_id for routing DM conversations
    # into topics (for better multi-session visibility).
    telegram_forum_chat_id: str = ""

    # Discord
    discord_public_key: str = ""
    discord_bot_token: str = ""
    discord_application_id: str = ""
    discord_mode: str = "gateway"  # gateway | webhook | both
    # Per-agent/per-division monitoring channels
    discord_monitor_guild_id: str = ""
    discord_monitor_category_name: str = "AI Agents"
    # Re-sync Discord categories/channels every N seconds (0 disables periodic sync)
    discord_provision_sync_seconds: int = 300
    # Optional channel to mirror Telegram/planner output into Discord.
    discord_mirror_channel_id: str = ""
    # Optional channel to receive compact gateway EventBus monitor messages.
    discord_bus_monitor_channel_id: str = ""

    # Outbound streaming controls (chunked messages across adapters)
    stream_output_enabled: bool = True
    stream_chunk_size: int = 500
    stream_chunk_delay_ms: int = 120

    # WeChat
    wechat_token: str = ""
    wechat_encoding_aes_key: str = ""
    wechat_app_id: str = ""
    wechat_app_secret: str = ""
    wechat_agent_id: str = ""

    # Feishu (Lark)
    feishu_app_id: str = ""
    feishu_app_secret: str = ""
    feishu_domain: str = "feishu"  # feishu | lark | custom https://host
    feishu_verification_token: str = ""
    feishu_encrypt_key: str = ""

    # Downstream services
    # NOTE: agent_url is a legacy key name. It is used by gateway EventBus.run()
    # and expects an /events endpoint, which is provided by planner.
    agent_url: str = "http://planner:8002"
    planner_url: str = "http://planner:8002"
    workers_url: str = "http://workers:8001"
    orchestrator_url: str = "http://orchestrator:8003"


settings = Settings()
