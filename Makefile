.PHONY: help install api-dev worker-dev web-dev test lint web-build web-lint check db-migrate-local db-migrate-remote deploy

help:
	@echo "make install            install Python + frontend dependencies"
	@echo "make api-dev            run FastAPI locally on :8000 (SQLite: homebar.db)"
	@echo "make worker-dev         run the real Worker locally on :8787 (pywrangler, D1 + assets)"
	@echo "make web-dev            run the Vite dev server on :5173 (proxies /api to :8000)"
	@echo "make test               run backend tests"
	@echo "make lint               ruff check"
	@echo "make web-build          type-check + build the React SPA"
	@echo "make web-lint           oxlint the frontend"
	@echo "make check              lint + test + web-build + web-lint (what CI runs)"
	@echo "make db-migrate-local   apply migrations to the local D1 (pywrangler dev)"
	@echo "make db-migrate-remote  apply migrations to the remote D1 database"
	@echo "make deploy             build frontend and deploy the Worker (needs Cloudflare auth)"

install:
	uv sync
	cd frontend && npm install

api-dev:
	PYTHONPATH=src HOMEBAR_LOCAL_DB=homebar.db uv run uvicorn main:app --reload --port 8000

worker-dev:
	uv run pywrangler dev

web-dev:
	cd frontend && npm run dev

test:
	uv run pytest -q

lint:
	uv run ruff check .

web-build:
	cd frontend && npm run build

web-lint:
	cd frontend && npm run lint

check: lint test web-build web-lint

db-migrate-local:
	npx wrangler d1 migrations apply homebar-db --local

db-migrate-remote:
	npx wrangler d1 migrations apply homebar-db --remote

deploy: web-build
	uv sync
	uv run pywrangler deploy
