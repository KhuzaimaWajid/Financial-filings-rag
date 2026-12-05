# Financial Filings Intelligence (RAG over SEC 10-Ks)

Ask questions about 10-K filings and get an answer that cites the exact passages it came from, or a plain "not found". Every number in an answer is checked against the cited text. Retrieval and answer quality are measured by a script, and a CI gate fails the build when the numbers drop.

> **Read this first.** The code is tested, but several parts could not be run in the environment this was built in (no Docker, no network, no `pgvector`, no Anthropic key). The section [What has and has not been verified](#what-has-and-has-not-been-verified) says exactly which. **Retrieval and answer quality on real filings has not been measured yet.** The only measured numbers are a smoke test on a small synthetic corpus (see [Measured results](#measured-results)).

## Demo

https://github.com/user-attachments/assets/4dfdaa52-63f1-4d40-8738-de5f5086c960

*Walkthrough of the interface using sample data (fictional filings). This is rendered from the app's frontend code, not a recording of a live run.*




## Contents

[Architecture](#architecture) · [Quick start](#quick-start) · [How a question is answered](#how-a-question-is-answered) · [Evaluation](#evaluation) · [Measured results](#measured-results) · [Design decisions](#design-decisions) · [What has and has not been verified](#what-has-and-has-not-been-verified) · [Known limitations](#known-limitations) · [Configuration](#configuration) · [Repository layout](#repository-layout)

## Architecture

```mermaid
flowchart LR
  subgraph Ingestion["Ingestion (Celery, idempotent steps)"]
    EDGAR[(SEC EDGAR)] -->|"<10 req/s, shared Redis token bucket"| F[fetch]
    F --> P["parse HTML<br/>sections + tables"]
    P --> C["chunk<br/>sentences, tables whole"]
    C --> E["embed<br/>MiniLM, 384 dims"]
  end
  F -.raw HTML.-> RAW[(raw_filings volume)]
  C --> PG[("PostgreSQL 16<br/>chunks: text + vector HNSW + tsvector GIN")]
  E --> PG
  REDIS[(Redis)] -. rate limit, queue, cache, token budgets .- Ingestion

  subgraph Query["Query path (FastAPI)"]
    UI["React UI<br/>SSE stream"] -->|"POST /ask + JWT"| API[API]
    API --> RL{"per-user rate limit<br/>+ daily token budget"}
    RL --> CA{"answer cache"}
    CA -->|miss| R["hybrid retriever<br/>vector + keyword -> RRF"]
    R --> PG
    R --> LLM["Claude<br/>strict citation prompt"]
    LLM --> V["verifier<br/>citations + every number"]
    V -->|"tokens, verification, done"| UI
    CA -->|hit| UI
  end

  subgraph Eval["Evaluation"]
    Q[("questions.jsonl<br/>answerable + unanswerable")] --> RUN[run_eval.py]
    RUN --> R
    RUN --> LLM
    RUN --> GATE["baseline.json<br/>CI regression gate"]
  end
```

| Part | Technology |
|---|---|
| API | Python 3.12, FastAPI, Server-Sent Events (`sse-starlette`) |
| Store | PostgreSQL 16 + `pgvector` (HNSW, cosine) + built-in full-text search (GIN) |
| Queue and shared state | Celery + Redis (queues, rate-limit bucket, answer cache, token budgets) |
| Embeddings | `sentence-transformers/all-MiniLM-L6-v2`, 384 dimensions, runs on CPU |
| LLM | Anthropic Messages API (model set by `LLM_MODEL`) behind a small interface, so tests use a scripted model |
| Frontend | React 19 + TypeScript + Vite, served by nginx, which also proxies `/api` |
| CI | GitHub Actions: backend tests, retrieval eval gate, frontend, compose validation |

## Quick start

You need Docker with Compose, a real contact for the SEC `User-Agent`, and (for answers) an Anthropic API key.

```bash
cp .env.example .env
#   edit SEC_USER_AGENT ("Your Name you@real-domain.com"), JWT_SECRET (>= 32 random chars),
#   ANTHROPIC_API_KEY. SEC blocks clients that do not identify themselves.
make up                          # db, redis, migrations, api, 2 workers, frontend
make seed                        # loads 5 synthetic filings in ~1 minute, no EDGAR needed
make user EMAIL=you@example.com  # prompts for a password (or use the Register button, see ALLOW_REGISTRATION)
open http://localhost:3000       # API docs: http://localhost:8000/docs
```

Real filings:

```bash
make ingest TICKERS="AAPL MSFT NVDA"     # or: make ingest UNIVERSE=1   (101 tickers in backend/data/universe_100.txt)
make status                              # filings per state, chunks, failed steps
```

Ingestion is slow on purpose: EDGAR allows 10 requests per second and this client stays below that for all workers together. Every step can be re-run safely, so if something fails, fix it and queue the same command again.

Without Docker (development): create a venv, `pip install -r backend/requirements-dev.txt`, start Postgres with the `vector` extension and Redis, export the variables from `.env.example`, then `cd backend && alembic upgrade head && uvicorn app.api.main:app --reload`, a Celery worker as in `docker-compose.yml`, and `cd frontend && npm install && npm run dev`.

Other commands: `make test`, `make typecheck`, `make eval`, `make eval-gate`, `make frontend-test`, `make help`.

No `make` (for example on Windows)? Run the commands inside the Makefile directly. The equivalents of the quick start are `docker compose up -d --build`, `docker compose exec api python -m app.cli seed-fixtures --dir /eval/fixtures` and `docker compose exec api python -m app.cli create-user you@example.com`. On Windows PowerShell, set variables with `$env:NAME = "value"` if you do not use a `.env` file.

## How a question is answered

1. **Limits.** Per-user token bucket (burst, then steady rate) and a daily token budget. Over the limit gives HTTP 429 with `Retry-After`, before any retrieval or LLM cost.
2. **Cache.** Key = normalised question + filters + model + prompt version + `top_k` + a corpus version that changes whenever a filing is added. A hit replays the stored answer, passages and verification; it costs no tokens.
3. **Retrieval.** Company names and years in the question become SQL filters (`Apple ... 2024` searches only Apple's FY2024 filing). Then two searches run: vector (pgvector cosine) and keyword (Postgres full-text), 50 candidates each, merged by Reciprocal Rank Fusion. If the named year does not exist, the filter is dropped and the answer is told so.
4. **Generation.** The model sees numbered passages with a `Company | Form | Fiscal year | Section` header and a strict instruction: use only these passages, copy numbers exactly as written, cite `[n]` after every claim, reply `NOT_FOUND` otherwise. The text streams to the browser as it is generated; a `NOT_FOUND` reply is held back and replaced by a standard message, so the reader never sees the raw token.
5. **Verification.** Every `[n]` must exist, there must be at least one, and every number in the answer must literally appear (ignoring commas and trailing zeros) in a cited passage or its header. In `flag` mode (default) a failed check is shown as a warning and the offending numbers are underlined in the UI. In `reject` mode the answer is replaced by a refusal. Unverified answers are never cached.
6. **Accounting.** Real token usage is charged to the user's daily budget and the question is logged.

The browser shows the answer with clickable citation chips. Clicking one scrolls to and highlights the source passage; tables are rendered as tables, and numbers that also appear in the answer are highlighted inside the passage.

## Evaluation

`python eval/run_eval.py` measures, over a JSONL question file:

* **Retrieval**, for answerable questions: Recall@1/3/5/10 and MRR for **vector-only, keyword-only and hybrid**, with and without the automatic company/year filters, with a breakdown by question type (exact term, semantic, table, ...). A retrieved chunk counts as relevant if it comes from the right company and fiscal year (and section, if given) and contains the evidence phrase.
* **Answers**, when `ANTHROPIC_API_KEY` is set: **refusal accuracy** on unanswerable questions, false refusals on answerable ones, share of answers whose citations and numbers verified, share that cite a relevant passage, and share that contain the expected figure.

`--gate` compares the run with `eval/baseline.json` (per embedder, tolerance 0.03 = one question out of ~40) and exits 1 on a regression. It also enforces one rule that needs no baseline: hybrid Recall@5 must not be worse than vector-only Recall@5. `--update-baseline` records a run; do that only after reading the report. `--validate` checks that every question's evidence actually exists in the database, and the normal run refuses to continue if it does not.

**What the question sets are.** `eval/questions/fixtures.jsonl` has 41 answerable and 14 unanswerable questions about five *synthetic* filings of fictional companies (`eval/fixtures/`, generated deterministically and kept in git). It exists so CI can run without network access and guard the parser, chunker, SQL and fusion. **It cannot measure quality on real 10-Ks**, and a corpus of 33 chunks is far too small for Recall@5 to tell vector and hybrid apart (top 5 of 33 is already 15% of everything). The 100 answerable + 20 unanswerable questions about real filings in the specification have to be written by a person who has read the filings; `eval/questions/README.md` explains the workflow and `python -m app.cli find-evidence "phrase"` makes it quick. I did not generate them: a model writing both the questions and the "ground truth" would grade itself.

## Measured results

**Status: retrieval and answer quality on real filings are not measured yet.** Nothing in this repository should be read as a claim about how well the system performs on real 10-Ks. To measure it, ingest some real filings, write questions against them (see [Evaluation](#evaluation) and `eval/questions/README.md`), and run the eval. The results of that run belong in a table here, together with the embedding model and the LLM used.

**Synthetic corpus, hashing embedder (measured; a smoke test, not a quality claim).** 5 fictional filings, 33 chunks, 41 questions. Run against real PostgreSQL 16 with the repository's own SQL, but with `pgvector` replaced by an emulated cosine operator and an exact scan instead of HNSW (the extension could not be installed there). The hashing embedder is a bag-of-words stand-in, **not MiniLM**.

| Filters | Mode | Recall@1 | Recall@3 | Recall@5 | MRR |
|---|---|---|---|---|---|
| auto | vector | 39.0% | 85.4% | 97.6% | 0.633 |
| auto | keyword | 56.1% | 92.7% | 100.0% | 0.735 |
| auto | hybrid | 43.9% | 95.1% | 97.6% | 0.680 |
| none | vector | 39.0% | 82.9% | 95.1% | 0.622 |
| none | keyword | 56.1% | 87.8% | 100.0% | 0.727 |
| none | hybrid | 48.8% | 92.7% | 97.6% | 0.711 |

How to read it honestly: hybrid beats vector-only at ranks 1 to 3 and on MRR, and ties it at Recall@5, which is all this tiny corpus can show. **Keyword-only is better than hybrid here**, because a bag-of-words "embedding" adds noise to a keyword search and the questions contain distinctive terms. With MiniLM on real filings the picture may differ in either direction; that is what the real evaluation is for. The refusal metrics need an LLM and were not measured.

## Design decisions

Each entry says what was chosen, what was rejected and why, and what it costs.

**One PostgreSQL for everything (chunks, vectors, full-text, users, logs), not a separate vector database.**
Filters (company, year, section) are ordinary SQL joins, ingestion of a filing's chunks, embeddings and status commits atomically, and there is one thing to back up. Rejected: Qdrant or Pinecone, which add a second system and a consistency problem between it and the metadata. Cost: `pgvector` is not the fastest at very large scale. 100 companies x 3 years is roughly 10^5 chunks, which is small. When a filter is present the query does an exact scan over the filtered rows (a `MATERIALIZED` CTE) instead of trusting an HNSW index that would drop rows after approximate search; unfiltered queries use HNSW.

**Hybrid search with Reciprocal Rank Fusion, not weighted score addition.**
Cosine distance and `ts_rank` are on unrelated scales, so adding them needs a tuned weight that depends on the corpus. RRF uses only ranks and has one parameter (k=60, from the original paper). Cost: it throws away how *confident* each search was, and I have no real-data evidence yet that k=60 is right.

**Section-aware chunking where tables are never cut mid-row.**
10-K answers often live in tables (revenue by segment, capital ratios). A table is one chunk with its caption; if it exceeds the limit it is split between rows and every part repeats the title and header rows, so a row is never separated from its column names. Text is packed by sentence to about 220 estimated tokens with overlap, because MiniLM truncates at 256 word pieces. Cost: the token estimate is a word-based approximation; numeric-heavy text may exceed the real limit, and then the tail of that chunk is invisible to the *vector* search (the keyword search still sees it).

**Company and year detected from the question and applied as hard filters.**
Risk-factor language is nearly identical across companies, and a general-purpose embedding model does not reliably separate "Apple" from "Microsoft" in that text. Filtering makes the intent explicit. Cost: a company missing from the registry is silently not filtered (the eval has an `unknown_company` case for the answer side), and users can turn detection off.

**A mechanical number verifier, not an "LLM judge".**
It is deterministic, free, fast, and easy to test: every number in the answer must appear in the cited passages. Rejected for now: asking a second model whether the answer is supported, which costs tokens, adds its own errors and cannot be unit-tested. Cost, and this is a real one: it checks *presence of digits*, not meaning. A real number attached to the wrong claim passes; numbers are checked against the union of the cited passages, not per sentence; and a *correct* rounded or converted figure ("$416 billion" when the table says "416,161" in millions) fails. That last case will probably be the most common false alarm, which is why the default mode is `flag` (warn) and not `reject`.

**Redis token bucket in a Lua script for the EDGAR limit.**
All workers must share one budget, so a per-process limiter or a fixed `sleep` would break the moment a second worker starts. The Lua script is atomic and reads the Redis server clock, so worker clocks do not matter. 7 requests per second plus a burst of 2 means at most 9 in any one-second window, under SEC's 10. A 429 or 403 from SEC sets a shared cool-down so every worker backs off together.

**Idempotent, resumable ingestion.**
`accession_no` is unique; chunks are upserted on `(filing, ordinal)` with a content hash so unchanged chunks keep their embedding; chunks that no longer exist are deleted; a 10-K/A supersedes the original only when the new filing is fully embedded, so search never sees a half-loaded replacement; each step is recorded in `ingest_jobs` with an attempt counter. Re-running anything is safe. Cost: more SQL and more states than a naive "download, split, insert".

**Streaming answers with `fetch`, not `EventSource`.**
`EventSource` cannot send a POST body or an `Authorization` header, so the client reads the stream with `fetch` and a small, tested SSE parser (CRLF-framed events, chunk boundaries anywhere, keep-alive comments). nginx must not buffer (`proxy_buffering off`), or the answer arrives all at once.

**Login: scrypt password hashes, JWT bearer tokens kept in `localStorage`.**
Simple and has no CSRF surface. The cost is that any XSS bug could steal the token; httpOnly cookies avoid that but need CSRF protection. Acceptable for a demo-sized tool, a decision to revisit before a public deployment. `ALLOW_REGISTRATION=false` plus `make user` is the safe public setting.

**Per-user budgets are checked before and charged after.**
The cost of a request is unknown until the model finishes, so one request can overshoot the daily budget; the next one is refused. A hard cap would need a reservation scheme.

## What has and has not been verified

Built in a sandbox without Docker, without network (no package installs), without the `pgvector` extension and without an API key. So:

| Verified here | How |
|---|---|
| Parser, chunker, section logic, query parsing, RRF, verifier, refusal gate, prompt, cache, budgets, auth hashing and tokens, EDGAR helpers, answer pipeline (with a scripted model), eval metrics, gate, dataset checks | 217 unit tests, all passing |
| Rate-limiter Lua script | run by a real `redis-server` (including the 10 req/s bound) |
| All SQL (schema, upserts, supersede, retrieval, evidence checks, users, query log) | executed on real PostgreSQL 16 through a `psql` harness; `vector` emulated, no HNSW |
| Whole eval flow (seed, validate, retrieval metrics, baseline, gate), and that its results are reproducible | ran end to end on that database |
| Python types | `mypy` clean on `backend/app` and the eval code |
| Frontend logic and components | 54 tests including rendering with the real React 19; type check passes under strict mode against a stub of the React types; the app bundles with esbuild |
| `docker-compose.yml`, `ci.yml` | parsed; `docker compose config` accepts the compose file |

| **Not run** | Risk |
|---|---|
| FastAPI routes and SSE responses, Celery tasks, the SQLAlchemy session code (`db.py`) | Written and type-checked, never executed. Expect a first-run fix or two. |
| Real `pgvector` (extension, HNSW index, `<=>` operator, `SET LOCAL hnsw.*`) | The migration and queries follow the documented API; unverified against the real extension. |
| The MiniLM model, the Anthropic API call, the prompt on a real model | Answer quality, refusal behaviour and token usage are unknown. |
| Parsing real EDGAR iXBRL documents | Only synthetic filings (modelled on real quirks) were parsed. Real ones are messier and this is the likeliest place for the first bugs. |
| `docker build` of either image, `npm install`, `vite build`, `vitest` itself, the GitHub Actions workflow | `package-lock.json` does not exist yet; commit it after the first install. Versions are caret ranges. |

If something breaks on first run, start with: `docker compose logs migrate api`, then `make status`, then `python -m pytest -q`.

## Known limitations

* **Quality on real filings is unknown** (see above). Treat every claim about retrieval quality in this repo as a hypothesis until `make eval` has run on your data.
* **Numbers and units.** The verifier matches digits. Tables stated "in millions" and answers that restate them in billions will be flagged even when correct.
* **Prompt injection.** Passage text is untrusted content; the prompt tells the model to treat it as data and never as instructions, and the verifier limits what a hijacked answer can claim, but there is no stronger isolation.
* **Only 10-K body text.** Exhibits, XBRL facts, 10-Q and 8-K are not ingested. Filings that put Items 7/8 in an exhibit (some do) will have thin sections.
* **Fiscal year** is derived from the period end date with a simple rule (a period ending in January or the first week of February belongs to the previous year, as for 52/53-week retailers); other unusual calendars need checking.
* **No account recovery, email verification or admin UI.** Rate limiting on login and registration exists; nothing more.
* **One LLM vendor** behind a small interface; the cache key includes the model, so switching is safe, but only the Anthropic client is implemented.
* **The CI gate on the synthetic corpus protects plumbing** (parsing, SQL, fusion, determinism). It will not notice that answers got worse on real documents.

## Configuration

All settings are environment variables (see `.env.example`, defaults in `backend/app/config.py`).

| Variable | Default | Meaning |
|---|---|---|
| `SEC_USER_AGENT` | required | `Name email`; EDGAR blocks anonymous clients |
| `JWT_SECRET` | required | >= 32 characters |
| `ANTHROPIC_API_KEY`, `LLM_MODEL` | empty, `claude-sonnet-5-5` | `/ask` returns 503 without a key; search and retrieval eval work without |
| `EMBEDDING_BACKEND` | `minilm` | `hash` = offline test embedder (CI) |
| `SEC_RATE_PER_SEC`, `SEC_BURST` | 7, 2 | stay below 10 requests per second in total |
| `INGEST_YEARS` | 3 | latest fiscal years per company |
| `CHUNK_MAX_TOKENS`, `CHUNK_OVERLAP_TOKENS` | 220, 40 | changing these means `python -m app.cli reprocess --all` |
| `ANSWER_TOP_K` | 5 | passages given to the model |
| `NUMBER_CHECK_MODE` | `flag` | `reject` replaces unverified answers with a refusal |
| `DAILY_TOKEN_BUDGET`, `USER_RATE_PER_MIN` | 200000, 20 | per user |
| `ALLOW_REGISTRATION` | `true` | set `false` for anything public and use `make user` |

## Repository layout

```
backend/app/
  api/        FastAPI app, auth + search + ask routes, dependencies, schemas
  answer/     prompt, LLM client, streaming refusal gate, verifier, cache, budgets, pipeline, query log
  auth/       scrypt + JWT, user SQL
  edgar/      EDGAR client and URL/submission parsing
  ingest/     parser, sections, chunker, service (SQL), pipeline steps, Celery tasks, fixture seeding
  search/     embedder, query parsing, SQL builders, RRF, retriever
  ratelimit.py, config.py, db.py, models.py, cli.py
backend/alembic/   migrations      backend/tests/   unit + integration tests
eval/
  evalkit/    dataset, metrics, runner, gate, report, corpus check
  fixtures/   synthetic filings + generator       questions/   JSONL + authoring guide
  baseline.json   run_eval.py   tests/
frontend/src/   sse, citations, askState (pure, tested), api, hooks, components
.github/workflows/ci.yml   docker-compose.yml   Makefile
```
