"""Worker service — receives TaskContracts, dispatches to agents, streams progress."""

from __future__ import annotations

import asyncio
import logging
import uuid
from contextlib import asynccontextmanager
from typing import Any, AsyncGenerator

import httpx
from fastapi import FastAPI, HTTPException
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import async_sessionmaker

from .agents import registry
from .config import settings
from .memory.store import (
    engine,
    get_discord_channel,
    get_history,
    list_discord_channels,
    get_task_state,
    init_db,
    reset_runtime_state,
    save_turn,
    set_discord_channel,
    set_task_state,
    update_task_state,
)

logging.basicConfig(
    level=settings.log_level.upper(),
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
)
logger = logging.getLogger(__name__)

SessionLocal = async_sessionmaker(engine, expire_on_commit=False)

# task_id → asyncio.Task (for cancellation)
_active_tasks: dict[str, asyncio.Task] = {}


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncGenerator[None, None]:
    await init_db()
    if settings.reset_state_on_startup:
        await reset_runtime_state()
    registry.load()
    logger.info(
        "Worker service started — %d agents across divisions: %s",
        len(registry.get_registry()),
        registry.list_divisions(),
    )
    yield
    await engine.dispose()
    logger.info("Worker service shutdown")


app = FastAPI(title="Worker Service", version="1.0.0", lifespan=lifespan)


# ── Request / Response models ─────────────────────────────────────────────────

class TaskContract(BaseModel):
    """Incoming task from the orchestrator."""
    task_id: str = ""                    # assigned by caller; generated here if empty
    agent_key: str                       # "division/name" or "name" for flat agents
    message: str                         # task description / user input
    session_id: str = ""                 # explicit session override (optional)
    history: list[dict] = []             # pre-loaded history (optional)
    metadata: dict[str, Any] = {}        # arbitrary context (contract_type, plan_id, etc.)
    # Reply routing
    reply_source: str = ""               # e.g. "telegram" or "discord"
    reply_channel_id: str = ""           # channel to send the final reply to
    reply_thread_id: str = ""            # forum topic / Discord thread (optional)
    # Progress routing (streaming chunks)
    progress_source: str = ""
    progress_channel_id: str = ""
    progress_thread_id: str = ""


class TaskResponse(BaseModel):
    task_id: str
    ok: bool
    status: str = "accepted"            # "accepted" | "complete" | "cancelled"


class CancelRequest(BaseModel):
    task_id: str


# ── Fire-and-forget task execution ───────────────────────────────────────────

@app.post("/task", response_model=TaskResponse)
async def receive_task(contract: TaskContract) -> TaskResponse:
    """Accept a TaskContract and run it asynchronously.

    Returns immediately with task_id so the orchestrator can poll or cancel.
    The agent sends its reply directly to the gateway when done.
    """
    task_id = contract.task_id or str(uuid.uuid4())

    async def _run() -> None:
        async with SessionLocal() as db:
            await _execute_task(task_id, contract, db)

    t = asyncio.create_task(_run(), name=f"task-{task_id}")
    _active_tasks[task_id] = t
    t.add_done_callback(lambda _: _active_tasks.pop(task_id, None))

    return TaskResponse(task_id=task_id, ok=True, status="accepted")


@app.post("/task/cancel")
async def cancel_task(req: CancelRequest) -> dict:
    """Cancel a running task by task_id."""
    task = _active_tasks.get(req.task_id)
    if task is None or task.done():
        return {"ok": False, "detail": "task not found or already complete"}
    task.cancel()
    return {"ok": True}


async def _execute_task(task_id: str, contract: TaskContract, db) -> None:
    """Core task execution — runs the agent, streams progress, sends final reply."""
    agent_key = contract.agent_key
    agent = registry.get_agent(agent_key)
    if agent is None:
        logger.error("Task %s: agent '%s' not found", task_id, agent_key)
        if contract.reply_channel_id:
            await _send_reply(
                contract.reply_source,
                contract.reply_channel_id,
                f"Error: agent '{agent_key}' not found.",
                thread_id=contract.reply_thread_id,
            )
        return

    # Persist task state
    await set_task_state(db, task_id, "running", agent_key=agent_key)

    session_id = contract.session_id or f"{agent_key}:{task_id}"
    history = contract.history or await get_history(db, session_id)

    # Build progress callback if a progress channel is configured
    progress_cb = None
    if contract.progress_channel_id:
        async def progress_cb(chunk: str) -> None:
            for part in _split_message(chunk):
                await _send_reply(
                    contract.progress_source or contract.reply_source,
                    contract.progress_channel_id,
                    part,
                    thread_id=contract.progress_thread_id,
                )

    logger.info(
        "Running agent '%s' for task %s | message: %s",
        agent_key,
        task_id,
        contract.message[:80],
    )

    try:
        reply = await agent.run(
            contract.message,
            session_id,
            history,
            db,
            progress_callback=progress_cb,
        )
        await save_turn(db, session_id, "human", contract.message)
        await save_turn(db, session_id, "assistant", reply)
        await update_task_state(db, task_id, "complete")

        if contract.reply_channel_id and reply:
            for part in _split_message(reply):
                await _send_reply(
                    contract.reply_source,
                    contract.reply_channel_id,
                    part,
                    thread_id=contract.reply_thread_id,
                )

        # Mirror final result to progress channel (e.g. Discord agent channel)
        # so users can see a complete history there while still replying to source chat.
        if (
            contract.progress_channel_id
            and contract.progress_source
            and (
                contract.progress_source != contract.reply_source
                or contract.progress_channel_id != contract.reply_channel_id
            )
            and reply
        ):
            for part in _split_message(reply):
                await _send_reply(
                    contract.progress_source,
                    contract.progress_channel_id,
                    part,
                    thread_id=contract.progress_thread_id,
                )

    except asyncio.CancelledError:
        logger.info("Task %s cancelled", task_id)
        await update_task_state(db, task_id, "cancelled")
        await save_turn(db, session_id, "human", contract.message)
        if contract.progress_channel_id:
            await _send_reply(
                contract.progress_source or contract.reply_source,
                contract.progress_channel_id,
                "⚠️ Task cancelled.",
                thread_id=contract.progress_thread_id,
            )

    except Exception as exc:
        logger.exception("Task %s failed: %s", task_id, exc)
        await update_task_state(db, task_id, "failed", error=str(exc))
        if contract.reply_channel_id:
            await _send_reply(
                contract.reply_source,
                contract.reply_channel_id,
                f"❌ Task failed: {exc}",
                thread_id=contract.reply_thread_id,
            )


# ── Gateway reply helper ──────────────────────────────────────────────────────

def _split_message(text: str, limit: int = 1900) -> list[str]:
    """Split a message into chunks within platform limits."""
    if len(text) <= limit:
        return [text]
    return [text[i:i + limit] for i in range(0, len(text), limit)]


async def _send_reply(
    source: str,
    channel_id: str,
    text: str,
    thread_id: str = "",
) -> None:
    if not source or not channel_id:
        return
    url = f"{settings.gateway_url}/outbound/send"
    payload: dict[str, Any] = {
        "source": source,
        "channel_id": channel_id,
        "text": text,
    }
    if thread_id:
        payload["metadata"] = {"thread_id": thread_id}
    async with httpx.AsyncClient(timeout=30) as client:
        try:
            resp = await client.post(url, json=payload)
            resp.raise_for_status()
        except Exception as exc:
            logger.error("Failed to send reply via gateway: %s", exc)


# ── Status / discovery endpoints ─────────────────────────────────────────────

@app.get("/health")
async def health() -> dict:
    reg = registry.get_registry()
    return {
        "status": "ok",
        "agents": sorted(reg.keys()),
        "agent_count": len(reg),
        "divisions": registry.list_divisions(),
    }


@app.get("/agents")
async def list_agents_api() -> dict:
    return {
        "agents": [
            {
                "key": f"{a.division}/{a.name}" if a.division != "default" else a.name,
                "name": a.name,
                "division": a.division,
                "display_name": a.display_name,
                "description": a.description,
                "capabilities": a.capabilities,
                "supported_contracts": a.supported_contracts,
            }
            for a in registry.list_agents()
        ]
    }


@app.get("/divisions")
async def list_divisions_api() -> dict:
    """Return all divisions and their agents."""
    result: dict[str, list[dict]] = {}
    for division in registry.list_divisions():
        result[division] = [
            {
                "key": f"{a.division}/{a.name}" if a.division != "default" else a.name,
                "name": a.name,
                "display_name": a.display_name,
                "description": a.description,
                "capabilities": a.capabilities,
                "supported_contracts": a.supported_contracts,
            }
            for a in registry.agents_for_division(division)
        ]
    return {"divisions": result}


class DiscordChannelMapping(BaseModel):
    agent_key: str
    channel_id: str


@app.post("/internal/discord-channels")
async def register_discord_channel(mapping: DiscordChannelMapping) -> dict:
    """Called by the gateway Discord provisioner to register agent → channel mappings."""
    async with SessionLocal() as db:
        await set_discord_channel(db, mapping.agent_key, mapping.channel_id)
    return {"ok": True}


@app.get("/internal/discord-channels")
async def get_discord_channels(agent_key: str = "") -> dict:
    """Return Discord channel mappings.

    - With agent_key: return one mapping
    - Without agent_key: return all mappings
    """
    async with SessionLocal() as db:
        if agent_key:
            channel_id = await get_discord_channel(db, agent_key)
            if not channel_id:
                return {"ok": False, "agent_key": agent_key, "channel_id": ""}
            return {"ok": True, "agent_key": agent_key, "channel_id": channel_id}

        mappings = await list_discord_channels(db)
        return {"ok": True, "mappings": mappings}


@app.get("/task/{task_id}/status")
async def task_status(task_id: str) -> dict:
    """Check the status of a task."""
    async with SessionLocal() as db:
        state = await get_task_state(db, task_id)
    if state is None:
        raise HTTPException(status_code=404, detail="task not found")
    return state
