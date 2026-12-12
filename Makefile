# Docker-based commands. On Windows without Docker use `.\make.ps1 <target>` instead.
COMPOSE ?= docker compose
RUN_WEB = $(COMPOSE) run --rm web

.PHONY: up down migrate test lint shell logs build

up:            ## Build and start every service in the background
	$(COMPOSE) up --build -d

down:          ## Stop every service (data volumes are kept)
	$(COMPOSE) down

migrate:       ## Apply database migrations
	$(RUN_WEB) python manage.py migrate

test:          ## Run the test suite against the real PostgreSQL service
	$(RUN_WEB) pytest

lint:          ## ruff (lint + format check) and mypy
	$(RUN_WEB) sh -c "ruff check . && ruff format --check . && mypy ."

shell:         ## Django shell
	$(RUN_WEB) python manage.py shell

logs:          ## Follow logs of every service
	$(COMPOSE) logs -f

build:         ## Rebuild images
	$(COMPOSE) build
