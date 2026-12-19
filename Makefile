SHELL := /bin/bash
.PHONY: run setup

run:
	@test -f .env || { printf '%s\n' 'Create .env from .env.example and set USERNAME and PASSWORD.'; exit 1; }
	@set -eu; \
	(cd backend && exec .venv/bin/python -m uvicorn h4wk.api.app:app --port 8001) & api=$$!; \
	(cd web && exec node_modules/.bin/vite) & web=$$!; \
	trap 'kill "$$api" "$$web" 2>/dev/null || :; wait' EXIT; \
	trap 'exit 130' INT TERM HUP; \
	wait -n

setup:
	cd backend && uv sync --locked
	cd web && npm ci
	cp -n .env.example .env

.PHONY: check check-backend check-web

check: check-backend check-web

check-backend:
	cd backend && uv run --locked pytest && uv run --locked ruff check . && uv run --locked ruff format --check .

check-web:
	cd web && npm run build && npm run lint
