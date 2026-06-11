"""TeacherAgent — explains concepts and answers questions about the plan or system."""

from __future__ import annotations

import logging

from langchain_core.messages import AIMessage, HumanMessage, SystemMessage

from .llm import build_planner_llm

logger = logging.getLogger(__name__)

_SYSTEM_PROMPT = """You are a knowledgeable teacher helping a founder understand concepts
related to their plan. You explain things clearly, using analogies where helpful.
You are patient, encouraging, and focused on building the user's understanding.

If the user asks about their plan, refer to it specifically.
If the user asks a general question about technology, business, or strategy, answer clearly.
Keep answers focused — 2-4 paragraphs maximum unless a longer explanation is needed.
"""


class TeacherAgent:
    def __init__(self) -> None:
        self._llm = build_planner_llm(fast=False)

    async def teach(
        self,
        question: str,
        plan_context: str = "",
        history: list[dict] | None = None,
    ) -> str:
        messages = [SystemMessage(content=_SYSTEM_PROMPT)]

        if plan_context:
            messages.append(
                AIMessage(content=f"[Current plan context]\n{plan_context}")
            )

        for turn in (history or []):
            role = turn["role"]
            content = turn["content"]
            if role == "user":
                messages.append(HumanMessage(content=content))
            else:
                messages.append(AIMessage(content=content))

        messages.append(HumanMessage(content=question))
        response = await self._llm.ainvoke(messages)
        return response.content
