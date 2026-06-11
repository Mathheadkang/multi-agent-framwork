"""Financial data collector — price history, fundamentals, filings from Yahoo Finance / Alpha Vantage / SEC EDGAR."""

from __future__ import annotations

import pathlib

from ...base import BaseAgent  # type: ignore[import]
from ...llm_builder import build_llm  # type: ignore[import]


class Agent(BaseAgent):
    name = "financial"
    division = "data"
    display_name = "Financial Data Collector"
    description = (
        "Collects financial market data: price history, dividends, fundamentals, "
        "SEC filings, and indices. Connects to Yahoo Finance (yfinance), "
        "Alpha Vantage, or SEC EDGAR depending on the contract. "
        "Best for: equity research data, time series datasets, filing analysis."
    )
    capabilities = ["collect_financial_data", "market_data", "time_series"]
    supported_contracts = ["data.financial_collection"]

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
