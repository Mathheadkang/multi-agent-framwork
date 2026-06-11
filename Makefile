.PHONY: test test-gateway test-workers test-contracts test-planner test-orchestrator test-memory

test: test-gateway test-workers test-contracts test-planner test-orchestrator test-memory

test-gateway:
	@echo "=== Gateway tests ==="
	PYTHONPATH=gateway pytest tests/gateway/ -v

test-workers:
	@echo "=== Worker service tests ==="
	PYTHONPATH=workers pytest tests/workers/ -v

test-contracts:
	@echo "=== Contract tests ==="
	pytest tests/contracts/ -v

test-planner:
	@echo "=== Planner service tests ==="
	PYTHONPATH=planner pytest tests/planner/ -v

test-orchestrator:
	@echo "=== Orchestrator service tests ==="
	PYTHONPATH=orchestrator pytest tests/orchestrator/ -v

test-memory:
	@echo "=== Memory service tests ==="
	PYTHONPATH=memory pytest tests/memory/ -v
