# CLAUDE.md — AI Services Monorepo

Context file for Claude Code. Read this before making any changes.

---

## Repo purpose

Self-hosted personal AI services platform. Runs on a single Linux server via Docker Compose.
Remote access via Tailscale subnet routing (no public ports). CI/CD via GitHub Actions → GHCR → SSH deploy.

---

## Directory map

```
my_services/
├── gateway/                FastAPI messaging gateway (port 8000)
├── ai-agent/               Multi-agent AI service (port 8001)
│   └── app/
│       ├── agents/         Agent registry — one subdirectory per agent
│       │   ├── base.py     BaseAgent ABC
│       │   ├── registry.py Auto-discovery loader
│       │   ├── nerve.py    Central LLM dispatcher
│       │   ├── llm_builder.py  Shared LLM factory (respects per-user /settings)
│       │   ├── default/    Fallback general agent
│       │   ├── researcher/ Research specialist
│       │   └── coder/      Coding specialist
│       ├── memory/
│       │   └── store.py    PostgreSQL: conversation_turns + agent_selections + user_llm_preferences
│       └── main.py         Dispatch logic, slash command parsing
├── tests/                  Unit + integration tests (run via `make test`)
│   ├── gateway/            Gateway tests (models, bus, router, sinks, API)
│   ├── ai_agent/           AI agent tests (store, registry, nerve, llm_builder, dispatch)
├── scripts/                DB init script
├── .github/workflows/      CI/CD (build-and-push.yml, deploy.yml)
├── docker-compose.yml
├── docker-compose.override.yml   (local dev — auto-applied)
├── .env.example
├── Makefile                `make test` runs all tests across services
├── pytest.ini
├── CONTRIBUTING_AGENTS.md  How to add a new agent
└── get_started.md          End-user setup guide
```

Each service: `Dockerfile` + `requirements.txt` + `app/` package.

---

## Gateway internals

**Entry point:** `gateway/app/main.py::create_app()`

**Data flow:**
```
Platform HTTP POST
  → Adapter.get_router() webhook endpoint
  → Adapter.parse_inbound() → list[EventEnvelope]
  → bus.publish(event)
      → router.route(event) → list[sink_name]
      → sink queues (asyncio.Queue, one per sink)
      → WS subscriber queues (broadcast, best-effort)
```

**Key files and their single responsibility:**

| File | Responsibility |
|------|---------------|
| `app/models.py` | `EventEnvelope` + `OutboundMessage` — system-wide contracts |
| `app/bus.py` | `EventBus` singleton. Pure asyncio, no I/O. `publish()` → routes + broadcasts |
| `app/router.py` | `ROUTING_RULES` list + `route()`. Edit to change which sinks receive what |
| `app/adapters/base.py` | `ChannelAdapter` ABC: `get_router()`, `parse_inbound()`, `send_message()` |
| `app/adapters/{platform}.py` | One file per platform. Verification + parsing + send |
| `app/sinks/base.py` | `Sink` ABC: `handle()` + `run()` loop |
| `app/sinks/agent_sink.py` | HTTP POST to ai-agent service |
| `app/api/ws.py` | WebSocket `/ws/events`. Per-client filter state |
| `app/api/outbound.py` | `POST /outbound/send`. Looks up adapter by `source` |
| `app/api/inbound.py` | Calls `app.include_router()` for each adapter |
| `app/config.py` | pydantic-settings. All env vars |

**Adapter activation is config-driven** (`main.py::_build_adapters()`):
- Telegram: `TELEGRAM_BOT_TOKEN`
- Discord: `DISCORD_PUBLIC_KEY`
- WeChat: `WECHAT_TOKEN`
- Feishu: `FEISHU_APP_ID`

**Routing rules** (`router.py`) — first match wins, all routes go to `agent_sink`:
1. `event_type == command` → `agent_sink`
2. `source == telegram` → `agent_sink`
3. `source == discord` → `agent_sink`
4. `source == wechat` → `agent_sink`
5. `source == feishu` → `agent_sink`
6. `True` (fallback) → `agent_sink`

---

## Multi-agent system internals

### Agent directory structure

```
ai-agent/app/agents/
├── base.py          BaseAgent ABC
├── registry.py      Auto-discovery: scans for agents/{name}/agent.py
├── nerve.py         Nerve LLM dispatcher
├── default/         General-purpose fallback
│   ├── agent.md     System prompt (read at startup)
│   ├── agent.py     Agent class
│   └── __init__.py
├── researcher/      Research specialist
└── coder/           Coding specialist
```

New agents are added by creating a new subdirectory. No other file changes needed.

### BaseAgent interface (`agents/base.py`)

```python
class BaseAgent(ABC):
    name: str              # slug = slash command = directory name
    description: str       # fed to nerve LLM for routing decisions
    display_name: str      # shown in /list
    usage_hint: str        # shown in /list

    async def run(
        self,
        message: str,       # user text (slash prefix already stripped)
        session_id: str,    # "{agent_name}:{source}:{channel_id}:{user_id}"
        history: list[dict],# pre-loaded turns for this session
        db: AsyncSession,
    ) -> str: ...           # returns reply string
```

### Registry (`agents/registry.py`)

- `registry.load()` — called once at startup, populates internal dict
- `registry.get_registry()` → `dict[str, BaseAgent]`
- `registry.get_agent(name)` → `BaseAgent | None`
- `registry.list_agents()` → sorted list
- Discovery: finds all `agents/{name}/agent.py`, imports `Agent` class

### Nerve dispatcher (`agents/nerve.py`)

Called when the user sends a plain message with no slash command and no pinned agent.

- Formats all agent `description` strings into a prompt
- Asks a fast/cheap LLM (Haiku / Gemini Flash / gpt-4o-mini) to pick the best agent
- Returns agent name or `"default"` on failure
- Never raises — always returns a valid string

### Dispatch logic (`main.py::_dispatch()`)

```
receive text
├── starts with "/"?
│   ├── /list → format and return agent list
│   ├── /help → format and return help
│   ├── /reset → clear agent_selections row, return confirmation
│   ├── /clear → delete conversation_turns for current session
│   ├── /{known_agent} <text> → pin agent, run with text
│   ├── /{known_agent}  (alone) → pin agent, return confirmation
│   └── unknown command → treat as plain text
└── plain text
    ├── pinned agent in agent_selections? → use it
    └── no pin → nerve.dispatch() → choose agent
run agent.run(message, session_id, history, db)
save_turn (human) + save_turn (assistant)
send reply via gateway
```

### Memory model (`memory/store.py`)

Three tables:

**`conversation_turns`** — conversation history, isolated per agent+user+channel
- `session_id` = `"{agent_name}:{source}:{channel_id}:{user_id}"`
- e.g. `"researcher:telegram:12345:67890"`

**`agent_selections`** — which agent a user has pinned
- `user_session_id` = `"{source}:{channel_id}:{user_id}"`
- e.g. `"telegram:12345:67890"`

**`user_llm_preferences`** — per-user LLM provider override (set via `/settings`)
- `user_session_id` = `"{source}:{channel_id}:{user_id}"`
- `provider` = `"anthropic"` | `"google"` | `"openai"` | `"auto"`

Key functions:
- `get_history(db, session_id, limit)` — load last N turns
- `save_turn(db, session_id, role, content)` — append a turn
- `clear_history(db, session_id)` — delete turns for a session
- `get_agent_selection(db, user_session_id)` → agent name or None
- `set_agent_selection(db, user_session_id, agent_name)` — pin agent
- `clear_agent_selection(db, user_session_id)` — unpin (back to nerve)
- `get_llm_preference(db, user_session_id)` → provider string or None (None = auto)
- `set_llm_preference(db, user_session_id, provider)` — set or update preference

---

## Adding a new agent

See `CONTRIBUTING_AGENTS.md` for the full guide. Summary:

1. `mkdir ai-agent/app/agents/myagent`
2. `touch ai-agent/app/agents/myagent/__init__.py`
3. Write `agent.md` (system prompt)
4. Write `agent.py` with class `Agent(BaseAgent)`, set `name`, `description`, implement `run()`
5. Rebuild + restart; agent auto-loads

No changes to `registry.py`, `main.py`, or any other file.

---

## Adding a new gateway adapter

1. Create `gateway/app/adapters/myplatform.py` extending `ChannelAdapter`
2. Add activation check in `gateway/app/main.py::_build_adapters()`
3. Add env var(s) to `gateway/app/config.py` and `.env.example`
4. Add routing rule in `gateway/app/router.py` if needed

## Adding a new gateway sink

1. Create `gateway/app/sinks/myservice_sink.py` extending `Sink`
2. Register in `gateway/app/main.py::lifespan()`
3. Add routing rule in `router.py`

---

## EventEnvelope fields

```python
id: str                  # uuid4
timestamp: datetime      # UTC
source: EventSource      # telegram | discord | wechat | feishu | internal
event_type: EventType    # message | command | callback | reaction | system
channel_id: str          # platform channel/chat ID
user_id: str             # platform user ID
user_display_name: str
text: str | None
raw: dict                # original platform payload
metadata: dict
```

`EventType.command` = text starting with `/`.

---

## OutboundMessage (`POST /outbound/send`)

```python
source: EventSource      # which adapter to dispatch to
channel_id: str
text: str
metadata: dict           # passed as **kwargs to adapter.send_message()
```

---

## WebSocket protocol (`/ws/events`)

Server → client:
- `{"type":"hello","timestamp":"...","message":"..."}` — on connect
- `{"type":"event","data":<EventEnvelope>}` — each matching event
- `{"type":"pong"}` — keepalive response
- `{"type":"filter_ack","sources":[...],"event_types":[...]}` — after filter

Client → server:
- `{"type":"ping"}` — keepalive
- `{"type":"filter","sources":["telegram"],"event_types":["message"]}` — filter
  - `null` = no filter on that dimension

Queue bounded at 256. Slow subscribers drop events (warning logged).

---

## AI Agent service endpoints

| Endpoint | Method | Description |
|----------|--------|-------------|
| `/events` | POST | Receive EventEnvelope, dispatch to agent, reply |
| `/agents` | GET | JSON list of all loaded agents with metadata |
| `/health` | GET | `{"status":"ok","agents":[...],"agent_count":N}` |
| `/commands` | GET | Slash command manifest for platform sync |

---

## Slash commands (user-facing)

| Command | Effect |
|---------|--------|
| `/list` | Show all agents with descriptions |
| `/help` | Show command reference |
| `/{agent}` | Pin agent for all future messages |
| `/{agent} <text>` | Send one message to agent + pin it |
| `/reset` | Unpin — nerve dispatcher decides per message |
| `/clear` | Delete conversation history for current agent |
| `/settings` | Show current LLM provider and available options |
| `/settings anthropic` | Switch to Anthropic Claude (all agents + nerve) |
| `/settings google` | Switch to Google Gemini (all agents + nerve) |
| `/settings openai` | Switch to OpenAI GPT (all agents + nerve) |
| `/settings auto` | Reset to automatic provider selection (env-var priority) |

### LLM provider switching

The `/settings` command switches the LLM provider for **all agents and the nerve dispatcher** for that specific user+channel. The preference is stored in `user_llm_preferences` and persists across restarts.

- Provider is resolved in `agents/llm_builder.py::build_llm(provider_override)`.
- If the preferred provider's API key is not configured, it falls back to the next available provider.
- Setting multiple API keys in `.env` still works — `/settings` just reorders the priority for that user.
- Each agent reads the preference at call time: `session_id.split(":", 1)[1]` → `user_session_id` → `get_llm_preference(db, user_session_id)`.

---

## Docker Compose networks

| Network | Subnet | Connected services |
|---------|--------|--------------------|
| `backend` | 172.20.0.0/24 | gateway, ai-agent |
| `data` | 172.20.1.0/24 | postgres, ai-agent |

Tailscale: `network_mode: host`, advertises `172.20.0.0/16`. Disabled in local dev.

---

## CI/CD

**build-and-push.yml**: push to `main` → matrix builds gateway and ai-agent → GHCR.

**deploy.yml**: after build succeeds → Tailscale ephemeral node → SSH to server at `/opt/my_services` → `docker compose pull && up -d --remove-orphans`.

---

## Testing

Tests live in `tests/` with one subdirectory per service. Each service has `app` as its top-level package, so tests must be run with the correct `PYTHONPATH` — use the Makefile:

```bash
make test              # run all services
make test-gateway      # gateway only
make test-ai-agent     # ai-agent only
```

Test dependencies: `tests/requirements.txt`. AI agent tests use SQLite in-memory (no Postgres needed). All external HTTP calls are mocked via `respx`.

---

## Conventions

- Python 3.12, `python:3.12-slim`, non-root `app` user in all containers
- pydantic-settings for all config, env vars only, no `.env` in production containers
- Async throughout: `httpx.AsyncClient`, `asyncio.Queue`
- No external message broker — in-process `asyncio.Queue`
- Agent `name` must match directory name exactly
- `description` field is the nerve LLM's only input for routing — make it specific

## LLM provider priority

The same priority order applies in every `build_llm()` call and in the nerve dispatcher:

| Priority | Env var | Agents model | Nerve model |
|----------|---------|-------------|-------------|
| 1st | `GOOGLE_API_KEY` | `gemini-2.5-pro` (`gemini-2.5-flash` for default) | `gemini-2.0-flash` |
| 2nd | `ANTHROPIC_API_KEY` | `claude-sonnet-4-6` | `claude-haiku-4-5-20251001` |
| 3rd | `OPENAI_API_KEY` | `gpt-4o` (`gpt-4o-mini` for default) | `gpt-4o-mini` |

Setting multiple keys does **not** mix providers — only the first key found is used. To override the model for a single agent, change `build_llm()` inside that agent's `agent.py`.

---

## Required secrets

**`.env` on server:**

| Variable | Required by |
|----------|-------------|
| `POSTGRES_PASSWORD` | postgres superuser |
| `APP_DB_PASSWORD` | appuser (all services) |
| `GATEWAY_SECRET_KEY` | gateway |
| `GHCR_OWNER` | image pull |
| `TS_AUTHKEY` | tailscale |
| `ANTHROPIC_API_KEY` / `GOOGLE_API_KEY` / `OPENAI_API_KEY` | ai-agent (at least one) |

**GitHub secrets (CI/CD):**

| Secret | Used by |
|--------|---------|
| `DEPLOY_HOST` | SSH target |
| `DEPLOY_USER` | SSH user |
| `DEPLOY_SSH_KEY` | SSH private key |
| `TS_OAUTH_CLIENT_ID` | Tailscale in CI |
| `TS_OAUTH_SECRET` | Tailscale in CI |
