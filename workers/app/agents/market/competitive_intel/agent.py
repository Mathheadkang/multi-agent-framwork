"""Competitive intelligence synthesizer — aggregates and structures competitive data."""

from __future__ import annotations

import pathlib

from ...base import BaseAgent  # type: ignore[import]
from ...llm_builder import build_llm  # type: ignore[import]


class Agent(BaseAgent):
    name = "competitive_intel"
    division = "market"
    display_name = "Competitive Intel"
    description = (
        "Aggregates and synthesizes competitive intelligence from scraped data, review "
        "platforms (G2, Trustpilot), and news sources. Produces structured competitive "
        "summaries with per-competitor breakdowns and cross-competitor comparison tables. "
        "Best for: feature gap analysis, pricing intelligence, SWOT synthesis."
    )
    capabilities = ["competitive_analysis", "market_research", "synthesis"]
    supported_contracts = ["market.competitive_intel"]

    async def run(self, message, session_id, history, db, progress_callback=None) -> str:
        llm = build_llm()
        prompt = (pathlib.Path(__file__).parent / "agent.md").read_text(encoding="utf-8")

        messages = [{"role": "system", "content": prompt}]
        for turn in history:
            messages.append({"role": turn["role"], "content": turn["content"]})
        messages.append({"role": "user", "content": message})

        if progress_callback:
            full: list[str] = []
            buf: list[str] = []
            async for chunk in llm.astream(messages):
                buf.append(chunk.content)
                full.append(chunk.content)
                if len("".join(buf)) >= 300:
                    await progress_callback("".join(buf))
                    buf = []
            if buf:
                await progress_callback("".join(buf))
            return "".join(full)

        resp = await llm.ainvoke(messages)
        return resp.content
