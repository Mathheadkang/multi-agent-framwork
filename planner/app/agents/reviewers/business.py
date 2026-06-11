"""Business / market reviewer."""

from __future__ import annotations

import logging

from langchain_core.messages import HumanMessage, SystemMessage

from ..llm import build_planner_llm

logger = logging.getLogger(__name__)

_SYSTEM = """You are a seasoned business strategist reviewing an entrepreneurial plan.
Your job is to identify business risks, missing market validation, unclear monetization,
or weak competitive positioning. Be specific and constructive. Keep your review concise
(3-7 bullet points). Focus only on business aspects — market fit, revenue, competition, go-to-market.
"""


class BusinessReviewer:
    def __init__(self) -> None:
        self._llm = build_planner_llm(fast=True)

    async def review(self, plan_text: str) -> str:
        messages = [
            SystemMessage(content=_SYSTEM),
            HumanMessage(content=f"Please review this plan:\n\n{plan_text}"),
        ]
        response = await self._llm.ainvoke(messages)
        return response.content
