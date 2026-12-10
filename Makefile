UV ?= uv
PY_SRC := packages/py-common/src $(wildcard services/*/src)
PY_ALL := $(PY_SRC) packages/py-common/tests $(wildcard services/*/tests) tests scripts

.PHONY: help setup env up down logs ps lint fmt typecheck test test-int contracts check clean

help:  ## list targets
	@grep -E '^[a-z-]+:.*##' $(MAKEFILE_LIST) | awk -F':.*## ' '{printf "  %-12s %s\n", $$1, $$2}'

setup:  ## install Python 3.12 workspace (all packages + dev tools)
	$(UV) sync --all-packages

env:  ## create .env with random local passwords (no-op if it exists)
	./scripts/gen-env.sh

up: env  ## start postgres, redis, localstack, jaeger, otel-collector, gateway
	docker compose up -d --build --wait

down:  ## stop the stack (keeps data); use `docker compose down -v` to wipe it
	docker compose down

logs:  ## follow service logs
	docker compose logs -f gateway

ps:
	docker compose ps

lint:  ## ruff + mypy
	$(UV) run ruff check .
	$(UV) run mypy $(PY_ALL)

fmt:
	$(UV) run ruff check --fix .

typecheck:
	$(UV) run mypy $(PY_ALL)

test:  ## unit + contract tests (no docker needed)
	$(UV) run pytest packages services

test-int:  ## integration tests against the running stack (make up first)
	$(UV) run pytest -m integration tests/integration

contracts:  ## regenerate contracts/ from code
	$(UV) run python scripts/export_contracts.py

check: lint test  ## what CI runs for Python

clean:
	rm -rf .pytest_cache .mypy_cache .ruff_cache
