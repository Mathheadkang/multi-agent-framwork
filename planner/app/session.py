"""Planner session handler — routes incoming events through the planning state machine.

State machine:
  COLLECTING_GOAL  → user sends goal or shortcut → DISCUSSING
  DISCUSSING       → user and planner iterate → same state
                   → /finalize → FINALIZING
                   → /review-technical → runs TechnicalReviewer (stays in state)
                   → /review-business  → runs BusinessReviewer (stays in state)
                   → /teacher <q>      → runs TeacherAgent (stays in state)
  FINALIZING       → planner generates structured plan → sends approval buttons → same state
                   → user approves (callback "plan:{id}:approve") → COMPLETE
                   → user rejects  (callback "plan:{id}:reject")  → DISCUSSING
  COMPLETE         → PlanContract sent to orchestrator
"""

from __future__ import annotations

import json
import logging
from typing import Any

import httpx

from .agents.planner_agent import PlannerAgent
from .agents.reviewers import TechnicalReviewer, BusinessReviewer
from .agents.teacher import TeacherAgent
from .agents.compact_agent import CompactAgent
from .config import settings
from .shortcuts.shortcuts_factory import get_shortcut
from .store import (
    PlanningSession,
    add_turn,
    create_session,
    get_active_session,
    get_latest_plan,
    get_scope_turns,
    get_session,
    get_turns,
    save_plan_snapshot,
    update_session_status,
    update_session_thread_id,
    update_session_title,
)

logger = logging.getLogger(__name__)

# Approval button callback_data format: "plan:{session_id}:approve|reject"
CALLBACK_APPROVE = "approve"
CALLBACK_REJECT = "reject"
MODE_MARKER_PREFIX = "__mode__:"
COMPACT_MARKER_PREFIX = "__compact__:"
MODE_PLANNER = "planner"
MODE_TEACHER = "teacher"


class PlannerSession:
    """Handles one planning session end-to-end."""

    def __init__(self) -> None:
        self._planner = PlannerAgent()
        self._compact = CompactAgent()
        self._tech_reviewer = TechnicalReviewer()
        self._biz_reviewer = BusinessReviewer()
        self._teacher = TeacherAgent()

    @staticmethod
    def _build_user_session_id(source: str, channel_id: str, user_id: str, thread_id: str = "") -> str:
        """Build a stable per-user session scope.

        Telegram forum/group topics must be isolated by thread_id so different topics
        never share the same planning session history.
        """
        tid = str(thread_id or "").strip()
        if source == "telegram" and tid:
            return f"{source}:{channel_id}:{tid}:{user_id}"
        return f"{source}:{channel_id}:{user_id}"

    async def handle_event(
        self,
        db,
        source: str,
        channel_id: str,
        user_id: str,
        user_display_name: str,
        text: str,
        thread_id: str = "",
        event_type: str = "message",
        observe_only: bool = False,
        raw: dict | None = None,
    ) -> list[dict]:
        """Route an incoming event to the appropriate handler.

        Returns a list of reply dicts:
          {"text": str, "thread_id": str, "reply_markup": dict | None}
        """
        user_session_id = self._build_user_session_id(source, channel_id, user_id, thread_id)

        # Handle callback queries (approval buttons)
        if event_type == "callback" and text and text.startswith("plan:"):
            return await self._handle_callback(db, user_session_id, text, channel_id, thread_id)

        # Ensure there's an active session
        session = await get_active_session(db, user_session_id)
        if session is None:
            session = await create_session(
                db,
                user_session_id=user_session_id,
                source=source,
                channel_id=channel_id,
                thread_id=thread_id or None,
            )

        # Update thread_id if just created forum topic
        if thread_id and not session.thread_id:
            await update_session_thread_id(db, session.session_id, thread_id)
            session = await get_session(db, session.session_id)

        if observe_only:
            await self._record_observation(db, session.session_id, user_display_name, text)
            return []

        return await self._route_message(db, session, text, thread_id)

    async def _route_message(
        self, db, session: PlanningSession, text: str, thread_id: str
    ) -> list[dict]:
        sid = session.session_id
        reply_thread = thread_id or session.thread_id or ""
        status = session.status
        active_mode = await self._get_mode(db, sid)

        # ── Shortcut commands (/mvp, /launch, etc.) ──────────────────────────
        if text.startswith("/"):
            parts = text.split(maxsplit=1)
            raw_cmd = parts[0].lstrip("/").strip()
            cmd = raw_cmd.split("@", 1)[0].lower()
            rest = parts[1].strip() if len(parts) > 1 else ""
            logger.info(
                "[RouteMessage] sid=%s cmd=%s status=%s user_session_id=%s",
                sid[:8],
                cmd,
                status,
                session.user_session_id,
            )

            if cmd in ("teacher", "explain", "help"):
                await self._set_mode(db, sid, MODE_TEACHER)
                if not rest:
                    return [{
                        "text": "What would you like to learn about?",
                        "thread_id": reply_thread,
                        "reply_markup": None,
                        "active_mode": MODE_TEACHER,
                        "mirror_channel_name": "teacher",
                    }]
                return await self._handle_teacher(db, sid, rest, reply_thread)

            if cmd == "planner":
                await self._set_mode(db, sid, MODE_PLANNER)
                summary = await self._render_planner_context_summary(db, sid)
                switch_reply = {
                    "text": f"Switched to planner mode.\nRecent context:\n{summary}",
                    "thread_id": reply_thread,
                    "reply_markup": None,
                    "active_mode": MODE_PLANNER,
                }
                if rest:
                    planner_reply = await self._handle_planner_message(db, sid, rest, reply_thread)
                    return [switch_reply, planner_reply]
                return [switch_reply]

            if cmd in ("review-technical", "review_technical"):
                logger.info("[ReviewCommand] technical review for sid=%s", sid[:8])
                await self._set_mode(db, sid, MODE_PLANNER)
                return await self._handle_review(db, sid, "technical", reply_thread)

            if cmd in ("review-business", "review_business"):
                logger.info("[ReviewCommand] business review for sid=%s", sid[:8])
                await self._set_mode(db, sid, MODE_PLANNER)
                return await self._handle_review(db, sid, "business", reply_thread)

            if cmd == "finalize":
                await self._set_mode(db, sid, MODE_PLANNER)
                return await self._handle_finalize(db, session, reply_thread)

            if cmd == "cancel":
                await update_session_status(db, sid, "CANCELLED")
                return [{"text": "Planning session cancelled.", "thread_id": reply_thread, "reply_markup": None}]

            if cmd == "compact":
                await self._set_mode(db, sid, MODE_PLANNER)
                return [await self._handle_compact(db, session, reply_thread)]

            if cmd in ("feed_to_planner", "feed"):
                await self._set_mode(db, sid, MODE_PLANNER)
                return [
                    await self._handle_feed_to_planner(
                        db,
                        session,
                        reply_thread,
                        compact_first=False,
                    )
                ]

            if cmd in ("compact_feed_to_planner", "compactfeed"):
                await self._set_mode(db, sid, MODE_PLANNER)
                return await self._handle_compact_and_feed(db, session, reply_thread)

            shortcut = get_shortcut(cmd)
            if shortcut:
                await self._set_mode(db, sid, MODE_PLANNER)
                return await self._apply_shortcut(db, session, shortcut, rest, reply_thread)

        # ── Regular message ──────────────────────────────────────────────────
        if active_mode == MODE_TEACHER:
            return [await self._handle_teacher_message(db, sid, text, reply_thread)]

        if status in ("COLLECTING_GOAL", "DISCUSSING"):
            return [await self._handle_planner_message(db, sid, text, reply_thread)]

        if status == "FINALIZING":
            # In FINALIZING, any text is treated as further discussion
            return [await self._handle_planner_message(db, sid, text, reply_thread)]

        return [{"text": "This planning session is complete. Start a new one by sending your goal.", "thread_id": reply_thread, "reply_markup": None}]

    async def _apply_shortcut(
        self, db, session: PlanningSession, shortcut, extra_context: str, thread_id: str
    ) -> list[dict]:
        sid = session.session_id
        await update_session_title(db, sid, shortcut.title)
        await update_session_status(db, sid, "DISCUSSING")

        intro = (
            f"**{shortcut.title}** shortcut loaded.\n\n"
            f"**Goal:** {shortcut.goal}\n\n"
            f"**Divisions:** {', '.join(shortcut.divisions)}\n\n"
            f"**Pre-filled steps:**\n" +
            "\n".join(f"{i+1}. {s}" for i, s in enumerate(shortcut.steps)) +
            "\n\nYou can now refine these details. "
            "When ready, type `/finalize` to generate the full plan."
        )

        if extra_context:
            intro += f"\n\n*Additional context:* {extra_context}"

        await add_turn(db, sid, "planner", intro)
        return [{"text": intro, "thread_id": thread_id, "reply_markup": None}]

    async def _handle_review(
        self, db, session_id: str, review_type: str, thread_id: str
    ) -> list[dict]:
        plan = await get_latest_plan(db, session_id)
        logger.info(
            "[HandleReview] session_id=%s type=%s plan_exists=%s",
            session_id[:8],
            review_type,
            bool(plan),
        )
        
        # If no saved plan, generate a tmp plan from current conversation
        if not plan:
            logger.info(
                "[HandleReview] No saved plan, generating review from conversation history"
            )
            history = await get_turns(db, session_id, limit=20)
            if not history:
                return [{"text": "No discussion yet. Please share your goal first.", "thread_id": thread_id, "reply_markup": None}]
            
            # Generate a quick synthesis from conversation for reviewing
            plan = "### Current Discussion Summary\n\n"
            for turn in history[-10:]:  # Last 10 turns
                role = turn["role"].title()
                content = turn["content"][:100]
                plan += f"**{role}**: {content}\n"
            plan += "\n*(Generated from current conversation for review purposes)*"

        if review_type == "technical":
            result = await self._tech_reviewer.review(plan)
            prefix = "**Technical Review:**\n\n"
            progress = "🧠 Running technical review... checking architecture, risks, and feasibility."
        else:
            result = await self._biz_reviewer.review(plan)
            prefix = "**Business Review:**\n\n"
            progress = "🧠 Running business review... checking value, prioritization, and GTM risks."

        await add_turn(db, session_id, "reviewer", prefix + result)
        return [
            {
                "text": progress,
                "thread_id": thread_id,
                "reply_markup": None,
                "active_mode": f"review_{review_type}",
                "mirror_channel_name": f"review-{review_type}",
            },
            {
                "text": prefix + result,
                "thread_id": thread_id,
                "reply_markup": None,
                "active_mode": f"review_{review_type}",
                "mirror_channel_name": f"review-{review_type}",
            },
        ]

    async def _handle_teacher(
        self, db, session_id: str, question: str, thread_id: str
    ) -> list[dict]:
        if not question:
            return [{
                "text": "What would you like to learn about?",
                "thread_id": thread_id,
                "reply_markup": None,
                "active_mode": MODE_TEACHER,
                "mirror_channel_name": "teacher",
            }]
        return [await self._handle_teacher_message(db, session_id, question, thread_id)]

    async def _record_observation(
        self,
        db,
        session_id: str,
        user_display_name: str,
        text: str,
    ) -> None:
        """Store passive group messages without generating a planner reply."""
        if not text.strip():
            return
        content = f"[{user_display_name}] {text.strip()}"
        await add_turn(db, session_id, "user", content)

    async def _handle_planner_message(
        self, db, session_id: str, text: str, thread_id: str
    ) -> dict:
        await update_session_status(db, session_id, "DISCUSSING")
        await add_turn(db, session_id, "user", text)
        history = await get_turns(db, session_id)
        planner_history = self._extract_planner_turns(history[:-1])
        reply = await self._planner.respond(planner_history, text)
        await add_turn(db, session_id, "planner", reply)
        return {"text": reply, "thread_id": thread_id, "reply_markup": None, "active_mode": MODE_PLANNER}

    async def _handle_teacher_message(
        self, db, session_id: str, question: str, thread_id: str
    ) -> dict:
        plan = await get_latest_plan(db, session_id)
        await add_turn(db, session_id, "teacher_user", question)
        history = await get_turns(db, session_id, limit=20)
        teacher_history = [
            turn for turn in history if turn.get("role") in {"teacher_user", "teacher", "user", "planner"}
        ]
        answer = await self._teacher.teach(question, plan_context=plan or "", history=teacher_history)
        await add_turn(db, session_id, "teacher", answer)
        return {
            "text": answer,
            "thread_id": thread_id,
            "reply_markup": None,
            "active_mode": MODE_TEACHER,
            "mirror_channel_name": "teacher",
        }

    async def _set_mode(self, db, session_id: str, mode: str) -> None:
        await add_turn(db, session_id, "system", f"{MODE_MARKER_PREFIX}{mode}")

    async def _get_mode(self, db, session_id: str) -> str:
        history = await get_turns(db, session_id, limit=30)
        for turn in reversed(history):
            if turn.get("role") == "system" and turn.get("content", "").startswith(MODE_MARKER_PREFIX):
                return turn["content"][len(MODE_MARKER_PREFIX):].strip() or MODE_PLANNER
        return MODE_PLANNER

    def _extract_planner_turns(self, turns: list[dict]) -> list[dict]:
        return [t for t in turns if t.get("role") in {"user", "planner", "reviewer"}]

    async def _render_planner_context_summary(self, db, session_id: str) -> str:
        turns = await get_turns(db, session_id, limit=40)
        planner_turns = [t for t in turns if t.get("role") in {"user", "planner"}]
        if not planner_turns:
            return "No prior planner context found."
        lines: list[str] = []
        for turn in planner_turns[-6:]:
            role = "User" if turn.get("role") == "user" else "Planner"
            content = str(turn.get("content", "")).replace("\n", " ").strip()
            if len(content) > 120:
                content = content[:120] + "..."
            lines.append(f"- {role}: {content}")
        return "\n".join(lines)

    async def _latest_compact_summary(self, db, session_id: str) -> str:
        turns = await get_turns(db, session_id, limit=80)
        for turn in reversed(turns):
            if turn.get("role") != "system":
                continue
            content = str(turn.get("content", ""))
            if content.startswith(COMPACT_MARKER_PREFIX):
                return content[len(COMPACT_MARKER_PREFIX):].strip()
        return ""

    async def _build_compact_summary(self, db, session: PlanningSession) -> str:
        # In Telegram topic chats, compact across all user sessions sharing the same topic.
        if session.source == "telegram" and session.thread_id:
            turns = await get_scope_turns(
                db,
                source=session.source,
                channel_id=session.channel_id,
                thread_id=session.thread_id,
                limit=120,
            )
        else:
            turns = await get_turns(db, session.session_id, limit=60)

        summary_candidates = [
            t for t in turns if t.get("role") in {"user", "planner", "reviewer", "teacher", "teacher_user"}
        ]
        if not summary_candidates:
            return "No discussion history yet."

        transcript_lines: list[str] = []
        for turn in summary_candidates[-20:]:
            role = str(turn.get("role", "unknown")).upper()
            content = str(turn.get("content", "")).strip()
            if len(content) > 400:
                content = content[:400] + "..."
            transcript_lines.append(f"{role}: {content}")

        compact_prompt = (
            "\n".join(transcript_lines)
        )
        return await self._compact.compact(compact_prompt)

    async def _handle_compact(self, db, session: PlanningSession, thread_id: str) -> dict:
        summary = await self._build_compact_summary(db, session)
        await add_turn(db, session.session_id, "system", f"{COMPACT_MARKER_PREFIX}{summary}")
        return {
            "text": f"Context compacted successfully:\n\n{summary}",
            "thread_id": thread_id,
            "reply_markup": None,
            "active_mode": MODE_PLANNER,
        }

    async def _handle_feed_to_planner(
        self,
        db,
        session: PlanningSession,
        thread_id: str,
        compact_first: bool,
    ) -> dict:
        summary = ""
        session_id = session.session_id
        if compact_first:
            summary = await self._build_compact_summary(db, session)
            await add_turn(db, session_id, "system", f"{COMPACT_MARKER_PREFIX}{summary}")
        else:
            summary = await self._latest_compact_summary(db, session_id)
            if not summary:
                summary = await self._build_compact_summary(db, session)
                await add_turn(db, session_id, "system", f"{COMPACT_MARKER_PREFIX}{summary}")

        context_tail = await self._render_planner_context_summary(db, session_id)
        feed_prompt = (
            "Use this compacted context as memory and continue planning with the best next step.\n\n"
            f"Summary:\n{summary}\n\n"
            f"Recent turns:\n{context_tail}"
        )
        return await self._handle_planner_message(db, session_id, feed_prompt, thread_id)

    async def _handle_compact_and_feed(self, db, session: PlanningSession, thread_id: str) -> list[dict]:
        compact_reply = await self._handle_compact(db, session, thread_id)
        feed_reply = await self._handle_feed_to_planner(db, session, thread_id, compact_first=False)
        return [compact_reply, feed_reply]

    async def _handle_finalize(
        self, db, session: PlanningSession, thread_id: str
    ) -> list[dict]:
        sid = session.session_id
        await update_session_status(db, sid, "FINALIZING")
        history = await get_turns(db, sid)
        plan_text = await self._planner.generate_plan(history, context={})
        await save_plan_snapshot(db, sid, plan_text)
        await add_turn(db, sid, "planner", plan_text)

        # Build approval inline buttons
        reply_markup = _approval_keyboard(sid)

        intro = plan_text + "\n\n---\n*Does this plan look good?*"
        return [{"text": intro, "thread_id": thread_id, "reply_markup": reply_markup}]

    async def _handle_callback(
        self, db, user_session_id: str, callback_data: str, channel_id: str, thread_id: str
    ) -> list[dict]:
        # Format: "plan:{session_id}:approve|reject"
        parts = callback_data.split(":")
        if len(parts) != 3:
            return []
        _, session_id, action = parts
        session = await get_session(db, session_id)
        if session is None:
            return [{"text": "Session not found.", "thread_id": thread_id, "reply_markup": None}]

        reply_thread = thread_id or session.thread_id or ""

        if action == CALLBACK_APPROVE:
            await update_session_status(db, session_id, "COMPLETE")
            plan_text = await get_latest_plan(db, session_id)
            await _send_to_orchestrator(session, plan_text or "")
            return [{"text": "✅ Plan approved! Sending to orchestrator...", "thread_id": reply_thread, "reply_markup": None}]

        if action == CALLBACK_REJECT:
            await update_session_status(db, session_id, "DISCUSSING")
            return [{"text": "Plan rejected. Let's refine it. What would you like to change?", "thread_id": reply_thread, "reply_markup": None}]

        return []


def _approval_keyboard(session_id: str) -> dict:
    """Build a Telegram InlineKeyboardMarkup for plan approval."""
    return {
        "inline_keyboard": [[
            {"text": "✅ Approve", "callback_data": f"plan:{session_id}:{CALLBACK_APPROVE}"},
            {"text": "✏️ Revise", "callback_data": f"plan:{session_id}:{CALLBACK_REJECT}"},
        ]]
    }


async def _send_to_orchestrator(session: PlanningSession, plan_text: str) -> None:
    """Forward the approved plan to the orchestrator service."""

    # Parse plan_text (Markdown format) to extract structured fields
    lines = plan_text.split("\n")
    title = "Plan"
    goal = ""
    divisions: list[str] = []
    steps = []
    acceptance_criteria = []
    
    current_section = None
    for line in lines:
        line = line.strip()
        if not line:
            continue
        
        if line.startswith("##"):
            section_name = line.lstrip("#").strip().lower()
            if "goal" in section_name:
                current_section = "goal"
            elif "division" in section_name or "team" in section_name:
                current_section = "divisions"
            elif "step" in section_name:
                current_section = "steps"
            elif "criteria" in section_name or "acceptance" in section_name:
                current_section = "criteria"
            else:
                current_section = None
        elif current_section and (
            line.startswith("- ")
            or line.startswith("* ")
            or (line[:2].isdigit() and "." in line)
        ):
            content = line
            if line.startswith("- ") or line.startswith("* "):
                content = line[2:].strip()
            elif "." in line:
                content = line.split(".", 1)[1].strip()

            if current_section == "divisions":
                divisions.append(content)
            elif current_section == "steps":
                steps.append(content)
            elif current_section == "criteria":
                acceptance_criteria.append(content)
        elif current_section == "goal" and line and not line.startswith("#"):
            goal = line if not goal else f"{goal} {line}"
    
    # Fallback: extract from first lines if no structure found
    if not goal:
        goal = plan_text[:200].replace("#", "").replace("*", "").strip()
    if not title or title == "Plan":
        title = plan_text.split("\n")[0].replace("#", "").strip()[:100] or "Plan"

    # Normalize free-form division strings to orchestrator registry keys.
    known_divisions = ["engineering", "sales"]
    normalized_divisions: list[str] = []
    for raw in divisions:
        text = raw.lower()
        if "engineering" in text or "engineer" in text or "development" in text or "tech" in text:
            normalized_divisions.append("engineering")
            continue
        if "sales" in text or "business" in text or "market" in text or "growth" in text:
            normalized_divisions.append("sales")
            continue

    # Deduplicate while preserving order.
    dedup_divisions: list[str] = []
    for d in normalized_divisions:
        if d not in dedup_divisions:
            dedup_divisions.append(d)
    
    payload = {
        "plan_id": session.session_id,
        "title": title or "Approved Plan",
        "goal": goal or "See plan text",
        "divisions": dedup_divisions or known_divisions,
        "steps": steps or [],
        "acceptance_criteria": acceptance_criteria or [],
        "reply_source": session.source,
        "reply_channel_id": session.channel_id,
        "reply_thread_id": session.thread_id or "",
    }
    try:
        async with httpx.AsyncClient(timeout=15) as client:
            r = await client.post(
                f"{settings.orchestrator_url}/plan/execute",
                json=payload,
            )
            r.raise_for_status()
            logger.info("Plan sent to orchestrator: session=%s", session.session_id)
    except Exception as exc:
        logger.error("Failed to send plan to orchestrator: %s", exc)
