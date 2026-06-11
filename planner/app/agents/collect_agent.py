"""CollectAgent — guides users through specifying a data collection task."""

from __future__ import annotations

import logging

from langchain_core.messages import AIMessage, HumanMessage, SystemMessage

from .llm import build_planner_llm

logger = logging.getLogger(__name__)

_SYSTEM_PROMPT = """You are a data collection specialist helping a user specify a data collection task precisely.

Your goal is to extract a complete, unambiguous collection spec through focused conversation.
You understand:
- Social media sources: Twitter/X API, Reddit (PRAW/Pushshift), Hacker News API, Product Hunt
- Web scraping: static pages (httpx + BeautifulSoup), JS-rendered (Playwright)
- Financial data: Yahoo Finance (yfinance), Alpha Vantage API, SEC EDGAR
- Text corpora: Project Gutenberg (Gutendex), arXiv API, Common Crawl, Reddit archives
- Collection parameters: keywords, hashtags, subreddits, tickers, time ranges, engagement filters, deduplication
- Output formats: JSONL, CSV, Parquet, plain text
- Schedules: one-time snapshot, daily, weekly recurring

Ask focused questions to determine:
1. WHAT to collect (subject matter, entities, topics)
2. WHERE from (specific platforms, APIs, sites)
3. FILTERS (keywords, time range, engagement threshold, language)
4. OUTPUT (format, schema, storage destination)
5. SCHEDULE (one-time or recurring, frequency)

Keep questions short and concrete — one or two at a time. Avoid jargon the user may not know.
If the user mentions a source you don't have specific details on, ask them to clarify the access method.

When the user asks to finalize, generate a structured collection spec in this Markdown format:

## Collection Spec

**Goal:** [one-sentence description]

**Sources:**
- [platform/API]: [specific targets — subreddits, accounts, keywords, etc.]

**Parameters:**
- Time range: [date range or relative period]
- Filters: [engagement threshold, language, keywords, etc.]
- Deduplication: [by URL / ID / content hash]

**Output:**
- Format: [JSONL / CSV / Parquet / Markdown]
- Schema: [key fields to include]
- Storage: [file path or destination]

**Schedule:** [one-time | daily | weekly]

**Acceptance Criteria:**
- [specific, measurable criteria]

Then add a DIVISIONS line (used internally, do not explain it to the user):
DIVISIONS: [comma-separated list from: market, data]

Division assignment rules:
- Social demand tracking → market, data
- Competitive intelligence → market, data
- Financial / raw data → data
- Text corpus / research papers → data
- Analysis report from existing data → market
"""


class CollectAgent:
    def __init__(self) -> None:
        self._llm = build_planner_llm(fast=False)
        self._fast_llm = build_planner_llm(fast=True)

    async def collect(
        self,
        message: str,
        shortcut_context: str = "",
        history: list[dict] | None = None,
    ) -> str:
        """Drive the collection specification conversation."""
        messages = [SystemMessage(content=_SYSTEM_PROMPT)]

        if shortcut_context:
            messages.append(
                AIMessage(content=f"[Collection template context loaded]\n{shortcut_context}")
            )

        for turn in (history or []):
            role = turn["role"]
            content = turn["content"]
            if role in ("user", "teacher_user"):
                messages.append(HumanMessage(content=content))
            else:
                messages.append(AIMessage(content=content))

        messages.append(HumanMessage(content=message))
        response = await self._llm.ainvoke(messages)
        return response.content

    async def infer_divisions(self, spec_text: str) -> list[str]:
        """Extract the DIVISIONS line from a finalized spec, or infer via LLM.

        Returns a list of division names, e.g. ["market", "data"].
        """
        # Try to parse DIVISIONS line from the spec
        for line in spec_text.splitlines():
            if line.strip().upper().startswith("DIVISIONS:"):
                raw = line.split(":", 1)[1].strip()
                divisions = [d.strip().lower() for d in raw.split(",") if d.strip()]
                valid = {"market", "data", "engineering", "sales"}
                filtered = [d for d in divisions if d in valid]
                if filtered:
                    return filtered

        # Fallback: ask fast LLM to infer
        prompt = (
            "Given this data collection spec, determine which divisions should handle it.\n"
            "Valid divisions: market (social, competitive, reports), data (raw collection, financial, corpus).\n"
            "Reply with ONLY a comma-separated list, e.g.: market, data\n\n"
            f"Spec:\n{spec_text[:2000]}"
        )
        try:
            resp = await self._fast_llm.ainvoke([HumanMessage(content=prompt)])
            raw = resp.content.strip().lower()
            valid = {"market", "data", "engineering", "sales"}
            divisions = [d.strip() for d in raw.split(",") if d.strip() in valid]
            return divisions or ["data"]
        except Exception:
            return ["data"]
