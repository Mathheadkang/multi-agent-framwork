# Contributing a New Agent

This guide explains how to add a new AI agent to the platform. Each agent is self-contained in its own directory and is auto-discovered at startup — no central registration file to edit.

---

## What an agent is

An agent is a specialist that handles a focused category of user messages. Users switch to it with a slash command (`/agentname`) or the system's nerve dispatcher automatically routes relevant messages to it.

Each agent has:
- **Its own system prompt** defining personality and capabilities
- **Its own conversation history** in PostgreSQL, isolated from all other agents
- **A description** used by the nerve dispatcher to route messages automatically

---

## Step 1 — Create the agent directory

```
ai-agent/app/agents/
└── your_agent_name/
    ├── __init__.py
    ├── agent.md        ← personality, description, rules
    └── agent.py        ← implementation
```

The directory name becomes the slash command. Use lowercase letters and underscores only. Examples: `writer`, `planner`, `data_analyst`.

```bash
mkdir ai-agent/app/agents/your_agent_name
touch ai-agent/app/agents/your_agent_name/__init__.py
```

---

## Step 2 — Write `agent.md` (the personality)

This file is the agent's system prompt. It is loaded at startup and sent to the LLM as the system message for every conversation.

```markdown
# Your Agent Name

**Slug:** `your_agent_name`
**Trigger:** `/your_agent_name <message>`

## Identity

[2–3 sentences describing who this agent is, their voice, and their core perspective.]

## Core Mission

- [Primary thing this agent does]
- [Secondary capability]
- [Edge case or specialty]

## Communication Style

- [How it formats responses]
- [Tone and register]
- [Any special conventions, e.g. always uses bullet points, always includes examples]

## Critical Rules

- [Hard constraints — what it must always or never do]
- [Safety or quality rules]

## Tools

*(placeholder — list any tools you plan to add, or delete this section)*
```

**Writing good descriptions for the nerve dispatcher:**
The `description` field in `agent.py` (Step 3) is what the nerve LLM reads to decide routing. Make it specific and distinct from other agents. "Handles X, Y, Z. Best for: A, B, C." is the right format.

---

## Step 3 — Write `agent.py` (the implementation)

Copy this template:

```python
"""Your agent — one-line description."""

from __future__ import annotations

from pathlib import Path

from langchain_core.messages import AIMessage, HumanMessage, SystemMessage
from sqlalchemy.ext.asyncio import AsyncSession

from ...agents.base import BaseAgent
from ...config import settings

_SYSTEM_PROMPT = (Path(__file__).parent / "agent.md").read_text()


def _build_llm():
    if settings.anthropic_api_key:
        from langchain_anthropic import ChatAnthropic
        return ChatAnthropic(
            model="claude-sonnet-4-6",
            api_key=settings.anthropic_api_key,
        )
    if settings.google_api_key:
        from langchain_google_genai import ChatGoogleGenerativeAI
        return ChatGoogleGenerativeAI(model="gemini-2.5-pro", google_api_key=settings.google_api_key)
    if settings.openai_api_key:
        from langchain_openai import ChatOpenAI
        return ChatOpenAI(model="gpt-4o", api_key=settings.openai_api_key)
    raise RuntimeError("No LLM API key configured")


class Agent(BaseAgent):
    name = "your_agent_name"          # must match the directory name
    display_name = "Your Agent Name"  # shown in /list
    description = (
        "Does X and Y. "
        "Best for: A, B, C tasks."
    )
    usage_hint = "/your_agent_name <message>"

    async def run(
        self,
        message: str,
        session_id: str,
        history: list[dict],
        db: AsyncSession,
    ) -> str:
        llm = _build_llm()

        messages = [SystemMessage(content=_SYSTEM_PROMPT)]
        for turn in history:
            if turn["role"] == "human":
                messages.append(HumanMessage(content=turn["content"]))
            else:
                messages.append(AIMessage(content=turn["content"]))
        messages.append(HumanMessage(content=message))

        response = await llm.ainvoke(messages)
        return response.content
```

**Required:**
- The class must be named exactly `Agent`
- `name` must match the directory name exactly
- `description` must be a clear, specific sentence (used by the nerve dispatcher)

---

## Step 4 — Test locally

Rebuild and restart the ai-agent service:

```bash
docker compose build ai-agent
docker compose restart ai-agent
```

Check the agent loaded:
```bash
curl http://localhost:8001/health
# → {"status":"ok","agents":["coder","default","researcher","your_agent_name"],...}

curl http://localhost:8001/agents
# → full list with descriptions
```

Test via the platform:
```
/your_agent_name hello, what can you do?
```

Check the nerve dispatcher routes messages correctly (send a plain message without a slash command that clearly fits your agent's domain and check logs):
```bash
docker compose logs -f ai-agent
```

---

## Step 5 — Customise the LLM (optional)

The default template uses the first available key (Anthropic → Google → OpenAI). You can hardcode a specific provider or model for this agent by replacing `_build_llm()`:

```python
# Anthropic — cheaper/faster
from langchain_anthropic import ChatAnthropic
return ChatAnthropic(model="claude-haiku-4-5-20251001", api_key=settings.anthropic_api_key)

# Anthropic — higher context window
return ChatAnthropic(model="claude-opus-4-6", api_key=settings.anthropic_api_key)

# Google Gemini
from langchain_google_genai import ChatGoogleGenerativeAI
return ChatGoogleGenerativeAI(model="gemini-2.5-pro", google_api_key=settings.google_api_key)

# Google Gemini — faster/cheaper
return ChatGoogleGenerativeAI(model="gemini-2.0-flash", google_api_key=settings.google_api_key)

# OpenAI
from langchain_openai import ChatOpenAI
return ChatOpenAI(model="gpt-4o", api_key=settings.openai_api_key)
```

---

## Step 6 — Add tools (optional)

LangGraph tools can be bound to the LLM to give it capabilities (web search, file read, API calls, etc.).

1. Create tool functions in `ai-agent/app/tools/your_tool.py`
2. Import and bind them in your `agent.py`

Example with a LangGraph tool node:

```python
from langgraph.graph import StateGraph, END
from langgraph.prebuilt import ToolNode
from langchain_core.tools import tool

@tool
def web_search(query: str) -> str:
    """Search the web for current information."""
    # your implementation
    ...

class Agent(BaseAgent):
    ...
    async def run(self, message, session_id, history, db):
        llm = _build_llm().bind_tools([web_search])
        # Build a LangGraph graph with a tools node
        # See ai-agent/app/agents/coder/agent.py for the simple pattern
        # or the LangGraph docs for tool-calling patterns
        ...
```

---

## Agent metadata reference

| Field | Type | Required | Description |
|-------|------|----------|-------------|
| `name` | `str` | Yes | Slug = directory name = slash command |
| `display_name` | `str` | No | Human-friendly name for `/list` |
| `description` | `str` | Yes | Used by nerve dispatcher for routing |
| `usage_hint` | `str` | No | Example usage shown in `/list` |

---

## Memory model

Your agent's conversation history is automatically isolated. The `session_id` passed to `run()` is:

```
"{agent_name}:{source}:{channel_id}:{user_id}"
e.g. "your_agent_name:telegram:12345:67890"
```

You don't need to manage sessions yourself — `history` is already loaded and `save_turn()` is called automatically by `main.py` after your `run()` returns.

If you need to store **additional state** (not just conversation history), use the `db: AsyncSession` parameter directly with SQLAlchemy.

---

## Checklist

- [ ] Directory name is lowercase with underscores only
- [ ] `__init__.py` exists in the directory
- [ ] `agent.md` written with identity, mission, and rules
- [ ] `Agent` class in `agent.py` (exact class name)
- [ ] `name` matches directory name
- [ ] `description` is specific and different from other agents
- [ ] Tested with `/your_agent_name hello`
- [ ] Verified it appears in `/list`
- [ ] Sent a plain message in its domain without a slash command and confirmed nerve routes to it
