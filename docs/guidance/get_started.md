# Getting Started

This guide walks through every step to get the platform running — from zero to a working deployment with messaging platforms connected, AI planning, and multi-agent task execution.

---

## What this platform is

A self-hosted **distributed AI operating system** that:

1. Receives messages from Telegram / Discord / WeChat / Feishu
2. Routes planning conversations to a dedicated Planner service
3. Decomposes approved plans into structured tasks via the Orchestrator
4. Executes tasks using specialist division agents (Workers)
5. Stores and retrieves memories across tasks via the Memory service
6. Sends replies and live progress updates back to the user

**The platform is not a chat system. It is a distributed AI OS where:**
- Users *plan* through Telegram conversations
- Approved plans become structured contracts
- The Orchestrator breaks them into division tasks
- Worker agents execute asynchronously, streaming progress to Discord

---

## Service map

| Service | Port | Role |
|---------|------|------|
| `gateway` | 8000 | Platform I/O, EventBus, message routing |
| `workers` | 8001 | Division agent execution — POST /task |
| `planner` | 8002 | Iterative planning conversations via Telegram |
| `orchestrator` | 8003 | Decomposes approved plans → dispatches tasks |
| `memory` | 8004 | Three-tier memory: working / knowledge / vector |
| `nocodb` | 8005 | Browser UI for all PostgreSQL tables |
| `postgres` | 5432 | Shared database |

---

## Prerequisites

- Docker + Docker Compose v2 (`docker compose`, not `docker-compose`)
- A Linux server or VM for production (a $5 VPS is fine)
- Tailscale account for remote access (recommended — no public ports needed)
- At least one LLM API key: Anthropic, Google, or OpenAI
- Accounts on whichever chat platforms you want to connect

---

## Step 1 — Local development setup

### 1.1 Copy and fill the env file

```bash
cp .env.example .env
```

Minimum fields to start locally:

```env
POSTGRES_PASSWORD=pick-any-strong-password
APP_DB_PASSWORD=pick-any-strong-password
GATEWAY_SECRET_KEY=any-random-string
GHCR_OWNER=your-github-username

# At least one LLM key (first key found wins — see LLM priority below)
GOOGLE_API_KEY=AIza...
# ANTHROPIC_API_KEY=sk-ant-...
# OPENAI_API_KEY=sk-...
```

Generate random strings: `openssl rand -hex 32`

Platform credentials (Telegram, Discord, etc.) are all optional — adapters only activate when their credentials are present.

### 1.2 Start the stack

```bash
docker compose up -d
```

`docker-compose.override.yml` is automatically applied in local dev — it builds images from source, exposes ports on localhost, and disables Tailscale.

### 1.3 Verify everything started

```bash
docker compose ps
# All services should show "running (healthy)" or "running"

# Gateway health
curl http://localhost:8000/health

# Workers health — shows loaded division agents
curl http://localhost:8001/health

# Planner health
curl http://localhost:8002/health

# Orchestrator health
curl http://localhost:8003/health

# Memory health
curl http://localhost:8004/memory/health

# NocoDB — browser UI for the database
open http://localhost:8005
```

---

## Step 2 — Connect Telegram for planning

The Planner service is the primary user-facing entry point. Users interact with it through Telegram.

### 2.1 Create a Telegram bot

Message `@BotFather` → `/newbot` → copy the token.

For the planning session forum topics feature, your bot needs to be an admin of a **Telegram supergroup with Topics enabled**.

### 2.2 Configure

```env
TELEGRAM_BOT_TOKEN=1234567890:ABCdef...
TELEGRAM_WEBHOOK_SECRET=any-random-string
TAILSCALE_BASE_URL=https://YOUR_PUBLIC_URL   # or Tailscale IP

# Optional: Telegram supergroup ID for forum topics (planning isolation)
TELEGRAM_FORUM_CHAT_ID=-1001234567890
```

### 2.3 Register the webhook

```bash
curl "https://api.telegram.org/bot<TOKEN>/setWebhook" \
  -d "url=https://YOUR_PUBLIC_URL/adapters/telegram/webhook" \
  -d "secret_token=<TELEGRAM_WEBHOOK_SECRET>"
```

Webhook URL: `https://<your-domain>/adapters/telegram/webhook`

---

## Step 3 — Start a planning conversation

Once Telegram is connected, send a message to your bot. Planner commands:

| Command | What it does |
|---------|-------------|
| `/mvp` | Start an MVP planning session |
| `/launch` | Start a product launch planning session |
| `/api` | Start an API design planning session |
| `/research` | Start a research planning session |
| `/finalize` | Generate the current plan as a formal document |
| `/review-technical` | Get a technical feasibility review of the plan |
| `/review-business` | Get a business model review |
| `/teacher <question>` | Ask the teacher agent to explain a concept |
| `/cancel` | Cancel the current planning session |

**How planning works:**
1. You start a conversation (or use a shortcut like `/mvp`)
2. The Planner agent asks clarifying questions
3. When ready, you type `/finalize` — the planner generates a structured plan with **Approve** and **Revise** buttons
4. You click **Approve** — the plan is sent as a `PlanContract` to the Orchestrator
5. The Orchestrator decomposes it into division tasks and dispatches to Workers
6. Workers stream progress to your Discord monitoring channels
7. When all tasks complete, a summary is sent back to the Telegram thread

---

## Step 4 — Connect Discord for monitoring

Discord provides the monitoring and control interface. Each agent division gets a dedicated channel under a category.

### 4.1 Create a Discord bot

[Discord Developer Portal](https://discord.com/developers/applications) → New Application → Bot → copy token and application ID. Enable **MESSAGE CONTENT INTENT**.

### 4.2 Configure

```env
DISCORD_MODE=gateway
DISCORD_BOT_TOKEN=MTI...
DISCORD_APPLICATION_ID=123456789012345678

# Per-agent monitoring channels (auto-provisioned on startup)
DISCORD_MONITOR_GUILD_ID=123456789012345678
DISCORD_MONITOR_CATEGORY_NAME=AI Agents
```

On startup, the gateway Discord adapter automatically:
1. Calls `GET /agents` on the workers service to get the list of agents
2. Creates a Discord category called "AI Agents" (if it doesn't exist)
3. Creates a text channel for each agent under that category
4. Registers the channel mappings in the workers service database

From then on, messages in `#engineering-backend` go directly to that agent — no slash command needed.

### 4.3 Send a message to a Discord monitoring channel

Messages sent to an agent's channel go directly to that agent, using the full task dispatch flow. Type `!stop` in an agent channel to cancel its currently running task.

---

## Step 5 — Connect WeChat / Feishu (optional)

### WeChat

```env
WECHAT_TOKEN=your-chosen-token
WECHAT_APP_ID=wx...
WECHAT_APP_SECRET=...
```

Webhook URL: `https://<your-domain>/adapters/wechat/webhook`

### Feishu / Lark

```env
FEISHU_APP_ID=cli_...
FEISHU_APP_SECRET=...
FEISHU_DOMAIN=feishu          # use "lark" for international tenants
FEISHU_VERIFICATION_TOKEN=...
FEISHU_ENCRYPT_KEY=...
```

Webhook URL: `https://<your-domain>/adapters/feishu/webhook`

---

## Step 6 — Adding a new worker agent

Worker agents live under `workers/app/agents/{division}/{name}/`. No changes to any other file are needed.

```bash
mkdir -p workers/app/agents/engineering/myagent
touch workers/app/agents/engineering/myagent/__init__.py
```

**`workers/app/agents/engineering/myagent/agent.md`** — system prompt:
```markdown
# My Agent
## Identity
You are a specialist in...
## Core Mission
- Primary task...
```

**`workers/app/agents/engineering/myagent/agent.py`**:
```python
from ...base import BaseAgent

class Agent(BaseAgent):
    name = "myagent"
    division = "engineering"
    display_name = "My Agent"
    description = "Builds X. Best for: A, B, C."
    capabilities = ["build_x"]
    supported_contracts = ["engineering.feature_task"]

    async def run(self, message, session_id, history, db, progress_callback=None):
        # Use progress_callback for streaming chunks to Discord
        if progress_callback:
            await progress_callback("Starting...")
        # ... invoke LLM ...
        return reply
```

Rebuild:
```bash
docker compose build workers && docker compose restart workers
curl http://localhost:8001/health  # verify agent appears
```

On next Discord adapter startup, a `#myagent` channel is automatically created.

---

## Step 7 — LLM provider configuration

| Priority | Env var | Agents model | Planner / fast model |
|----------|---------|-------------|---------------------|
| 1st | `GOOGLE_API_KEY` | `gemini-2.5-pro` | `gemini-2.0-flash` |
| 2nd | `ANTHROPIC_API_KEY` | `claude-sonnet-4-6` | `claude-haiku-4-5-20251001` |
| 3rd | `OPENAI_API_KEY` | `gpt-4o` | `gpt-4o-mini` |

Setting multiple keys does **not** mix providers — the first key found is used for all agents. To use a different model in a specific agent, edit `build_llm()` in that agent's `agent.py`.

---

## Step 8 — Memory system

The Memory service (port 8004) provides three storage tiers:

| Tier | Purpose | Lifecycle |
|------|---------|----------|
| `working` | Per-task mutable state (tool calls, partial output) | Deleted after task completes |
| `knowledge` | Per-agent/division persistent facts | Lives as long as you keep it |
| `vector` | Full-text searchable trajectory store | Persistent, used for context retrieval |

Memory uses **tags** for multi-dimensional filtering:
```
"project:my-saas"              → scope to a project
"from:engineering/backend"     → produced by this agent
"to:engineering/frontend"      → intended for this agent
"type:trajectory"              → artifact type classification
```

**API:**
```bash
# Store a memory
curl -X POST http://localhost:8004/memory/store \
  -H 'Content-Type: application/json' \
  -d '{
    "agent_id": "engineering/backend",
    "task_id": "task-123",
    "tier": "vector",
    "content": "Built JWT auth API with refresh token rotation",
    "tags": ["project:my-saas", "from:engineering/backend", "type:trajectory"]
  }'

# Retrieve memories matching tags
curl -X POST http://localhost:8004/memory/retrieve \
  -H 'Content-Type: application/json' \
  -d '{
    "query_text": "authentication",
    "tags": ["project:my-saas", "type:trajectory"],
    "top_k": 5
  }'

# Delete working memory after task completes
curl -X DELETE http://localhost:8004/memory/task/task-123
```

Browse all memory records in NocoDB: `http://localhost:8005`

---

## Step 9 — The outbound API

Any service can send messages to any channel:

```bash
POST http://localhost:8000/outbound/send
Content-Type: application/json

{
  "source": "telegram",
  "channel_id": "123456789",
  "text": "Hello from the platform!"
}
```

To send to a Telegram forum topic thread:
```json
{
  "source": "telegram",
  "channel_id": "123456789",
  "text": "Update for your planning session",
  "metadata": {"thread_id": "42"}
}
```

Valid `source` values: `telegram`, `discord`, `wechat`, `feishu`

---

## Step 10 — WebSocket event stream

```bash
wscat -c ws://localhost:8000/ws/events
```

Immediate `hello` message on connect, then every event in real time:

```json
{"type":"filter","sources":["telegram"],"event_types":["message"]}
{"type":"filter","sources":null,"event_types":null}
{"type":"ping"}
```

---

## Step 11 — Production server setup

### 11.1 Server preparation

```bash
sudo apt update && sudo apt install -y docker.io docker-compose-plugin git
sudo usermod -aG docker $USER && newgrp docker

sudo mkdir -p /opt/my_services && sudo chown $USER /opt/my_services
cd /opt/my_services
git clone https://github.com/YOUR_USERNAME/my_services.git .
cp .env.example .env && nano .env
```

### 11.2 Start the stack

```bash
docker compose up -d
```

First-time startup: PostgreSQL runs `scripts/init-db.sh` to create `appuser`. All services run `init_db()` at startup to create their tables if they don't exist.

### 11.3 Set up Tailscale for remote access

1. [Tailscale Admin](https://login.tailscale.com/admin) → Settings → Keys → generate auth key (Reusable, Pre-authorized, tag `tag:server`)
2. Set `TS_AUTHKEY=` in `.env`, restart: `docker compose restart tailscale`
3. Admin Console → Machines → your server → **Edit route settings** → approve `172.20.0.0/16`
4. Set `TAILSCALE_BASE_URL` to your Tailscale hostname, e.g. `https://my-server.tail1234.ts.net`

### 11.4 Optional: public-facing reverse proxy

Install Caddy:
```bash
sudo apt install -y caddy
```

`/etc/caddy/Caddyfile`:
```
your-domain.com {
    reverse_proxy localhost:8000
}
```

Local `docker-compose.override.yml` on the server (not committed):
```yaml
services:
  gateway:
    ports:
      - "8000:8000"
```

---

## Step 12 — CI/CD setup

### 12.1 Push to GitHub

```bash
git remote add origin https://github.com/YOUR_USERNAME/my_services.git
git push -u origin main
```

### 12.2 Add GitHub repository secrets

| Secret | How to get it |
|--------|---------------|
| `DEPLOY_HOST` | Tailscale hostname, e.g. `my-server.tail1234.ts.net` |
| `DEPLOY_USER` | SSH username (e.g. `ubuntu`) |
| `DEPLOY_SSH_KEY` | `cat ~/.ssh/id_rsa` (add public key to server's `authorized_keys`) |
| `TS_OAUTH_CLIENT_ID` | Tailscale Admin → OAuth clients → create with `devices` scope + tag `tag:ci` |
| `TS_OAUTH_SECRET` | Same OAuth client |

### 12.3 Deploy flow

```
git push main
  → build-and-push.yml
    builds gateway, workers, planner, orchestrator, memory in parallel
    → ghcr.io/{owner}/my-services-{service}:sha-... and :latest
  → deploy.yml (after build succeeds)
    runner joins Tailscale as ephemeral tag:ci node
    → SSH to server → docker compose pull && up -d --remove-orphans
```

---

## Troubleshooting

### Gateway has no adapters

```bash
curl http://localhost:8000/health   # "adapters":[]  means no credentials
docker compose logs gateway | grep "adapter enabled"
```

Check `.env` has no trailing spaces.

### Planner not responding

```bash
curl http://localhost:8002/health
docker compose logs planner
```

Check `TELEGRAM_BOT_TOKEN` is set and the webhook is registered.

### Workers has no agents

```bash
curl http://localhost:8001/health   # "agent_count":0  means registry found nothing
docker compose logs workers | grep "division"
```

Check each agent directory has `agent.py` with a class named `Agent` subclassing `BaseAgent`, and that the directory is under `workers/app/agents/{division}/{name}/`.

### PostgreSQL won't start

```bash
docker compose down -v   # WARNING: deletes all data
docker compose up -d
```

### Tailscale routes not working

1. `docker compose logs tailscale` — check it connected
2. Admin Console → Machines → approve `172.20.0.0/16`
3. Set `TAILSCALE_BASE_URL` to the Tailscale address

---

## Quick reference

```bash
# Start local dev
docker compose up -d

# Run all tests
make test

# Rebuild one service after code changes
docker compose build workers && docker compose restart workers

# Logs
docker compose logs -f gateway workers planner orchestrator memory

# Check workers health (division agents)
curl http://localhost:8001/health

# Check planner shortcuts
curl http://localhost:8002/shortcuts

# Check orchestrator plan status
curl http://localhost:8003/plan/{global_id}/status

# Check memory health
curl http://localhost:8004/memory/health

# Send a task directly to a worker agent
curl -X POST http://localhost:8001/task \
  -H 'Content-Type: application/json' \
  -d '{
    "agent_key": "engineering/coder",
    "message": "Write a Python function to validate email addresses",
    "contract_type": "engineering.feature_task"
  }'

# Store a memory
curl -X POST http://localhost:8004/memory/store \
  -H 'Content-Type: application/json' \
  -d '{"agent_id":"engineering/coder","tier":"vector","content":"Built email validator","tags":["project:myapp"]}'

# Gateway outbound
curl -X POST http://localhost:8000/outbound/send \
  -H 'Content-Type: application/json' \
  -d '{"source":"telegram","channel_id":"YOUR_CHAT_ID","text":"test"}'

# Watch live events
wscat -c ws://localhost:8000/ws/events

# Browse database
open http://localhost:8005

# Connect to PostgreSQL directly
docker compose exec postgres psql -U appuser -d myservices

# Stop everything
docker compose down

# Stop and wipe all data
docker compose down -v
```
