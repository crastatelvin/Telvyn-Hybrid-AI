SHELL := /usr/bin/env bash
.DEFAULT_GOAL := help

COMPOSE_FILE := infra/compose/docker-compose.yml
COMPOSE := docker compose --env-file .env -f $(COMPOSE_FILE)
API_DIR := apps/api
WEB_DIR := apps/web
VENV ?= .venv
PYTHON ?= python3
PIP := $(VENV)/bin/pip
PYTEST := $(VENV)/bin/pytest
RUFF := $(VENV)/bin/ruff
NPM ?= npm

.PHONY: help .env secrets up up-local up-graph down restart ps logs migrate \
	api-install test-api lint-api fmt-api typecheck-api \
	web-install web-dev web-build web-lint web-typecheck \
	check backup restore health clean

help:
	@echo "Telvyn platform targets"
	@echo "  make secrets       create .env if needed and generate missing secrets"
	@echo "  make up            build and start the core stack"
	@echo "  make up-local      core stack plus local Ollama"
	@echo "  make up-graph      core stack plus Neo4j Community"
	@echo "  make down          stop the stack"
	@echo "  make logs          follow api, worker, and web logs"
	@echo "  make migrate       apply Alembic migrations to the running database"
	@echo "  make api-install   create .venv and install API dev dependencies"
	@echo "  make test-api      run the API test suite"
	@echo "  make lint-api      run Ruff"
	@echo "  make web-install   npm ci for the web app"
	@echo "  make web-build     production build of the web app"
	@echo "  make check         lint and test API, then lint, typecheck, build web"
	@echo "  make backup        back up Postgres and SeaweedFS"
	@echo "  make restore FILE=...  restore a backup"
	@echo "  make health        check the stack through Caddy"

.env:
	cp .env.example .env
	@echo "created .env; run 'make secrets' if you have not generated values"

secrets: .env
	$(PYTHON) infra/scripts/generate_secrets.py

up: secrets
	$(COMPOSE) up -d --build

up-local: secrets
	$(COMPOSE) --profile local-llm up -d --build
	@echo "pull a model with: $(COMPOSE) exec ollama ollama pull $${TELVYN_DEFAULT_MODEL:-llama3.2:3b}"

up-graph: secrets
	$(COMPOSE) --profile graph up -d --build

down:
	$(COMPOSE) down

restart:
	$(COMPOSE) restart api worker web

ps:
	$(COMPOSE) ps

logs:
	$(COMPOSE) logs -f --tail=200 api worker web

migrate:
	$(COMPOSE) exec api alembic upgrade head

api-install:
	$(PYTHON) -m venv $(VENV)
	$(PIP) install --upgrade pip
	$(PIP) install -e "$(API_DIR)[dev]"

test-api:
	cd $(API_DIR) && ../../$(PYTEST) -q

lint-api:
	cd $(API_DIR) && ../../$(RUFF) check app tests migrations

fmt-api:
	cd $(API_DIR) && ../../$(RUFF) check --fix app tests migrations && ../../$(RUFF) format app tests migrations

typecheck-api:
	cd $(API_DIR) && ../../$(VENV)/bin/mypy app

web-install:
	cd $(WEB_DIR) && $(NPM) ci

web-dev:
	cd $(WEB_DIR) && $(NPM) run dev

web-build:
	cd $(WEB_DIR) && $(NPM) run build

web-lint:
	cd $(WEB_DIR) && $(NPM) run lint

web-typecheck:
	cd $(WEB_DIR) && $(NPM) run typecheck

check: lint-api test-api web-lint web-typecheck web-build

backup:
	bash infra/scripts/backup.sh

restore:
	@test -n "$(FILE)" || (echo "usage: make restore FILE=path/to/backup.tar.gz" >&2; exit 1)
	bash infra/scripts/restore.sh "$(FILE)"

health:
	bash infra/scripts/health.sh

clean:
	rm -rf $(VENV) $(WEB_DIR)/.next $(WEB_DIR)/node_modules
	find $(API_DIR) -type d -name __pycache__ -prune -exec rm -rf {} +
