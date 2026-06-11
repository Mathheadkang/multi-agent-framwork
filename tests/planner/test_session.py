"""Tests for the planning session state machine (without LLM calls)."""
import pytest
from unittest.mock import AsyncMock, MagicMock, patch

from app.session import PlannerSession, _approval_keyboard
from app.store import create_session, get_active_session, get_session


# ── Helpers ────────────────────────────────────────────────────────────────────

def _make_session_handler():
    """Build a PlannerSession with all LLM agents mocked."""
    handler = PlannerSession.__new__(PlannerSession)
    handler._planner = MagicMock()
    handler._planner.respond = AsyncMock(return_value="What is your goal?")
    handler._planner.generate_plan = AsyncMock(return_value="## Goal\nBuild MVP\n\n## Steps\n1. Step 1")
    handler._compact = MagicMock()
    handler._compact.compact = AsyncMock(return_value="Goal: build MVP. Constraints: 2 weeks.")
    handler._tech_reviewer = MagicMock()
    handler._tech_reviewer.review = AsyncMock(return_value="Tech looks good.")
    handler._biz_reviewer = MagicMock()
    handler._biz_reviewer.review = AsyncMock(return_value="Business model is solid.")
    handler._teacher = MagicMock()
    handler._teacher.teach = AsyncMock(return_value="Here is an explanation.")
    return handler


async def _send_event(handler, db, text, uid="telegram:100:5:42", event_type="message", thread_id="5"):
    return await handler.handle_event(
        db=db,
        source="telegram",
        channel_id="100",
        user_id="42",
        user_display_name="testuser",
        text=text,
        thread_id=thread_id,
        event_type=event_type,
    )


# ── State machine tests ────────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_first_message_creates_session(db_session):
    handler = _make_session_handler()
    replies = await _send_event(handler, db_session, "I want to build a SaaS")
    assert len(replies) == 1
    assert "What is your goal?" in replies[0]["text"]

    # Session should be created
    session = await get_active_session(db_session, "telegram:100:5:42")
    assert session is not None
    assert session.status == "DISCUSSING"


@pytest.mark.asyncio
async def test_second_message_continues_session(db_session):
    handler = _make_session_handler()
    await _send_event(handler, db_session, "Build a SaaS")
    await _send_event(handler, db_session, "For small businesses")

    # Session stays in DISCUSSING
    session = await get_active_session(db_session, "telegram:100:5:42")
    assert session.status == "DISCUSSING"


@pytest.mark.asyncio
async def test_finalize_generates_plan_with_buttons(db_session):
    handler = _make_session_handler()
    await _send_event(handler, db_session, "Build a SaaS")
    replies = await _send_event(handler, db_session, "/finalize")

    assert len(replies) == 1
    assert "## Goal" in replies[0]["text"]
    assert replies[0]["reply_markup"] is not None
    # Should contain approve and reject buttons
    buttons = replies[0]["reply_markup"]["inline_keyboard"][0]
    button_texts = {b["text"] for b in buttons}
    assert any("Approve" in t for t in button_texts)
    assert any("Revise" in t for t in button_texts)

    session = await get_active_session(db_session, "telegram:100:5:42")
    assert session.status == "FINALIZING"


@pytest.mark.asyncio
async def test_shortcut_mvp_applies_template(db_session):
    handler = _make_session_handler()
    replies = await _send_event(handler, db_session, "/mvp")

    assert len(replies) == 1
    text = replies[0]["text"]
    assert "Build an MVP" in text or "MVP" in text

    session = await get_active_session(db_session, "telegram:100:5:42")
    assert session.status == "DISCUSSING"


@pytest.mark.asyncio
async def test_review_technical_no_plan(db_session):
    handler = _make_session_handler()
    await _send_event(handler, db_session, "Hello")
    replies = await _send_event(handler, db_session, "/review-technical")

    # No plan yet → should return a "no plan" message
    assert any("plan" in r["text"].lower() for r in replies)


@pytest.mark.asyncio
async def test_review_technical_with_plan(db_session):
    handler = _make_session_handler()
    await _send_event(handler, db_session, "Build a SaaS")
    await _send_event(handler, db_session, "/finalize")
    replies = await _send_event(handler, db_session, "/review-technical")

    assert len(replies) == 1
    assert "Technical Review" in replies[0]["text"]


@pytest.mark.asyncio
async def test_teacher_command(db_session):
    handler = _make_session_handler()
    await _send_event(handler, db_session, "Build a SaaS")
    replies = await _send_event(handler, db_session, "/teacher what is an API?")

    assert len(replies) == 1
    assert "explanation" in replies[0]["text"].lower() or replies[0]["text"] != ""


@pytest.mark.asyncio
async def test_cancel_command(db_session):
    handler = _make_session_handler()
    await _send_event(handler, db_session, "Build a SaaS")
    replies = await _send_event(handler, db_session, "/cancel")

    assert any("cancel" in r["text"].lower() for r in replies)
    active = await get_active_session(db_session, "telegram:100:5:42")
    assert active is None  # cancelled session is not "active"


@pytest.mark.asyncio
async def test_different_topics_have_isolated_sessions(db_session):
    handler = _make_session_handler()

    await _send_event(handler, db_session, "Topic A message", thread_id="11")
    await _send_event(handler, db_session, "Topic B message", thread_id="22")

    session_a = await get_active_session(db_session, "telegram:100:11:42")
    session_b = await get_active_session(db_session, "telegram:100:22:42")
    assert session_a is not None
    assert session_b is not None
    assert session_a.session_id != session_b.session_id


@pytest.mark.asyncio
async def test_compact_command_saves_summary_marker(db_session):
    handler = _make_session_handler()
    handler._compact.compact = AsyncMock(return_value="Goal: build MVP. Constraints: 2 weeks.")
    await _send_event(handler, db_session, "I need a quick MVP plan")

    replies = await _send_event(handler, db_session, "/compact")
    assert len(replies) == 1
    assert "Context compacted" in replies[0]["text"]


@pytest.mark.asyncio
async def test_feed_to_planner_uses_summary_path(db_session):
    handler = _make_session_handler()

    async def _fake_respond(history, message):
        return "Planner next step based on compacted context."

    handler._planner.respond = AsyncMock(side_effect=_fake_respond)
    handler._compact.compact = AsyncMock(return_value="Goal: launch test feature.")
    await _send_event(handler, db_session, "We need to launch in 2 weeks")

    replies = await _send_event(handler, db_session, "/feed_to_planner")
    assert len(replies) == 1
    assert "Planner next step" in replies[0]["text"]


@pytest.mark.asyncio
async def test_compact_feed_to_planner_runs_two_steps(db_session):
    handler = _make_session_handler()

    async def _fake_respond(history, message):
        return "Planner follow-up after compact and feed."

    handler._planner.respond = AsyncMock(side_effect=_fake_respond)
    handler._compact.compact = AsyncMock(return_value="Goal: define scope.")
    await _send_event(handler, db_session, "Need project scope")

    replies = await _send_event(handler, db_session, "/compact_feed_to_planner")
    assert len(replies) == 2
    assert "Context compacted" in replies[0]["text"]
    assert "Planner follow-up" in replies[1]["text"]


@pytest.mark.asyncio
async def test_compact_in_group_topic_includes_other_users_history(db_session):
    handler = _make_session_handler()

    await handler.handle_event(
        db=db_session,
        source="telegram",
        channel_id="100",
        user_id="42",
        user_display_name="alice",
        text="User A message",
        thread_id="88",
        event_type="message",
    )
    await handler.handle_event(
        db=db_session,
        source="telegram",
        channel_id="100",
        user_id="99",
        user_display_name="bob",
        text="User B message",
        thread_id="88",
        event_type="message",
    )

    await handler.handle_event(
        db=db_session,
        source="telegram",
        channel_id="100",
        user_id="42",
        user_display_name="alice",
        text="/compact",
        thread_id="88",
        event_type="message",
    )

    assert handler._compact.compact.await_count >= 1
    transcript = handler._compact.compact.await_args.args[0]
    assert "User A message" in transcript
    assert "User B message" in transcript


@pytest.mark.asyncio
async def test_compact_command_with_bot_suffix_is_recognized(db_session):
    handler = _make_session_handler()
    await _send_event(handler, db_session, "Need summary context")

    replies = await _send_event(handler, db_session, "/compact@Xiaokang_working_bot")
    assert len(replies) == 1
    assert "Context compacted" in replies[0]["text"]


@pytest.mark.asyncio
async def test_observe_only_event_records_history_without_reply(db_session):
    handler = _make_session_handler()

    replies = await handler.handle_event(
        db=db_session,
        source="telegram",
        channel_id="100",
        user_id="55",
        user_display_name="carol",
        text="Passive group message",
        thread_id="77",
        event_type="message",
        observe_only=True,
    )

    assert replies == []

    await handler.handle_event(
        db=db_session,
        source="telegram",
        channel_id="100",
        user_id="42",
        user_display_name="alice",
        text="/compact",
        thread_id="77",
        event_type="message",
    )
    transcript = handler._compact.compact.await_args.args[0]
    assert "[carol] Passive group message" in transcript


@pytest.mark.asyncio
async def test_callback_approve(db_session):
    handler = _make_session_handler()
    await _send_event(handler, db_session, "Build a SaaS")
    finalize_replies = await _send_event(handler, db_session, "/finalize")

    # Get the session_id from the button callback_data
    buttons = finalize_replies[0]["reply_markup"]["inline_keyboard"][0]
    approve_btn = next(b for b in buttons if "Approve" in b["text"])
    callback_data = approve_btn["callback_data"]

    # Simulate approval callback
    with patch("app.session._send_to_orchestrator", new=AsyncMock()):
        replies = await _send_event(
            handler, db_session, callback_data, event_type="callback"
        )

    assert any("approved" in r["text"].lower() for r in replies)
    session_id = callback_data.split(":")[1]
    session = await get_session(db_session, session_id)
    assert session.status == "COMPLETE"


@pytest.mark.asyncio
async def test_callback_reject(db_session):
    handler = _make_session_handler()
    await _send_event(handler, db_session, "Build a SaaS")
    finalize_replies = await _send_event(handler, db_session, "/finalize")

    buttons = finalize_replies[0]["reply_markup"]["inline_keyboard"][0]
    reject_btn = next(b for b in buttons if "Revise" in b["text"])
    callback_data = reject_btn["callback_data"]

    replies = await _send_event(
        handler, db_session, callback_data, event_type="callback"
    )

    assert any("rejected" in r["text"].lower() or "refine" in r["text"].lower() for r in replies)
    session_id = callback_data.split(":")[1]
    session = await get_session(db_session, session_id)
    assert session.status == "DISCUSSING"


# ── Approval keyboard helper ───────────────────────────────────────────────────

def test_approval_keyboard_format():
    kb = _approval_keyboard("session-123")
    assert "inline_keyboard" in kb
    row = kb["inline_keyboard"][0]
    assert len(row) == 2
    approve = next(b for b in row if "Approve" in b["text"])
    assert approve["callback_data"] == "plan:session-123:approve"
    reject = next(b for b in row if "Revise" in b["text"])
    assert reject["callback_data"] == "plan:session-123:reject"
