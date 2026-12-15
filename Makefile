SHELL := /bin/bash
.PHONY: run setup

run:
	@test -f .env || { printf '%s\n' 'Create .env from .env.example and set USERNAME and PASSWORD.'; exit 1; }
	@set -eu; \
	(cd backend && exec .venv/bin/python -m uvicorn h4wk.api.app:app) & api=$$!; \
	(cd web && exec node_modules/.bin/vite) & web=$$!; \
	trap 'kill "$$api" "$$web" 2>/dev/null || :; wait' EXIT; \
	trap 'exit 130' INT TERM HUP; \
	wait -n

setup:
	cd backend && uv sync --locked
	cd web && npm ci
	cp -n .env.example .env

.PHONY: team check check-backend check-web
team:
	@set -eu; root=$$(git rev-parse --path-format=absolute --git-common-dir); \
	export H4WK_TEAM_ROOT="$${root%/.git}" CLAUDE_CODE_EXPERIMENTAL_AGENT_TEAMS=1; \
	exec claude --agent dev-lead --model cx/gpt-6.3-astra --effort medium --permission-mode auto \
	'Triển khai hoặc tiếp tục h4wk v2 theo docs/product.md và docs/architecture.md tại thư mục khởi chạy. Dùng Claude Code Agent Teams, lập task có phụ thuộc, làm song song các phần độc lập, kiểm thử và review. Cho phép commit cục bộ các task được giao, tích hợp theo CLAUDE.md. Không push, không xóa dữ liệu thật, không gọi dịch vụ trả phí để thử.'

check: check-backend check-web

check-backend:
	cd backend && uv run --locked pytest && uv run --locked ruff check . && uv run --locked ruff format --check .

check-web:
	cd web && npm run build && npm run lint
