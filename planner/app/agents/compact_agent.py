"""CompactAgent - dedicated summarizer for long planning conversations."""

from __future__ import annotations

from .llm import build_planner_llm


class CompactAgent:
    """Summarizes conversation history into a compact planning memory block."""

    def __init__(self) -> None:
        self._llm = build_planner_llm(fast=True)

    async def compact(self, transcript: str) -> str:
        prompt = (
            "You are a compacting agent for planning conversations. "
            "Summarize the transcript into four sections: Goal, Constraints, Decisions, Open Questions. "
            "Keep it concise and actionable, under 220 words.\n\n"
            "Transcript:\n"
            f"{transcript}"
        )
        response = await self._llm.ainvoke(
            [
                {"role": "system", "content": "You create compact memory for planning agents."},
                {"role": "user", "content": prompt},
            ]
        )
        return response.content
