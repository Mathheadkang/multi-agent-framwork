"""PlannerAgent — drives the iterative goal-clarification conversation."""

from __future__ import annotations

import logging

from langchain_core.messages import AIMessage, HumanMessage, SystemMessage

from .llm import build_planner_llm

logger = logging.getLogger(__name__)

_SYSTEM_PROMPT = """You are a strategic planning assistant helping a founder or entrepreneur
clarify and structure their goal into an actionable plan.

Your role:
1. Ask focused questions to understand the goal, scope, and constraints.
2. After 2-3 exchanges, synthesize what you've learned into a structured plan.
3. Present the plan as Markdown with sections:
   ## Goal
   ## Divisions Involved
   ## Steps
   ## Acceptance Criteria

Be concise. Ask one question at a time. When you have enough context, produce the plan.
If the user sends /finalize, produce the plan immediately with what you know.
If the user sends /review-technical or /review-business, acknowledge that a review has been requested.
"""


class PlannerAgent:
    """Conversational agent that helps the user build a structured plan."""

    def __init__(self) -> None:
        self._llm = build_planner_llm(fast=False)

    async def respond(self, history: list[dict], user_message: str) -> str:
        """Generate the planner's next message.

        Args:
            history: Prior turns [{"role": "user"|"planner", "content": str}]
            user_message: The user's latest message.

        Returns:
            The planner's reply.
        """
        messages = [SystemMessage(content=_SYSTEM_PROMPT)]
        for turn in history:
            role = turn["role"]
            content = turn["content"]
            if role == "user":
                messages.append(HumanMessage(content=content))
            else:
                messages.append(AIMessage(content=content))
        messages.append(HumanMessage(content=user_message))

        response = await self._llm.ainvoke(messages)
        return response.content

    async def generate_plan(self, history: list[dict], context: dict) -> str:
        """Force-generate a structured plan from the conversation so far."""
        finalize_msg = (
            "Based on our conversation, please now produce the final structured plan "
            "in the Markdown format described. Include all sections."
        )
        if context:
            ctx_lines = "\n".join(f"- {k}: {v}" for k, v in context.items())
            finalize_msg += f"\n\nAdditional context:\n{ctx_lines}"
        return await self.respond(history, finalize_msg)
