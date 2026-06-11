"""Contract validator — loads contract schemas from the contracts/ library and validates
TaskContracts against them.

Usage:
    from orchestrator.app.validator import ContractValidator

    validator = ContractValidator()
    errors = validator.validate_input("engineering.feature_task", {"task_description": "...", ...})
    errors = validator.validate_output("engineering.feature_task", result_dict)
"""

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

# Path to the contracts/ directory (two levels up from this file)
_CONTRACTS_DIR = Path(__file__).parent.parent.parent / "contracts"


class ValidationError(Exception):
    """Raised when a contract fails validation."""
    def __init__(self, errors: list[str]) -> None:
        self.errors = errors
        super().__init__("; ".join(errors))


class ContractValidator:
    """Loads and validates task payloads against contract JSON schemas.

    The validator does lightweight structural validation:
    - required fields present
    - required_capabilities declared in the contract schema are present
    - contract_type matches the loaded schema

    Full JSON Schema validation (jsonschema library) is optionally used if
    jsonschema is installed; otherwise falls back to manual required-field checks.
    """

    def __init__(self, contracts_dir: Path | None = None) -> None:
        self._dir = contracts_dir or _CONTRACTS_DIR
        self._cache: dict[str, dict] = {}

    def load_schema(self, contract_type: str) -> dict | None:
        """Load and cache a contract schema by dotted type string.

        contract_type "engineering.feature_task" → contracts/engineering/feature_task.json
        """
        if contract_type in self._cache:
            return self._cache[contract_type]

        parts = contract_type.split(".")
        path = self._dir.joinpath(*parts[:-1]) / f"{parts[-1]}.json"

        if not path.exists():
            logger.warning("Contract schema not found: %s", path)
            return None

        try:
            schema = json.loads(path.read_text())
            self._cache[contract_type] = schema
            return schema
        except Exception as exc:
            logger.error("Failed to load contract schema %s: %s", path, exc)
            return None

    def list_contracts(self) -> list[str]:
        """Return all available contract type strings."""
        contracts: list[str] = []
        for path in sorted(self._dir.rglob("*.json")):
            if path.name == "base_contract.json":
                continue
            rel = path.relative_to(self._dir)
            parts = list(rel.parts)
            parts[-1] = parts[-1].removesuffix(".json")
            contracts.append(".".join(parts))
        return contracts

    def validate_input(
        self, contract_type: str, data: dict[str, Any]
    ) -> list[str]:
        """Validate a task input payload against its contract schema.

        Returns a list of error strings (empty = valid).
        """
        errors: list[str] = []

        schema = self.load_schema(contract_type)
        if schema is None:
            errors.append(f"Unknown contract type: {contract_type!r}")
            return errors

        # Check required fields from schema
        required = schema.get("required", [])
        for field in required:
            if field not in data or data[field] is None or data[field] == "":
                errors.append(f"Missing required field: {field!r}")

        # contract_type must match
        if "contract_type" in data and data["contract_type"] != contract_type:
            errors.append(
                f"contract_type mismatch: expected {contract_type!r}, "
                f"got {data['contract_type']!r}"
            )

        # Try full jsonschema validation if available
        if not errors:
            errors.extend(self._jsonschema_validate(schema, data))

        return errors

    def validate_output(
        self, contract_type: str, result: dict[str, Any]
    ) -> list[str]:
        """Validate a TaskResult output.

        Currently checks:
        - output is present and non-empty
        - status is one of the valid terminal states
        """
        errors: list[str] = []

        output = result.get("output", "")
        if not output or not str(output).strip():
            errors.append("TaskResult.output must not be empty")

        status = result.get("status", "")
        valid_terminal = {"complete", "failed", "cancelled"}
        if status not in valid_terminal:
            errors.append(
                f"TaskResult.status must be one of {valid_terminal}, got {status!r}"
            )

        return errors

    def get_required_capabilities(self, contract_type: str) -> list[str]:
        """Return the default required_capabilities from a contract schema."""
        schema = self.load_schema(contract_type)
        if schema is None:
            return []
        props = schema.get("properties", {})
        caps_schema = props.get("required_capabilities", {})
        return caps_schema.get("default", [])

    @staticmethod
    def _jsonschema_validate(schema: dict, data: dict) -> list[str]:
        """Run jsonschema validation if the library is available."""
        try:
            import jsonschema
            errors = list(jsonschema.Draft7Validator(schema).iter_errors(data))
            return [e.message for e in errors]
        except ImportError:
            return []  # jsonschema not installed — skip
        except Exception as exc:
            logger.debug("jsonschema validation skipped: %s", exc)
            return []
