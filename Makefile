# BrowserPilot developer commands (plan section 1). Host ports are Docker-assigned in the
# test stack; every stack target is scoped to $(COMPOSE_PROJECT_NAME).
SHELL := /bin/bash
.DEFAULT_GOAL := lint

COMPOSE_TEST = docker compose -p $(COMPOSE_PROJECT_NAME) --env-file tests/fixtures/compose-test.env \
	-f docker-compose.yml -f docker-compose.test.yml
export BP_EDGE_SERVICE ?= frontend:3000
INT_DIRS ?=

.PHONY: require-project up-test down tracer lint test-fast release-run

require-project:
	@if [ -z "$(COMPOSE_PROJECT_NAME)" ]; then \
		echo "COMPOSE_PROJECT_NAME is not set; refusing to touch any compose project" >&2; exit 1; fi

# Linux CI runners auto-create a missing bind-mount's host parent as root (EACCES for later host-side report writers); pre-create it host-owned.
up-test: require-project
	@mkdir -p reports/barriers
	$(COMPOSE_TEST) up -d --build --wait

down: require-project
	$(COMPOSE_TEST) down -v --remove-orphans

# The stack's edge is the operator console itself (S9): /api/* rides the frontend's same-origin rewrite.
tracer:
	uv run pytest -m e2e tests/e2e/test_tracer_customer_scope.py -x

lint:
	uv run ruff check .
	uv run mypy
	uv run lint-imports

# Regression selector only: junit-fast.xml is never a coverage input (plan D-10 item 8).
test-fast:
	@mkdir -p reports
	uv run pytest -m "unit or con or db" tests --junitxml=reports/junit-fast.xml
	@if [ -n "$(strip $(INT_DIRS))" ]; then \
		uv run pytest -m "int or e2e" $(INT_DIRS) -x; fi

# make test-unit, test-db, test-con, test-int, test-e2e, test-ui, test-sec, test-flt, ...
test-%:
	uv run pytest -m "$*"

# T3 release candidate run (plan S9): the release-tier suite plus the T1 gate inputs already on disk.
# The budget file is cleared first so breaches recorded in earlier runs cannot leak into this one.
# The gate report's default junit glob does NOT match junit-release-s9.xml, so both reports are
# passed explicitly; --write-json emits reports/release-run.json for check_tc_coverage.
# The plan's release-tier Verify invokes this target without a separate `make up-test` (plan §1
# line 58), so the target brings its own stack up; it runs in a fresh project after Phase A's
# trap tore its stack down.
release-run: require-project
	$(MAKE) up-test
	@mkdir -p reports
	rm -f reports/budget-warnings.json
	uv run pytest tests/nfr/release --junitxml=reports/junit-release-s9.xml
	uv run python scripts/release_gate_report.py --tier T3 \
		--junit reports/junit-s9.xml --junit reports/junit-release-s9.xml \
		--write-json reports/release-run.json
