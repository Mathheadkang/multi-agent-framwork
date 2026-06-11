# Plan: `/collect` — Data Collection Mode

**Status:** Design
**Divisions:** market, data
**Services affected:** planner, workers, orchestrator, contracts

---

## Overview

Add a `/collect` slash command to the planner service that guides users through specifying a data collection task via a multi-round conversation. The resulting collection spec is submitted to the existing orchestrator, which decomposes it into tasks dispatched to two new agent divisions: **market** (social/competitive intelligence) and **data** (raw collection, corpus, financial, reports).

### Common collection scenarios

| Scenario | Description | Division |
|----------|-------------|----------|
| Social demand | Track user needs/pain points on Reddit, Twitter/X | market + data |
| Competitive intelligence | Scrape competitor products, reviews, pricing | market + data |
| Financial data | Price history, fundamentals, SEC filings | data |
| Text corpus | Poetry, literature, research papers from open sources | data |
| Analysis report | Generate structured report from collected data | market |

---

## User Flow

```
User: /collect
Bot:  Tell me what kind of information you want to collect?
      (Common scenarios: social demand, financial data, competitive
       intelligence, corpus collection, analysis report)

User: Track what users complain about our competitors on Reddit and Twitter
     ↓
     CollectRouter (fast LLM) picks: collect_competitive shortcut

Bot:  [CollectAgent, pre-filled with competitive context]
      Got it — competitive intelligence from social media.
      1. Which competitors should we track?
      2. Specific subreddits or Twitter accounts/hashtags?
      3. Time range and how often should it run?
      4. Output: raw posts, categorized themes, or sentiment summary?

... multi-round conversation ...

User: /finalize
Bot:  Collection Spec:
      Goal: Track competitor complaints on Reddit + Twitter
      Sources: r/SaaS, r/startups, @CompetitorHandle
      Schedule: Weekly, past 3 months historical + ongoing
      Output: JSONL — text, sentiment score, category tags
      Divisions: market, data
      [Approve] [Revise]

User: Approve
     ↓
     POST /plan/execute → orchestrator
     { divisions: ["market", "data"], steps: [...] }
     ↓
     MarketOrchestrator → market/twitter, market/reddit, market/competitive_intel
     DataOrchestrator   → data/report_generator
```

---

## Architecture

### Planner Changes

#### New mode: `collect`

Extends the session state machine alongside `teacher`, `review_technical`, `review_business`.

**`/collect [optional description]`** entry:
1. Save `__mode__:collect` marker turn
2. If description provided → run `CollectRouter` → pick best shortcut or `None`
3. Load shortcut template as system context if matched
4. Reply with initial prompt
5. Route all subsequent messages to `CollectAgent`
6. `/finalize` → `CollectAgent` generates spec → division inference → approval → orchestrator

**Key files:**

| File | Change |
|------|--------|
| `planner/app/session.py` | Handle `/collect` command; route collect-mode messages to `CollectAgent`; mirror channel `collect` |
| `planner/app/main.py` | Add `/collect` to GET `/commands` manifest; add `market`/`data` to division normalization |
| `planner/app/agents/collect_agent.py` | New: conversational collection spec agent |
| `planner/app/shortcuts/collect_router.py` | New: fast LLM router → best matching collection shortcut |

#### CollectAgent (`planner/app/agents/collect_agent.py`)

Conversational agent that:
- Knows common data sources (Twitter/X API, Reddit API, Yahoo Finance, Alpha Vantage, SEC EDGAR, Project Gutenberg, arXiv, Common Crawl, web scraping)
- Knows collection parameters: keywords, hashtags, subreddits, time ranges, engagement filters, dedup
- Knows output formats: JSONL, CSV, Parquet, streaming, database
- Knows schedules: one-time snapshot vs recurring (daily/weekly)
- On `/finalize`: generates structured Markdown spec, then runs a second fast LLM call to infer divisions

**Division inference heuristics** (LLM prompt, not hardcoded):
- Social demand/needs → `["market", "data"]`
- Competitive intelligence → `["market", "data"]`
- Financial / raw data → `["data"]`
- Corpus (text, poetry) → `["data"]`
- Analysis report from existing data → `["market"]`

#### CollectRouter (`planner/app/shortcuts/collect_router.py`)

```python
async def route_collect(description: str, llm) -> tuple[str | None, str]:
    # Loads all collect_*.json shortcuts
    # Fast LLM: pick best match or return null
    # ("collect_competitive", "matches competitive intel") | (None, "no close match")
```

#### Collection Shortcut JSONs (`planner/app/shortcuts/shortcuts_json/`)

Five new files, each with an optional `hints` field for suggested sources:

| File | Divisions | Sources hint |
|------|-----------|--------------|
| `collect_social_demand.json` | market, data | Twitter/X, Reddit, HN, Product Hunt |
| `collect_competitive.json` | market, data | Competitor sites, G2, Trustpilot, news |
| `collect_financial.json` | data | Yahoo Finance, Alpha Vantage, SEC EDGAR |
| `collect_corpus.json` | data | Project Gutenberg, arXiv, Common Crawl |
| `collect_report.json` | market | Existing data sources |

---

### New Worker Agents

Both divisions follow the existing `BaseAgent` ABC: `name`, `division`, `display_name`, `description`, `capabilities`, `supported_contracts`, `run()`.

#### Market Division (`workers/app/agents/market/`)

| Agent key | Display name | Capabilities | Contract |
|-----------|-------------|--------------|----------|
| `market/twitter` | Twitter/X Listener | `collect_twitter`, `social_listening`, `sentiment_tagging` | `market.social_collection` |
| `market/reddit` | Reddit Scraper | `collect_reddit`, `social_listening`, `forum_scraping` | `market.social_collection` |
| `market/web_scraper` | Web Scraper | `web_scrape`, `competitive_intel`, `content_extraction` | `market.competitive_intel`, `market.social_collection` |
| `market/competitive_intel` | Competitive Intel | `competitive_analysis`, `market_research`, `synthesis` | `market.competitive_intel` |

**Execution notes:**
- `market/twitter`: Twitter/X API v2 (or Apify actor as API-key-free fallback). Filters by keyword/hashtag/account, outputs JSONL.
- `market/reddit`: Reddit PRAW or Pushshift. Filters by subreddit + keyword + upvote threshold.
- `market/web_scraper`: httpx + BeautifulSoup for static; Playwright for JS-rendered. Respects robots.txt.
- `market/competitive_intel`: Synthesizer — aggregates scraped records into structured competitive summary using LLM.

#### Data Division (`workers/app/agents/data/`)

| Agent key | Display name | Capabilities | Contract |
|-----------|-------------|--------------|----------|
| `data/financial` | Financial Data Collector | `collect_financial_data`, `market_data`, `time_series` | `data.financial_collection` |
| `data/corpus` | Corpus Collector | `collect_corpus`, `text_mining`, `dataset_build` | `data.corpus_collection` |
| `data/report_generator` | Report Generator | `generate_report`, `data_analysis`, `visualization` | `data.report_generation` |

**Execution notes:**
- `data/financial`: yfinance, alpha_vantage, or SEC EDGAR depending on `source` field. Outputs CSV/Parquet.
- `data/corpus`: Gutendex API (Gutenberg), arXiv API, or Common Crawl WARC. Dedup by URL/title.
- `data/report_generator`: Takes collected dataset path → LLM-generated Markdown report with summary, trends, insights.

---

### New Orchestrator Division Handlers

#### `orchestrator/app/divisions/market.py` — MarketOrchestrator

Extends `DivisionOrchestrator` ABC (same pattern as `engineering.py`, `sales.py`):
- `get_agent_capabilities()`: GET `workers:8001/agents`, filter `division == "market"`
- `decompose(task_desc, plan_context)`: LLM decomposes into TaskContract dicts
  - `collect_twitter`/`collect_reddit` → `market/twitter` or `market/reddit`
  - `competitive_analysis` → `market/competitive_intel`
  - `web_scrape` → `market/web_scraper`
- `dispatch(contracts)`: POST to `workers:8001/task`

#### `orchestrator/app/divisions/data.py` — DataOrchestrator

Same pattern:
- `collect_financial_data` → `data/financial`
- `collect_corpus` → `data/corpus`
- `generate_report` → `data/report_generator`

#### `orchestrator/app/registry.py` (modify)

Add to `build_default_registry()`:
```python
from .divisions.market import MarketOrchestrator
from .divisions.data import DataOrchestrator

_registry = {
    "engineering": EngineeringOrchestrator(),
    "sales": SalesOrchestrator(),
    "market": MarketOrchestrator(),   # NEW
    "data": DataOrchestrator(),       # NEW
}
```

---

### New Contracts

#### `contracts/market/social_collection.json`

```json
{
  "contract_type": "market.social_collection",
  "required": ["sources", "keywords", "time_range"],
  "properties": {
    "sources": "Platforms: twitter, reddit, hackernews, product_hunt",
    "keywords": "Search terms, hashtags, or subreddit names",
    "time_range": "ISO date range or relative string (e.g. '30d')",
    "min_engagement": "Minimum likes/upvotes threshold (default: 0)",
    "output_format": "jsonl | csv (default: jsonl)",
    "schedule": "one-time | daily | weekly (default: one-time)",
    "required_capabilities": ["social_listening"]
  }
}
```

#### `contracts/market/competitive_intel.json`

```json
{
  "contract_type": "market.competitive_intel",
  "required": ["competitors", "aspects"],
  "properties": {
    "competitors": "List of competitor names or homepage URLs",
    "aspects": "What to analyze: features | pricing | reviews | news",
    "output_format": "markdown_report | json (default: markdown_report)",
    "required_capabilities": ["competitive_analysis"]
  }
}
```

#### `contracts/data/financial_collection.json`

```json
{
  "contract_type": "data.financial_collection",
  "required": ["tickers", "data_type"],
  "properties": {
    "tickers": "Stock/crypto/ETF symbols",
    "data_type": "price_history | fundamentals | filings | indices",
    "time_range": "ISO date range (default: 1y)",
    "source": "yahoo_finance | alpha_vantage | sec_edgar (default: yahoo_finance)",
    "output_format": "csv | json | parquet (default: csv)",
    "required_capabilities": ["collect_financial_data"]
  }
}
```

#### `contracts/data/corpus_collection.json`

```json
{
  "contract_type": "data.corpus_collection",
  "required": ["source_type", "query"],
  "properties": {
    "source_type": "gutenberg | arxiv | common_crawl | reddit_archive",
    "query": "Topic, author name, category, or keyword filter",
    "max_items": "Maximum number of documents to collect (default: 1000)",
    "output_format": "jsonl | txt | parquet (default: jsonl)",
    "required_capabilities": ["collect_corpus"]
  }
}
```

#### `contracts/data/report_generation.json`

```json
{
  "contract_type": "data.report_generation",
  "required": ["data_source", "report_type"],
  "properties": {
    "data_source": "Path or reference to the collected dataset",
    "report_type": "summary | trend_analysis | competitive | sentiment",
    "output_format": "markdown | pdf | html (default: markdown)",
    "required_capabilities": ["generate_report"]
  }
}
```

---

## Verification Checklist

- [ ] `GET workers:8001/agents` returns all 7 new agents with correct `division`/`capabilities`
- [ ] `GET orchestrator:8003/divisions` lists `market` and `data`
- [ ] `MarketOrchestrator.get_agent_capabilities()` filters correctly
- [ ] `DataOrchestrator.get_agent_capabilities()` filters correctly
- [ ] `collect_router.route_collect("track competitor reviews")` → `"collect_competitive"`
- [ ] `collect_router.route_collect("download poetry corpus")` → `"collect_corpus"`
- [ ] `/collect` enters collect mode; messages route to `CollectAgent`
- [ ] `/finalize` in collect mode generates valid spec with division assignment
- [ ] Approved spec POSTs to orchestrator with correct `divisions`
- [ ] Division normalization in planner accepts `market` and `data`
- [ ] Orchestrator dispatches market contracts to `market/*` agents, data contracts to `data/*` agents
