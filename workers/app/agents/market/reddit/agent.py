"""Reddit scraper agent — collects posts and comments from subreddits by keyword."""

from __future__ import annotations

import pathlib

from ...base import BaseAgent  # type: ignore[import]
from ...llm_builder import build_llm  # type: ignore[import]


class Agent(BaseAgent):
    name = "reddit"
    division = "market"
    display_name = "Reddit Scraper"
    description = (
        "Scrapes posts and comments from specified subreddits, filtered by keyword "
        "and engagement threshold. Outputs structured JSONL records. "
        "Best for: community feedback, user pain points, demand signals."
    )
    capabilities = ["collect_reddit", "social_listening", "forum_scraping"]
    supported_contracts = ["market.social_collection"]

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
