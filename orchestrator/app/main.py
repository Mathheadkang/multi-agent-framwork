"""Orchestrator service — decomposes approved plans into tasks and dispatches to workers."""

from __future__ import annotations

import asyncio
import logging
import sys
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, AsyncGenerator

import httpx
from fastapi import FastAPI, HTTPException
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import async_sessionmaker

from .bus import task_bus
from .config import settings
from .global_orchestrator import global_orchestrator
from .models import TaskBusEvent
from .registry import build_default_registry
from .store import (
    engine,
    get_global_contract,
    get_task_results,
    init_db,
    reset_runtime_state,
    save_task_result,
    update_global_contract,
)
from .validator import ContractValidator

# Make shared/ importable when running inside the container (PYTHONPATH includes /app)
_shared_path = Path(__file__).parent.parent.parent / "shared"
if str(_shared_path) not in sys.path:
    sys.path.insert(0, str(_shared_path))

try:
    from contracts import (  # type: ignore[import]
        GlobalContract,
        DivisionTask,
        PlanContract,
        TaskContract,
        TaskResult,
        TaskStatus,
        PlanStatus,
    )
except ImportError:
    # Fallback: define minimal inline stubs for tests that don't need the full model
    GlobalContract = None  # type: ignore[assignment,misc]
    DivisionTask = None  # type: ignore[assignment,misc]
    PlanContract = None  # type: ignore[assignment,misc]
    TaskContract = None  # type: ignore[assignment,misc]
    TaskResult = None  # type: ignore[assignment,misc]
    TaskStatus = None  # type: ignore[assignment,misc]
    PlanStatus = None  # type: ignore[assignment,misc]

logging.basicConfig(
    level=settings.log_level.upper(),
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
)
logger = logging.getLogger(__name__)

SessionLocal = async_sessionmaker(engine, expire_on_commit=False)
validator = ContractValidator()


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncGenerator[None, None]:
    await init_db()
    if settings.reset_state_on_startup:
        await reset_runtime_state()
    build_default_registry()
    monitor_task = asyncio.create_task(_run_task_bus_monitor(), name="orchestrator-task-bus-monitor")
    logger.info("Orchestrator service started")
    yield
    monitor_task.cancel()
    await asyncio.gather(monitor_task, return_exceptions=True)
    await engine.dispose()
    logger.info("Orchestrator service shutdown")


app = FastAPI(title="Orchestrator Service", version="1.0.0", lifespan=lifespan)


# ── Inbound models ────────────────────────────────────────────────────────────

class PlanExecuteRequest(BaseModel):
    """Payload sent by the planner when a plan is approved."""
    plan_id: str
    title: str
    goal: str
    divisions: list[str]
    steps: list[str]
    acceptance_criteria: list[str] = []
    shortcuts: list[str] = []
    context: dict[str, Any] = {}
    # Reply routing — where to post status updates
    reply_source: str = ""
    reply_channel_id: str = ""
    reply_thread_id: str = ""


class TaskResultCallback(BaseModel):
    """Callback sent by a worker when a task finishes."""
    task_id: str
    global_id: str
    agent_key: str
    status: str
    output: str
    error: str | None = None
    artifacts: list[dict[str, Any]] = []


# ── Helpers ───────────────────────────────────────────────────────────────────

def _split_message(text: str, limit: int = 1900) -> list[str]:
    if len(text) <= limit:
        return [text]
    return [text[i : i + limit] for i in range(0, len(text), limit)]


async def _send_reply(
    source: str, channel_id: str, text: str, thread_id: str = ""
) -> None:
    """POST a text reply back through the gateway outbound API."""
    if not source or not channel_id or not text.strip():
        return
    payload: dict[str, Any] = {"source": source, "channel_id": channel_id, "text": text}
    if thread_id:
        payload["metadata"] = {"thread_id": thread_id}
    try:
        async with httpx.AsyncClient(timeout=10) as client:
            await client.post(f"{settings.gateway_url}/outbound/send", json=payload)
    except Exception as exc:
        logger.warning("Failed to send reply via gateway: %s", exc)


async def _run_task_bus_monitor() -> None:
    """Forward internal orchestrator task-bus events to Discord monitor threads."""
    if not settings.orchestrator_task_bus_monitor_enabled:
        return

    q = task_bus.subscribe()
    try:
        while True:
            event = await q.get()
            try:
                await _send_task_bus_event_to_discord(event)
            finally:
                q.task_done()
    except asyncio.CancelledError:
        raise
    finally:
        task_bus.unsubscribe(q)


async def _send_task_bus_event_to_discord(event: TaskBusEvent) -> None:
    global_id = str(event.data.get("global_id", "")).strip()
    scope = global_id or "misc"
    text = (
        f"[orchestrator-bus] event={event.event_type} "
        f"division={event.division} task={event.task_id or '-'} global={scope}"
    )
    metadata: dict[str, Any] = {
        "channel_name": settings.orchestrator_task_bus_monitor_channel_name,
        "telegram_thread_key": f"orchestrator:{scope}",
        "thread_name": f"global-{scope[:8]}",
        "stream_output": False,
    }

    payload = {
        "source": "discord",
        "channel_id": "",
        "text": text,
        "metadata": metadata,
    }

    try:
        async with httpx.AsyncClient(timeout=10) as client:
            await client.post(f"{settings.gateway_url}/outbound/send", json=payload)
    except Exception as exc:
        logger.warning("Failed to push orchestrator task-bus event to Discord: %s", exc)



# ── Endpoints ─────────────────────────────────────────────────────────────────

@app.post("/plan/execute")
async def execute_plan(request: PlanExecuteRequest) -> dict:
    """Called by the planner when a plan is approved.

    Decomposes the plan via LLM, sends a Telegram approval message, and returns
    immediately. The user then clicks Approve / Regenerate / Add Comment before
    tasks are dispatched to workers.
    """
    async with SessionLocal() as db:
        global_id = await global_orchestrator.start(request, db)

    logger.info(
        "Plan execution started (awaiting approval): global_id=%s plan_id=%s divisions=%s",
        global_id,
        request.plan_id,
        request.divisions,
    )

    return {"ok": True, "global_id": global_id, "status": "awaiting_approval"}


class TelegramCallbackPayload(BaseModel):
    """EventEnvelope forwarded from the gateway orchestrator_sink."""
    id: str = ""
    source: str = ""
    channel_id: str = ""
    user_id: str = ""
    user_display_name: str = ""
    text: str | None = None
    event_type: str = "callback"
    metadata: dict[str, Any] = {}


@app.post("/callbacks/telegram")
async def telegram_callback(payload: TelegramCallbackPayload) -> dict:
    """Receive inline-button callback_query events routed from the gateway.

    Routes:
      gdiv:{id}:approve  → proceed with task dispatch
      gdiv:{id}:regen    → re-run LLM decomposition
      gdiv:{id}:comment  → ask user to reply with feedback
    """
    callback_data = payload.metadata.get("callback_data", "")
    if not callback_data.startswith("gdiv:"):
        return {"ok": True, "skipped": True}

    async with SessionLocal() as db:
        await global_orchestrator.handle_callback(callback_data, payload, db)

    return {"ok": True}


@app.post("/feedback/{global_id}")
async def receive_feedback(global_id: str, payload: TelegramCallbackPayload) -> dict:
    """Receive a user's text feedback (reply to the pending-comment message).

    Re-runs LLM decomposition with the feedback appended to the prompt, then
    sends a new approval message.
    """
    comment = (payload.text or "").strip()
    if not comment:
        return {"ok": True, "skipped": True}

    async with SessionLocal() as db:
        await global_orchestrator.handle_feedback(global_id, comment, db)

    return {"ok": True}


@app.post("/task/result")
async def receive_task_result(result: TaskResultCallback) -> dict:
    """Called by the worker service when a task completes.

    Updates the GlobalContract state and sends a summary reply if all tasks done.
    """
    async with SessionLocal() as db:
        await save_task_result(
            db,
            global_id=result.global_id,
            task_id=result.task_id,
            agent_key=result.agent_key,
            status=result.status,
            output=result.output,
            error=result.error,
            data=result.model_dump(),
        )
        await task_bus.publish(
            TaskBusEvent(
                event_type="task_completed",
                division=result.agent_key.split("/", 1)[0],
                task_id=result.task_id,
                data={"global_id": result.global_id, "status": result.status},
            )
        )

        # Check whether all tasks for this global_id are done
        all_results = await get_task_results(db, result.global_id)
        row = await get_global_contract(db, result.global_id)

    if row:
        data = dict(row.data)
        expected_divisions = data.get("divisions", [])
        done = {r.status for r in all_results}
        terminal = {"complete", "failed", "cancelled"}

        all_done = len(all_results) >= len(expected_divisions) and done.issubset(terminal)

        if all_done:
            overall = "complete" if all(r.status == "complete" for r in all_results) else "failed"
            data["status"] = overall
            async with SessionLocal() as db2:
                await update_global_contract(db2, result.global_id, overall, data)

            # Build summary
            lines = [f"Plan *{data.get('title', '')}* execution {overall}."]
            for r in all_results:
                icon = "" if r.status == "complete" else ""
                lines.append(f"{icon} **{r.agent_key}**: {r.output[:200]}")

            reply_source = data.get("reply_source", "")
            reply_channel = data.get("reply_channel_id", "")
            reply_thread = data.get("reply_thread_id", "")

            for chunk in _split_message("\n".join(lines)):
                await _send_reply(reply_source, reply_channel, chunk, reply_thread)

    return {"ok": True}


@app.get("/plan/{global_id}/status")
async def get_plan_status(global_id: str) -> dict:
    async with SessionLocal() as db:
        row = await get_global_contract(db, global_id)
        if not row:
            raise HTTPException(status_code=404, detail="Global contract not found")
        results = await get_task_results(db, global_id)

    return {
        "global_id": global_id,
        "plan_id": row.plan_id,
        "status": row.status,
        "task_results": [
            {
                "task_id": r.task_id,
                "agent_key": r.agent_key,
                "status": r.status,
                "output": r.output,
                "error": r.error,
            }
            for r in results
        ],
    }


@app.get("/health")
async def health() -> dict:
    return {"status": "ok", "service": "orchestrator"}
