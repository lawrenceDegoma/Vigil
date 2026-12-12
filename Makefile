# Vigil developer commands. Run `make help`.
EDGE := services/edge
UV   := uv --directory $(EDGE)

.PHONY: web-check check-footage help setup test test-fast lint format typecheck check demo analyze evaluate bench simulate pi-compat clean backend-setup backend-check sms-dry-run

help:
	@echo "setup      install the edge dev environment (uv, Python 3.11)"
	@echo "test       run the full edge test suite"
	@echo "test-fast  skip slow end-to-end tests"
	@echo "lint       ruff lint + format check"
	@echo "format     apply ruff formatting"
	@echo "typecheck  mypy (strict)"
	@echo "check      lint + typecheck + test"
	@echo "demo       generate a synthetic scenario and analyze it (writes runs/demo)"
	@echo "analyze    VIDEO=path [ARGS='--plot --overlay'] analyze a video file"
	@echo "evaluate   run the synthetic evaluation set"
	@echo "bench      offline analysis benchmark on this machine"
	@echo "simulate   run the live service on a looping synthetic scenario (Ctrl-C to stop)"
	@echo "check-footage  replay the private labelled clips (both real seizures must alert)"
	@echo "pi-compat  run tests on Debian Bookworm arm64 with apt OpenCV/NumPy (Docker)"
	@echo "backend-setup  install pinned Supabase CLI + Deno (npm) and start the local stack (Docker)"
	@echo "backend-check  Deno fmt/lint/type-check + unit tests + pgTAP database tests"
	@echo "sms-dry-run    end-to-end alert/reminder/offline dry run, mock SMS only (Phase 3 gate)"
	@echo "web-check      portal (apps/web): typecheck, unit tests, production build"

setup:
	$(UV) sync --python 3.11 --extra plot

test:
	$(UV) run pytest

test-fast:
	$(UV) run pytest -m "not slow"

lint:
	$(UV) run ruff check src tests
	$(UV) run ruff format --check src tests

format:
	$(UV) run ruff format src tests
	$(UV) run ruff check --fix src tests

typecheck:
	$(UV) run mypy

check: lint typecheck test

demo:
	./scripts/demo.sh

analyze:
	@test -n "$(VIDEO)" || (echo "usage: make analyze VIDEO=path/to/clip.mp4 [ARGS=...]" && exit 2)
	uv run --project $(EDGE) vigil analyze "$(VIDEO)" $(ARGS)

evaluate:
	uv run --project $(EDGE) vigil evaluate --synthetic

bench:
	uv run --project $(EDGE) vigil bench

check-footage:
	uv run --project services/edge python scripts/check_footage.py

pi-compat:
	./scripts/pi-compat-test.sh

simulate:
	uv run --project $(EDGE) vigil run --source synthetic:mixed --loop --data-dir data/edge-sim

backend-setup:
	npm ci --no-fund --no-audit
	npx supabase start

FN := --config supabase/functions/deno.json
backend-check:
	npx deno fmt $(FN) --check supabase/functions supabase/tests/e2e
	npx deno lint $(FN) supabase/functions supabase/tests/e2e
	npx deno check $(FN) supabase/functions/*/index.ts supabase/functions/_shared/*.ts supabase/tests/e2e/*.ts
	npx deno test $(FN) --allow-read supabase/functions/_shared
	npx supabase test db

sms-dry-run:
	./scripts/sms-dry-run.sh

web-check:
	cd apps/web && npm ci --no-fund --no-audit && npm run typecheck && npm test && \
	  VITE_SUPABASE_URL=https://example.invalid VITE_SUPABASE_PUBLISHABLE_KEY=placeholder npx vite build --mode production

clean:
	rm -rf runs $(EDGE)/.pytest_cache $(EDGE)/.mypy_cache $(EDGE)/.ruff_cache
