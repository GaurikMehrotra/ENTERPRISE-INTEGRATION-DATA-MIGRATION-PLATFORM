# Local development helpers. Run `make help`.
PY      ?= .venv/bin/python
RUNENV  := EIP_STORAGE_ROOT=../var/storage EIP_SQLITE_SOURCE_ROOT=../sample_data

.PHONY: help setup infra migrate sample-data demo-systems api worker web build-web core-wheel test-core test-api test-ui-deps test-ui test-load lint audit test
help:
	@grep -E '^[a-z-]+:.*##' $(MAKEFILE_LIST) | awk -F':.*## ' '{printf "  %-14s %s\n", $$1, $$2}'

setup: ## Create venv, install integration-core (editable) + backend, install frontend deps
	python3.12 -m venv .venv
	$(PY) -m pip install -U pip
	$(PY) -m pip install -e "packages/integration_core[jsonschema,test]" -e "backend[test]"
	cd frontend && npm install

infra: ## Start PostgreSQL 16 and Redis (docker compose)
	docker compose up -d

migrate: ## Apply database migrations (owner role)
	cd backend && ../$(PY) -m alembic upgrade head

sample-data: ## Rebuild the legacy SQLite sample database
	$(PY) sample_data/build_legacy_db.py

demo-systems: ## Simulated CRM + legacy OAuth2 API on :8100 (demo only)
	cd backend && $(RUNENV) ../$(PY) -m uvicorn demo_systems.app:app --host 127.0.0.1 --port 8100 --no-server-header

api: ## FastAPI control plane on :8000
	cd backend && $(RUNENV) ../$(PY) -m uvicorn eip.main:app --host 127.0.0.1 --port 8000 --no-server-header

worker: ## Background worker (PostgreSQL task queue)
	cd backend && $(RUNENV) ../$(PY) -m eip.worker

web: ## Next.js dev server on :3000 (proxies /api to :8000)
	cd frontend && npm run dev

build-web: ## Production build of the web app
	cd frontend && npm run build

core-wheel: ## Build the integration-core wheel into dist/
	$(PY) -m pip wheel --no-deps -w dist packages/integration_core

test-core: ## Unit tests for integration-core (no services needed)
	$(PY) -m pytest packages/integration_core/tests -q --cov=integration_core --cov-fail-under=85

test-api: ## API integration tests (needs infra + demo-systems + api + worker running)
	$(PY) -m pytest backend/tests -q

test-ui-deps: ## One-time: install Playwright + Chromium for the UI test (not saved to package.json)
	cd frontend && npm install --no-save playwright && npx playwright install chromium

test-ui: ## Browser smoke test with Playwright (needs the full stack + built web app on :3000)
	node frontend/tests/ui-smoke.cjs

test-load: ## Load/performance test (needs the running stack; about 4 minutes)
	$(PY) backend/tests/load/run_load_test.py

lint: ## Lint + code security scan (ruff with bandit rules)
	$(PY) -m ruff check .

audit: ## Known-vulnerability scan of Python and frontend dependencies
	$(PY) -m pip_audit --skip-editable
	cd frontend && npm audit --omit=dev

test: lint audit test-core test-api test-ui test-load ## Run every check
	$(PY) scripts/check_reuse_guide.py
