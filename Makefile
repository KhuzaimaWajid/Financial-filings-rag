# Common tasks. `make help` lists them.
.DEFAULT_GOAL := help
COMPOSE ?= docker compose

.PHONY: help
help:  ## show this help
	@grep -E '^[a-zA-Z_-]+:.*?## ' $(MAKEFILE_LIST) | awk 'BEGIN {FS = ":.*?## "}; {printf "  %-14s %s\n", $$1, $$2}'

.PHONY: up
up:  ## build and start everything (needs .env, see .env.example)
	$(COMPOSE) up -d --build
	@echo "UI: http://localhost:3000   API docs: http://localhost:8000/docs"

.PHONY: down
down:  ## stop everything (data volumes are kept)
	$(COMPOSE) down

.PHONY: logs
logs:  ## follow the logs of the api and the workers
	$(COMPOSE) logs -f api worker worker-embed

.PHONY: seed
seed:  ## load the synthetic fixture filings (no EDGAR, no SEC User-Agent needed for this step)
	$(COMPOSE) exec api python -m app.cli seed-fixtures --dir /eval/fixtures

.PHONY: user
user:  ## create a login: make user EMAIL=you@example.com
	@test -n "$(EMAIL)" || (echo "usage: make user EMAIL=you@example.com" && exit 2)
	$(COMPOSE) exec api python -m app.cli create-user $(EMAIL)

.PHONY: ingest
ingest:  ## queue real EDGAR ingestion: make ingest TICKERS="AAPL MSFT"  (or UNIVERSE=1 for the 100-company list)
ifdef UNIVERSE
	$(COMPOSE) exec api python -m app.cli ingest --universe data/universe_100.txt
else
	$(COMPOSE) exec api python -m app.cli ingest --tickers $(TICKERS)
endif

.PHONY: status
status:  ## ingestion progress
	$(COMPOSE) exec api python -m app.cli status

.PHONY: eval
eval:  ## run the eval inside the stack (answers are included when ANTHROPIC_API_KEY is set)
	$(COMPOSE) exec api python /eval/run_eval.py

.PHONY: eval-gate
eval-gate:  ## same, but exit 1 if a metric fell below eval/baseline.json
	$(COMPOSE) exec api python /eval/run_eval.py --gate

.PHONY: test
test:  ## unit tests (integration tests run too when TEST_DATABASE_URL / TEST_REDIS_URL are set)
	python -m pytest -q

.PHONY: typecheck
typecheck:  ## mypy for the backend and eval code, tsc for the frontend
	python -m mypy --ignore-missing-imports backend/app eval/evalkit eval/run_eval.py
	cd frontend && npm run typecheck

.PHONY: fixtures
fixtures:  ## regenerate the synthetic filings after editing eval/fixtures/build_fixtures.py
	python eval/fixtures/build_fixtures.py

.PHONY: frontend-test
frontend-test:  ## frontend unit and component tests
	cd frontend && npm test
