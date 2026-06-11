"""Data division orchestrator.

Handles decomposition and dispatch for all data agents:
financial data collector, corpus collector, report generator.
"""

from __future__ import annotations

import logging
import uuid

import httpx

from ..config import settings
from ..models import DivisionCapabilities, DivisionTaskDescription
from .base import DivisionOrchestrator

logger = logging.getLogger(__name__)


class DataOrchestrator(DivisionOrchestrator):
    division = "data"

    async def get_agent_capabilities(self) -> DivisionCapabilities:
        """Fetch live data agents from the workers service."""
        try:
            async with httpx.AsyncClient(timeout=10) as client:
                resp = await client.get(f"{settings.workers_url}/agents")
                resp.raise_for_status()
                data = resp.json()
        except Exception as exc:
            logger.warning("Could not fetch data agents: %s", exc)
            return DivisionCapabilities(
                division=self.division,
                agents=[],
                capabilities=[],
                supported_contracts=[],
            )

        agents = [
            a for a in data.get("agents", [])
            if a.get("division") == self.division
        ]
        all_caps: list[str] = []
        all_contracts: list[str] = []
        for a in agents:
            all_caps.extend(a.get("capabilities", []))
            all_contracts.extend(a.get("supported_contracts", []))

        return DivisionCapabilities(
            division=self.division,
            agents=[a["name"] for a in agents],
            capabilities=list(dict.fromkeys(all_caps)),
            supported_contracts=list(dict.fromkeys(all_contracts)),
        )

    async def decompose(
        self,
        task_desc: DivisionTaskDescription,
        plan_context: str,
    ) -> list[dict]:
        """Decompose a data task into per-agent contracts.

        Routing heuristics based on required_capabilities:
        - collect_financial_data / market_data / time_series → data/financial
        - collect_corpus / text_mining / dataset_build       → data/corpus
        - generate_report / data_analysis / visualization    → data/report_generator
        Defaults to data/report_generator if no match.
        """
        caps = set(task_desc.required_capabilities)

        if "collect_financial_data" in caps or "market_data" in caps or "time_series" in caps:
            agent_key = "data/financial"
            contract_type = "data.financial_collection"
        elif "collect_corpus" in caps or "text_mining" in caps or "dataset_build" in caps:
            agent_key = "data/corpus"
            contract_type = "data.corpus_collection"
        elif "generate_report" in caps or "data_analysis" in caps or "visualization" in caps:
            agent_key = "data/report_generator"
            contract_type = "data.report_generation"
        else:
            agent_key = "data/report_generator"
            contract_type = "data.report_generation"

        return [
            {
                "task_id": str(uuid.uuid4()),
                "agent_key": agent_key,
                "contract_type": contract_type,
                "task_description": task_desc.task_summary,
                "required_capabilities": task_desc.required_capabilities,
                "context": {"plan_context": plan_context},
            }
        ]

    async def dispatch(self, contracts: list[dict]) -> list[str]:
        """POST TaskContracts to the workers service."""
        task_ids: list[str] = []
        async with httpx.AsyncClient(timeout=30) as client:
            for contract in contracts:
                try:
                    agent_key = str(contract.get("agent_key", "")).strip()
                    discord_channel_id = ""
                    if agent_key:
                        try:
                            map_resp = await client.get(
                                f"{settings.workers_url}/internal/discord-channels",
                                params={"agent_key": agent_key},
                            )
                            if map_resp.status_code == 200:
                                map_data = map_resp.json()
                                if map_data.get("ok"):
                                    discord_channel_id = str(map_data.get("channel_id", ""))
                        except Exception as map_exc:
                            logger.warning(
                                "Could not resolve Discord channel for %s: %s",
                                agent_key,
                                map_exc,
                            )

                    payload = {
                        "task_id": contract.get("task_id"),
                        "agent_key": agent_key,
                        "message": contract.get("task_description") or contract.get("message") or "",
                        "metadata": {
                            "contract_type": contract.get("contract_type", "data.report_generation"),
                            "required_capabilities": contract.get("required_capabilities", []),
                            **(contract.get("context") or {}),
                        },
                        "reply_source": contract.get("reply_source", ""),
                        "reply_channel_id": contract.get("reply_channel_id", ""),
                        "reply_thread_id": contract.get("reply_thread_id", ""),
                        "progress_source": "discord" if discord_channel_id else contract.get("progress_source", ""),
                        "progress_channel_id": discord_channel_id or contract.get("progress_channel_id", ""),
                        "progress_thread_id": contract.get("progress_thread_id", ""),
                    }

                    resp = await client.post(f"{settings.workers_url}/task", json=payload)
                    resp.raise_for_status()
                    task_ids.append(contract["task_id"])
                    logger.info("Dispatched data task %s → workers", contract["task_id"])
                except Exception as exc:
                    logger.error("Failed to dispatch data task %s: %s", contract.get("task_id"), exc)
        return task_ids
