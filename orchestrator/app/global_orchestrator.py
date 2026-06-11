"""GlobalOrchestrator — two-level LLM-based plan decomposition with user approval.

Flow:
  1. start(request, db)
     a. Gather division capabilities from registry
     b. LLM call: _global_decompose() → GlobalDecompositionResult
     c. Save PendingDecompositionRow (status="awaiting")
     d. POST approval message to Telegram via gateway
     e. Schedule auto-proceed asyncio.Task (timeout)
     f. Return global_id immediately

  2. handle_callback(callback_data, payload, db)
     Parses "gdiv:{id}:approve|regen|comment" and routes accordingly.

  3. handle_feedback(global_id, comment, db)
     Re-runs _global_decompose with additional_context and sends new approval msg.

  4. _proceed(global_id, db)
     Called on approve: dispatches tasks to division orchestrators.
"""

from __future__ import annotations

import asyncio
import json
import logging
import uuid
from typing import Any

import httpx
from sqlalchemy import select

from .bus import task_bus
from .llm_builder import build_orchestrator_llm
from .config import settings
from .models import (
    DivisionCapabilities,
    DivisionTaskDescription,
    GlobalDecompositionResult,
    TaskBusEvent,
)
from .registry import get_division, get_registry
from .store import (
    PendingDecompositionRow,
    SessionLocal,
    create_global_contract,
    create_pending_decomposition,
    get_global_contract,
    get_pending_decomposition,
    update_global_contract,
    update_pending_decomposition,
)

logger = logging.getLogger(__name__)

_DECOMPOSE_SYSTEM = """\
You are a project decomposition engine for a distributed AI operating system.
Your job: given a plan, split it into division-level tasks.

Available divisions and their capabilities:
{caps_json}

Output ONLY valid JSON matching this exact schema (no markdown, no explanation):
{{
  "plan_title": "string",
  "division_tasks": [
    {{
      "division": "string",
      "task_summary": "string",
      "required_capabilities": ["string"],
      "depends_on": ["division_name"],
      "priority": 1
    }}
  ]
}}

Rules:
- Only use divisions listed in the available divisions above.
- depends_on must list division names (not task IDs) that must complete first.
- required_capabilities must come from the capabilities listed for that division.
- Keep task_summary concise (1-2 sentences).
"""


class GlobalOrchestrator:
    async def start(self, request: Any, db: Any) -> str:
        """Begin plan execution: decompose, save, send approval message.

        Returns global_id immediately without waiting for user approval.
        """
        global_id = str(uuid.uuid4())

        # Persist the global contract
        await create_global_contract(
            db,
            global_id=global_id,
            plan_id=request.plan_id,
            data={
                "global_id": global_id,
                "plan_id": request.plan_id,
                "title": request.title,
                "goal": request.goal,
                "divisions": request.divisions,
                "steps": request.steps,
                "acceptance_criteria": request.acceptance_criteria,
                "status": "decomposing",
                "reply_source": request.reply_source,
                "reply_channel_id": request.reply_channel_id,
                "reply_thread_id": request.reply_thread_id,
            },
        )

        # Run decomposition in a background task so the HTTP response returns fast
        asyncio.create_task(
            self._decompose_and_await_approval(global_id, request, db=None),
            name=f"decompose-{global_id}",
        )

        return global_id

    async def _decompose_and_await_approval(
        self,
        global_id: str,
        request: Any,
        *,
        additional_context: str = "",
        db: Any = None,
    ) -> None:
        """Background task: decompose and send Telegram approval message."""
        async with SessionLocal() as local_db:
            try:
                caps = await self._gather_capabilities()
                decomp = await self._global_decompose(request, caps, additional_context)

                # Save or update the pending row
                existing = await get_pending_decomposition(local_db, global_id)
                if existing is None:
                    pending = await create_pending_decomposition(
                        local_db,
                        global_id=global_id,
                        decomposition=decomp.model_dump(),
                        source=request.reply_source,
                        channel_id=request.reply_channel_id,
                        thread_id=request.reply_thread_id,
                    )
                else:
                    await update_pending_decomposition(
                        local_db, global_id,
                        status="awaiting",
                        decomposition=decomp.model_dump(),
                    )
                    pending = await get_pending_decomposition(local_db, global_id)

                # Send Telegram approval message
                msg_id = await self._send_approval_message(pending, decomp, request)
                if msg_id:
                    await update_pending_decomposition(
                        local_db, global_id, "awaiting", message_id=msg_id
                    )

                # Auto-proceed after timeout
                timeout = settings.orchestrator_approval_timeout_seconds
                if timeout > 0:
                    asyncio.create_task(
                        self._auto_proceed(global_id, timeout, request),
                        name=f"auto-proceed-{global_id}",
                    )

            except Exception as exc:
                logger.error("Decomposition failed for %s: %s", global_id, exc)
                await update_global_contract(local_db, global_id, "failed", {})

    async def handle_callback(self, callback_data: str, payload: Any, db: Any) -> None:
        """Route a Telegram callback_query from the gateway.

        callback_data format: "gdiv:{global_id_prefix}:action"
        """
        parts = callback_data.split(":")
        if len(parts) < 3 or parts[0] != "gdiv":
            logger.warning("Unrecognised callback_data: %s", callback_data)
            return

        global_id_prefix = parts[1]
        action = parts[2]

        # Find the matching pending row by prefix
        pending = await self._find_pending_by_prefix(db, global_id_prefix)
        if pending is None:
            logger.warning("No pending decomposition for prefix %s", global_id_prefix)
            return

        global_id = pending.global_id

        if action == "approve":
            await update_pending_decomposition(db, global_id, "approved")
            row = await get_global_contract(db, global_id)
            if row:
                await self._send_reply(
                    pending.source,
                    pending.channel_id,
                    "⏳ Approved. Decomposition accepted, dispatching division tasks now...",
                    pending.thread_id or "",
                )
                # Run task dispatch in background to keep callback responsive.
                asyncio.create_task(
                    self._proceed_background(global_id, pending, row.data),
                    name=f"proceed-{global_id}",
                )

        elif action == "regen":
            await update_pending_decomposition(db, global_id, "regenerating")
            await self._send_reply(
                pending.source,
                pending.channel_id,
                "⏳ Regenerating decomposition with AI...",
                pending.thread_id or "",
            )
            # Re-run decomposition without new comment
            row = await get_global_contract(db, global_id)
            if row:
                asyncio.create_task(
                    self._decompose_and_await_approval(
                        global_id, _RequestProxy(row.data), additional_context=""
                    ),
                    name=f"regen-{global_id}",
                )

        elif action == "comment":
            # Ask user to reply with feedback
            await update_pending_decomposition(db, global_id, "awaiting_comment")
            await self._send_reply(
                pending.source, pending.channel_id,
                "✏️ Please reply to this message with your feedback on the task split.",
                pending.thread_id or "",
            )

        else:
            logger.warning("Unknown action in callback: %s", action)

    async def _proceed_background(self, global_id: str, pending: Any, plan_data: dict) -> None:
        """Execute approved decomposition in an isolated DB session."""
        async with SessionLocal() as db:
            await self._proceed_from_pending(global_id, pending, plan_data, db)

    async def handle_feedback(self, global_id: str, comment: str, db: Any) -> None:
        """Re-run decomposition with user's comment appended to the prompt."""
        pending = await get_pending_decomposition(db, global_id)
        if pending is None:
            logger.warning("No pending decomposition for %s", global_id)
            return

        await update_pending_decomposition(db, global_id, "regenerating", feedback=comment)

        row = await get_global_contract(db, global_id)
        if row:
            asyncio.create_task(
                self._decompose_and_await_approval(
                    global_id, _RequestProxy(row.data), additional_context=comment
                ),
                name=f"feedback-regen-{global_id}",
            )

    # ── Internal helpers ──────────────────────────────────────────────────────

    async def _global_decompose(
        self,
        request: Any,
        caps: list[DivisionCapabilities],
        additional_context: str = "",
    ) -> GlobalDecompositionResult:
        """LLM call: plan → GlobalDecompositionResult.

        Falls back to one-task-per-division if LLM fails or response is invalid JSON.
        """
        caps_json = json.dumps([c.model_dump() for c in caps], indent=2)
        schema_example = GlobalDecompositionResult.model_json_schema()

        system_prompt = _DECOMPOSE_SYSTEM.format(caps_json=caps_json)

        user_message = (
            f"Plan title: {request.title}\n"
            f"Goal: {request.goal}\n"
            f"Divisions requested: {', '.join(request.divisions)}\n"
            f"Steps:\n" + "\n".join(f"- {s}" for s in request.steps)
        )
        if additional_context:
            user_message += f"\n\nUser feedback on previous decomposition:\n{additional_context}"

        try:
            llm = build_orchestrator_llm(fast=True)
            messages = [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_message},
            ]
            response = await llm.ainvoke(messages)
            raw = response.content.strip()
            # Strip markdown code fences if present
            if raw.startswith("```"):
                raw = raw.split("```")[1]
                if raw.startswith("json"):
                    raw = raw[4:]
            data = json.loads(raw)
            return GlobalDecompositionResult(**data)
        except Exception as exc:
            logger.warning("LLM decomposition failed (%s) — using fallback", exc)

        # Fallback: one DivisionTaskDescription per requested division
        division_tasks = [
            DivisionTaskDescription(
                division=div,
                task_summary=f"{request.goal} — {div} work",
                required_capabilities=[],
                depends_on=[],
                priority=1,
            )
            for div in request.divisions
        ]
        return GlobalDecompositionResult(
            plan_title=request.title,
            division_tasks=division_tasks,
        )

    async def _gather_capabilities(self) -> list[DivisionCapabilities]:
        reg = get_registry()
        caps = []
        for orch in reg.values():
            try:
                caps.append(await orch.get_agent_capabilities())
            except Exception as exc:
                logger.warning("Could not get capabilities for %s: %s", orch.division, exc)
        return caps

    async def _proceed_from_pending(
        self,
        global_id: str,
        pending: Any,
        plan_data: dict,
        db: Any,
    ) -> None:
        """Execute the approved decomposition."""
        await update_global_contract(db, global_id, "executing", {**plan_data, "status": "executing"})
        await self._send_reply(
            pending.source, pending.channel_id,
            f"✅ Decomposition approved. Dispatching tasks to division orchestrators...",
            pending.thread_id or "",
        )

        decomp_data = pending.decomposition
        decomp = GlobalDecompositionResult(**decomp_data)

        for dt in decomp.division_tasks:
            div_orch = get_division(dt.division)
            if div_orch is None:
                logger.warning("No orchestrator for division %s — skipping", dt.division)
                continue
            try:
                contracts = await div_orch.decompose(dt, plan_data.get("goal", ""))
                # Ensure downstream worker replies remain routed to the original source chat.
                for c in contracts:
                    c.setdefault("reply_source", plan_data.get("reply_source", ""))
                    c.setdefault("reply_channel_id", plan_data.get("reply_channel_id", ""))
                    c.setdefault("reply_thread_id", plan_data.get("reply_thread_id", ""))
                task_ids = await div_orch.dispatch(contracts)
                await task_bus.publish(TaskBusEvent(
                    event_type="task_dispatched",
                    division=dt.division,
                    task_id=task_ids[0] if task_ids else "",
                    data={"global_id": global_id, "task_ids": task_ids},
                ))
            except Exception as exc:
                logger.error("Division %s dispatch failed: %s", dt.division, exc)

    async def _send_approval_message(
        self, pending: Any, decomp: GlobalDecompositionResult, request: Any
    ) -> str | None:
        """POST the decomposition approval message to Telegram. Returns message_id."""
        lines = [f"📋 *Global Task Decomposition — {decomp.plan_title}*\n"]
        for dt in decomp.division_tasks:
            icon = "🔧" if dt.division == "engineering" else "📈"
            lines.append(f"{icon} *{dt.division.title()}* — {dt.task_summary}")
            if dt.required_capabilities:
                lines.append(f"   Requires: {', '.join(dt.required_capabilities)}")
            deps = dt.depends_on
            lines.append(f"   Dependencies: {'→ ' + ', '.join(deps) if deps else 'none'}")
            lines.append("")

        text = "\n".join(lines).strip()

        # Build short ID prefix for callback_data (≤64 byte limit)
        short_id = pending.global_id.replace("-", "")[:20]
        reply_markup = {
            "inline_keyboard": [[
                {"text": "✅ Approve & Execute", "callback_data": f"gdiv:{short_id}:approve"},
                {"text": "🔄 Regenerate", "callback_data": f"gdiv:{short_id}:regen"},
                {"text": "💬 Add Comment", "callback_data": f"gdiv:{short_id}:comment"},
            ]]
        }

        payload: dict[str, Any] = {
            "source": pending.source,
            "channel_id": pending.channel_id,
            "text": text,
            "metadata": {"reply_markup": reply_markup},
        }
        if pending.thread_id:
            payload["metadata"]["thread_id"] = pending.thread_id

        try:
            async with httpx.AsyncClient(timeout=15) as client:
                resp = await client.post(f"{settings.gateway_url}/outbound/send", json=payload)
                resp.raise_for_status()
                data = resp.json()
                return data.get("message_id")
        except Exception as exc:
            logger.error("Failed to send approval message: %s", exc)
            return None

    async def _send_reply(
        self, source: str, channel_id: str, text: str, thread_id: str = ""
    ) -> None:
        if not source or not channel_id:
            return
        payload: dict[str, Any] = {"source": source, "channel_id": channel_id, "text": text}
        if thread_id:
            payload["metadata"] = {"thread_id": thread_id}
        try:
            async with httpx.AsyncClient(timeout=10) as client:
                await client.post(f"{settings.gateway_url}/outbound/send", json=payload)
        except Exception as exc:
            logger.warning("Failed to send reply: %s", exc)

    async def _auto_proceed(self, global_id: str, timeout: int, request: Any) -> None:
        """Auto-approve after timeout if the user hasn't responded."""
        await asyncio.sleep(timeout)
        async with SessionLocal() as db:
            pending = await get_pending_decomposition(db, global_id)
            if pending and pending.status == "awaiting":
                logger.info(
                    "Auto-proceeding on global_id=%s after %ds timeout", global_id, timeout
                )
                await update_pending_decomposition(db, global_id, "approved")
                row = await get_global_contract(db, global_id)
                if row:
                    await self._proceed_from_pending(global_id, pending, row.data, db)

    async def _find_pending_by_prefix(self, db: Any, prefix: str) -> Any | None:
        """Find a PendingDecompositionRow whose global_id (stripped of dashes) starts with prefix."""
        result = await db.execute(select(PendingDecompositionRow))
        rows = result.scalars().all()
        for row in rows:
            stripped = row.global_id.replace("-", "")[:20]
            if stripped == prefix:
                return row
        return None


class _RequestProxy:
    """Lightweight proxy reconstructing request fields from stored plan_data dict."""

    def __init__(self, data: dict) -> None:
        self.plan_id = data.get("plan_id", "")
        self.title = data.get("title", "")
        self.goal = data.get("goal", "")
        self.divisions = data.get("divisions", [])
        self.steps = data.get("steps", [])
        self.acceptance_criteria = data.get("acceptance_criteria", [])
        self.reply_source = data.get("reply_source", "")
        self.reply_channel_id = data.get("reply_channel_id", "")
        self.reply_thread_id = data.get("reply_thread_id", "")


# Module-level singleton
global_orchestrator = GlobalOrchestrator()
