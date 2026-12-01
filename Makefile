COMPOSE ?= docker compose
# One-off commands that need table ownership (migrate, tests, seed) use the OWNER role.
MANAGE  = $(COMPOSE) run --rm manage
# Runtime-role shell (RLS enforced), e.g. for checking what the app can see.
APP     = $(COMPOSE) run --rm web

.PHONY: help bootstrap build up down logs migrate makemigrations seed test test-isolation test-concurrency \
        test-e2e lint format typecheck check-migrations audit-deps ci backup restore-test \
        shell lock

help:
	@grep -E '^[a-z-]+:.*?## ' $(MAKEFILE_LIST) | awk 'BEGIN {FS = ":.*?## "}; {printf "  %-18s %s\n", $$1, $$2}'

bootstrap: ## Create .env with generated secrets, build images, migrate, seed
	./scripts/bootstrap.sh
	$(COMPOSE) build
	$(COMPOSE) up -d postgres redis
	$(MAKE) migrate
	$(MAKE) seed

build: ## Build images
	$(COMPOSE) build

up: ## Start web, worker, scheduler, postgres, redis
	$(COMPOSE) up -d
	@echo "Open http://localhost:8000/  (tenants: http://localhost:8000/sample-bengaluru/ or http://sample-bengaluru.localhost:8000/)"

down: ## Stop all services
	$(COMPOSE) down

logs: ## Tail logs
	$(COMPOSE) logs -f --tail=100

migrate: ## Apply migrations (owner role), grant runtime privileges, sync CMS locales/site
	$(MANAGE) python manage.py migrate --noinput
	$(MANAGE) python manage.py cms_bootstrap

makemigrations: ## Create new migrations
	$(MANAGE) python manage.py makemigrations

seed: ## Load fictional development data
	$(MANAGE) python manage.py seed_dev

test: ## Run the full test suite
	$(MANAGE) pytest

test-isolation: ## Run tenant-isolation tests only
	$(MANAGE) pytest tests/isolation

test-concurrency: ## Run the concurrent-booking tests only (parallel DB connections)
	$(MANAGE) pytest tests/concurrency

test-e2e: ## Browser E2E + accessibility tests (Playwright/Chromium)
	$(COMPOSE) run --rm e2e pytest tests/e2e -m e2e -p no:cacheprovider

lint: ## Ruff lint + format check
	$(MANAGE) ruff check .
	$(MANAGE) ruff format --check .

format: ## Auto-format
	$(MANAGE) ruff format .
	$(MANAGE) ruff check --fix .

typecheck: ## mypy
	$(MANAGE) mypy apps config

check-migrations: ## Fail if models and migrations disagree
	$(MANAGE) python manage.py makemigrations --check --dry-run

audit-deps: ## Known-vulnerability scan of locked dependencies
	$(MANAGE) pip-audit -r requirements/base.txt -r requirements/dev.txt
	$(COMPOSE) run --rm e2e pip-audit -r requirements/e2e.txt

ci: lint typecheck check-migrations test test-e2e ## Everything CI runs locally (except image build/secret scan)

shell: ## Django shell as the runtime (RLS-restricted) role
	$(APP) python manage.py shell

backup: ## Dump the database to ./backups
	./scripts/backup.sh

restore-test: ## Restore latest backup into a scratch DB and compare row counts
	./scripts/restore-test.sh

lock: ## Re-pin dependencies from requirements/*.in
	$(MANAGE) sh -c "pip-compile -q --strip-extras --no-header -o requirements/base.txt requirements/base.in && pip-compile -q --strip-extras --no-header -o requirements/dev.txt requirements/dev.in && pip-compile -q --strip-extras --no-header -o requirements/e2e.txt requirements/e2e.in"
