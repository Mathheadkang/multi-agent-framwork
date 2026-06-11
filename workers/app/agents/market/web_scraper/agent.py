"""General web scraping agent — extracts structured content from URLs or site patterns."""

from __future__ import annotations

import pathlib

from ...base import BaseAgent  # type: ignore[import]
from ...llm_builder import build_llm  # type: ignore[import]


class Agent(BaseAgent):
    name = "web_scraper"
    division = "market"
    display_name = "Web Scraper"
    description = (
        "General-purpose web scraping agent. Given URLs or site patterns, extracts "
        "structured content. Supports static pages (httpx + BS4) and JS-rendered pages "
        "(Playwright). Best for: competitor site scraping, review platform extraction, "
        "news and blog content collection."
    )
    capabilities = ["web_scrape", "competitive_intel", "content_extraction"]
    supported_contracts = ["market.competitive_intel", "market.social_collection"]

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
