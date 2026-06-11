"""TechnicalReviewer and BusinessReviewer — review the plan from their respective angles."""

from __future__ import annotations

import logging

from langchain_core.messages import HumanMessage, SystemMessage

from .llm import build_planner_llm

logger = logging.getLogger(__name__)

_TECHNICAL_SYSTEM = """You are a senior software architect reviewing an entrepreneurial plan.
Your job is to identify technical risks, missing steps, architecture issues, or unrealistic
technical assumptions. Be specific and constructive. Keep your review concise (3-7 bullet points).
Focus only on technical aspects — infrastructure, security, scalability, implementation feasibility.
"""

_BUSINESS_SYSTEM = """You are a seasoned business strategist reviewing an entrepreneurial plan.
Your job is to identify business risks, missing market validation, unclear monetization,
or weak competitive positioning. Be specific and constructive. Keep your review concise
(3-7 bullet points). Focus only on business aspects — market fit, revenue, competition, go-to-market.
"""


class TechnicalReviewer:
    def __init__(self) -> None:
        self._llm = build_planner_llm(fast=True)

    async def review(self, plan_text: str) -> str:
        messages = [
            SystemMessage(content=_TECHNICAL_SYSTEM),
            HumanMessage(content=f"Please review this plan:\n\n{plan_text}"),
        ]
        response = await self._llm.ainvoke(messages)
        return response.content


class BusinessReviewer:
    def __init__(self) -> None:
        self._llm = build_planner_llm(fast=True)

    async def review(self, plan_text: str) -> str:
        messages = [
            SystemMessage(content=_BUSINESS_SYSTEM),
            HumanMessage(content=f"Please review this plan:\n\n{plan_text}"),
        ]
        response = await self._llm.ainvoke(messages)
        return response.content
