# AI Services Monorepo

Self-hosted, GitOps-managed platform for AI agents and messaging workflows.

## Services

| Service | Description | Port |
|---------|-------------|------|
| `gateway` | OpenClaw-inspired messaging gateway | 8000 |
| `ai-agent` | LangGraph AI agent with PostgreSQL memory | 8001 |
| `n8n` | Workflow automation | 5678 |
| `postgres` | Shared database | 5432 |
| `tailscale` | Subnet router for remote access | host |

## Quick Start

```bash
cp .env.example .env
# Fill in required secrets in .env

docker compose up -d
```

### Local dev (builds images from source, exposes ports)

```bash
docker compose up -d          # uses docker-compose.override.yml automatically
curl http://localhost:8000/health
```

## Gateway Architecture

The gateway normalises messages from all platforms into `EventEnvelope` objects and routes them to sinks:

```
Platform webhook → Adapter → EventBus → Router → Sinks (n8n, ai-agent)
                                       ↘ WebSocket /ws/events
```

### Supported Platforms
- **Telegram** — HMAC webhook verification
- **Discord** — Gateway mode (bot token, no public endpoint) or webhook mode
- **WeChat/WeCom** — XML + ECHOSTR challenge
- **Feishu (Lark)** — AES event decryption + URL verification + webhook signature validation

For international Lark tenants, set `FEISHU_DOMAIN=lark` in `.env`.

### Discord Quick Setup (Linux-friendly)

Use gateway mode to avoid exposing a public interactions URL:

```env
DISCORD_MODE=gateway
DISCORD_BOT_TOKEN=...
DISCORD_APPLICATION_ID=...
```

Then restart gateway:

```bash
docker compose restart gateway
curl http://localhost:8000/health
```

If you need Discord webhooks instead, set `DISCORD_MODE=webhook` and configure the interactions endpoint URL to `/adapters/discord/webhook`.

### Outbound API

Any service can reply to any channel:

```bash
curl -X POST http://localhost:8000/outbound/send \
  -H 'Content-Type: application/json' \
  -d '{"source":"telegram","channel_id":"123456","text":"Hello!"}'
```

### WebSocket Event Stream

```bash
wscat -c ws://localhost:8000/ws/events

# Filter to telegram commands only:
{"type":"filter","sources":["telegram"],"event_types":["command"]}
```

## CI/CD

Push to `main` → GitHub Actions builds images → pushes to `ghcr.io` → deploys via Tailscale SSH.

### Required GitHub Secrets

| Secret | Description |
|--------|-------------|
| `DEPLOY_HOST` | Tailscale hostname of the server |
| `DEPLOY_USER` | SSH username |
| `DEPLOY_SSH_KEY` | SSH private key |
| `TS_OAUTH_CLIENT_ID` | Tailscale OAuth client ID (for CI runner) |
| `TS_OAUTH_SECRET` | Tailscale OAuth secret |

## Server Setup

```bash
# On the server
mkdir -p /opt/my_services
cd /opt/my_services
git clone <repo> .
cp .env.example .env
# Edit .env with production secrets
docker compose up -d
```

Enable Tailscale subnet routes on your Tailscale admin console after first run.
