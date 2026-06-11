"""Outreach specialist agent — campaigns, sequences, and messaging frameworks."""

from __future__ import annotations

import pathlib

from ...base import BaseAgent  # type: ignore[import]
from ...llm_builder import build_llm  # type: ignore[import]


class Agent(BaseAgent):
    name = "outreach"
    division = "sales"
    display_name = "Outreach Specialist"
    description = (
        "Crafts outreach campaigns, email sequences, and messaging frameworks. "
        "Best for: cold email, LinkedIn outreach, ICP targeting, A/B copy testing."
    )
    capabilities = ["outreach_campaign", "messaging_framework"]
    supported_contracts = ["sales.outreach_task"]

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
