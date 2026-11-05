# BrowserPilot developer commands (plan section 1). Host ports are Docker-assigned in the
# test stack; every stack target is scoped to $(COMPOSE_PROJECT_NAME).
SHELL := /bin/bash
.DEFAULT_GOAL := lint

COMPOSE_TEST = docker compose -p $(COMPOSE_PROJECT_NAME) --env-file tests/fixtures/compose-test.env \
	-f docker-compose.yml -f docker-compose.test.yml
export BP_EDGE_SERVICE ?= tracer-edge:8080
INT_DIRS ?=

.PHONY: require-project up-test up-ui down tracer tracer-ui lint test-fast

require-project:
	@if [ -z "$(COMPOSE_PROJECT_NAME)" ]; then \
		echo "COMPOSE_PROJECT_NAME is not set; refusing to touch any compose project" >&2; exit 1; fi

up-test: require-project
	$(COMPOSE_TEST) up -d --build --wait

# Slice 8: the test stack plus the operator console (S9 folds frontend into the base file).
up-ui: require-project
	$(COMPOSE_TEST) -f docker-compose.ui.yml up -d --build --wait

down: require-project
	$(COMPOSE_TEST) down -v --remove-orphans

tracer:
	uv run pytest -m e2e tests/e2e/test_tracer_customer_scope.py -x

# Same tracer through the frontend same-origin proxy instead of the nginx sidecar.
tracer-ui:
	BP_EDGE_SERVICE=frontend:3000 uv run pytest -m e2e tests/e2e/test_tracer_customer_scope.py -x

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
