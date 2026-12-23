.PHONY: help install api-dev worker-dev web-dev test lint graph-check web-build web-test web-lint e2e perf-budget dashboard dashboard-test check db-migrate-local db-migrate-remote deploy deploy-worker deploy-pages

help:
	@echo "make install            install Python + frontend dependencies"
	@echo "make api-dev            run FastAPI locally on :8100 (SQLite: homebar.db)"
	@echo "make worker-dev         run the real Worker locally on :8787 (pywrangler, D1 + assets)"
	@echo "make web-dev            run the Vite dev server on :5173 (proxies /api to :8000)"
	@echo "make test               run backend tests"
	@echo "make lint               ruff check"
	@echo "make web-build          type-check + build the React SPA"
	@echo "make web-test           run frontend unit tests (Vitest)"
	@echo "make web-lint           oxlint the frontend"
	@echo "make graph-check        validate docs/kb/graph.json against docs/GOALS.md"
	@echo "make check              lint + test + graph-check + web-build + web-test + web-lint (what CI runs)"
	@echo "make e2e                Playwright e2e against the seeded demo bar (starts servers)"
	@echo "make perf-budget        build + bundle-size budget + LCP perf budgets (starts servers)"
	@echo "make dashboard          local agent ops dashboard on http://127.0.0.1:4310 (reads gh)"
	@echo "make dashboard-test     run Agent Ops dashboard server tests (node --test)"
	@echo "make db-migrate-local   apply migrations to the local D1 (pywrangler dev)"
	@echo "make db-migrate-remote  apply migrations to the remote D1 database"
	@echo "make deploy             build frontend, deploy Worker + Pages (needs Cloudflare auth)"
	@echo "make deploy-worker      build frontend and deploy the FastAPI Worker only"
	@echo "make deploy-pages       build frontend and deploy the Pages project (homebar-8d5.pages.dev)"

install:
	uv sync
	cd frontend && npm install

api-dev:
	PYTHONPATH=src HOMEBAR_LOCAL_DB=homebar.db uv run uvicorn main:app --reload --port 8100

worker-dev:
	uv run pywrangler dev

web-dev:
	cd frontend && npm run dev

test:
	uv run pytest -q

lint:
	uv run ruff check .

web-build:
	cd frontend && VITE_RELEASE="$$(git rev-parse --short=7 HEAD)" npm run build

web-test:
	cd frontend && npm test

web-lint:
	cd frontend && npm run lint

graph-check:
	uv run python scripts/check_graph.py

e2e:
	cd frontend && npm run test:e2e

perf-budget:
	cd frontend && npm run build && npm run budget && npm run test:perf

dashboard:
	node tools/dashboard/server.mjs

dashboard-test:
	node --test tools/dashboard/server.test.mjs

check: lint test graph-check dashboard-test web-build web-test web-lint

db-migrate-local:
	frontend/node_modules/.bin/wrangler d1 migrations apply homebar-db --local

db-migrate-remote:
	frontend/node_modules/.bin/wrangler d1 migrations apply homebar-db --remote

deploy: deploy-worker deploy-pages

deploy-worker: web-build
	uv sync
	uv run pywrangler deploy --var "RELEASE:$$(git rev-parse --short=7 HEAD)"

deploy-pages: web-build
	frontend/node_modules/.bin/wrangler pages deploy frontend/dist --project-name homebar --branch main
