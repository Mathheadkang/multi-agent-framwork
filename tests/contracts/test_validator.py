"""Tests for the contract validator and shared contract models."""
import sys
import os
from pathlib import Path

# Add root to path so 'orchestrator' and 'shared' packages are importable
sys.path.insert(0, str(Path(__file__).parent.parent.parent))

import pytest
from orchestrator.app.validator import ContractValidator, ValidationError
from shared.contracts import (
    PlanContract,
    GlobalContract,
    DivisionTask,
    TaskContract,
    TaskResult,
    TaskStatus,
    PlanStatus,
)


CONTRACTS_DIR = Path(__file__).parent.parent.parent / "contracts"


@pytest.fixture
def validator():
    return ContractValidator(contracts_dir=CONTRACTS_DIR)


# ── ContractValidator.list_contracts ─────────────────────────────────────────

def test_list_contracts_includes_expected(validator):
    contracts = validator.list_contracts()
    assert "engineering.feature_task" in contracts
    assert "engineering.bug_fix" in contracts
    assert "engineering.code_review" in contracts
    assert "sales.outreach" in contracts
    assert "sales.proposal" in contracts


def test_list_contracts_excludes_base(validator):
    contracts = validator.list_contracts()
    assert "base_contract" not in contracts
    assert not any("base_contract" in c for c in contracts)


# ── ContractValidator.load_schema ────────────────────────────────────────────

def test_load_schema_returns_dict(validator):
    schema = validator.load_schema("engineering.feature_task")
    assert isinstance(schema, dict)
    assert "required" in schema


def test_load_schema_unknown_returns_none(validator):
    schema = validator.load_schema("nonexistent.contract")
    assert schema is None


def test_load_schema_is_cached(validator):
    schema1 = validator.load_schema("engineering.feature_task")
    schema2 = validator.load_schema("engineering.feature_task")
    assert schema1 is schema2


# ── ContractValidator.validate_input ─────────────────────────────────────────

def test_validate_input_valid_feature_task(validator):
    errors = validator.validate_input("engineering.feature_task", {
        "contract_type": "engineering.feature_task",
        "task_description": "Add OAuth2 login",
        "repository": "my-org/backend",
    })
    assert errors == []


def test_validate_input_missing_required_field(validator):
    errors = validator.validate_input("engineering.feature_task", {
        "contract_type": "engineering.feature_task",
        "task_description": "Add OAuth2 login",
        # missing 'repository'
    })
    assert any("repository" in e for e in errors)


def test_validate_input_missing_task_description(validator):
    errors = validator.validate_input("engineering.feature_task", {
        "contract_type": "engineering.feature_task",
        "repository": "my-org/backend",
    })
    assert any("task_description" in e for e in errors)


def test_validate_input_contract_type_mismatch(validator):
    errors = validator.validate_input("engineering.feature_task", {
        "contract_type": "engineering.bug_fix",
        "task_description": "fix bug",
        "repository": "my-org/backend",
    })
    assert any("mismatch" in e.lower() for e in errors)


def test_validate_input_unknown_contract_type(validator):
    errors = validator.validate_input("unknown.type", {
        "contract_type": "unknown.type",
        "task_description": "do something",
    })
    assert any("Unknown contract type" in e for e in errors)


def test_validate_input_bug_fix_valid(validator):
    errors = validator.validate_input("engineering.bug_fix", {
        "contract_type": "engineering.bug_fix",
        "task_description": "Fix null pointer in auth",
        "repository": "my-org/backend",
        "bug_report": "NPE thrown when user has no email",
    })
    assert errors == []


def test_validate_input_sales_outreach_valid(validator):
    errors = validator.validate_input("sales.outreach", {
        "contract_type": "sales.outreach",
        "task_description": "Draft cold email",
        "target_audience": "SaaS CTOs",
    })
    assert errors == []


# ── ContractValidator.validate_output ────────────────────────────────────────

def test_validate_output_complete(validator):
    errors = validator.validate_output("engineering.feature_task", {
        "status": "complete",
        "output": "Here is the implementation...",
    })
    assert errors == []


def test_validate_output_failed_is_valid(validator):
    errors = validator.validate_output("engineering.feature_task", {
        "status": "failed",
        "output": "LLM timed out",
    })
    assert errors == []


def test_validate_output_empty_output_invalid(validator):
    errors = validator.validate_output("engineering.feature_task", {
        "status": "complete",
        "output": "",
    })
    assert any("empty" in e.lower() for e in errors)


def test_validate_output_invalid_status(validator):
    errors = validator.validate_output("engineering.feature_task", {
        "status": "running",  # not a terminal state
        "output": "In progress",
    })
    assert any("status" in e.lower() for e in errors)


# ── ContractValidator.get_required_capabilities ──────────────────────────────

def test_get_required_capabilities_feature_task(validator):
    caps = validator.get_required_capabilities("engineering.feature_task")
    assert "write_code" in caps


def test_get_required_capabilities_bug_fix(validator):
    caps = validator.get_required_capabilities("engineering.bug_fix")
    assert "write_code" in caps
    assert "run_tests" in caps


def test_get_required_capabilities_unknown(validator):
    caps = validator.get_required_capabilities("nonexistent.contract")
    assert caps == []


# ── Shared contract Pydantic models ──────────────────────────────────────────

def test_plan_contract_defaults():
    plan = PlanContract(
        title="Build MVP",
        goal="Launch an MVP in 2 weeks",
        divisions=["engineering", "sales"],
        steps=["Set up repo", "Build core feature"],
    )
    assert plan.status == PlanStatus.approved
    assert plan.plan_id != ""
    assert plan.acceptance_criteria == []


def test_task_contract_defaults():
    task = TaskContract(
        contract_type="engineering.feature_task",
        agent_key="engineering/coder",
        task_description="Implement login page",
    )
    assert task.status == TaskStatus.pending
    assert task.task_id != ""


def test_task_result_model():
    result = TaskResult(
        task_id="abc",
        agent_key="engineering/coder",
        status=TaskStatus.complete,
        output="Login page implemented",
    )
    assert result.error is None
    assert result.artifacts == []


def test_global_contract_with_division_tasks():
    gc = GlobalContract(
        plan_id="plan-1",
        title="MVP build",
        division_tasks=[
            DivisionTask(
                division="engineering",
                description="Build the backend",
                depends_on=[],
            )
        ],
    )
    assert len(gc.division_tasks) == 1
    assert gc.division_tasks[0].status == TaskStatus.pending
