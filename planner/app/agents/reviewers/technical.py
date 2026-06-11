"""Technical feasibility reviewer."""

from __future__ import annotations

import logging

from langchain_core.messages import HumanMessage, SystemMessage

from ..llm import build_planner_llm

logger = logging.getLogger(__name__)

_SYSTEM = """You are a senior software architect reviewing an entrepreneurial plan.
Your job is to identify technical risks, missing steps, architecture issues, or unrealistic
technical assumptions. Be specific and constructive. Keep your review concise (3-7 bullet points).
Focus only on technical aspects — infrastructure, security, scalability, implementation feasibility.
"""


class TechnicalReviewer:
    def __init__(self) -> None:
        self._llm = build_planner_llm(fast=True)

    async def review(self, plan_text: str) -> str:
        messages = [
            SystemMessage(content=_SYSTEM),
            HumanMessage(content=f"Please review this plan:\n\n{plan_text}"),
        ]
        response = await self._llm.ainvoke(messages)
        return response.content
