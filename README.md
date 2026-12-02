# AI Agents Dashboard: Backend

FastAPI service behind the **AI Agents Performance Overview** dashboard (frontend repo: `AI-Agents-Dashboard-Frontend`).
It reads Copilot and Cristal traces from Azure Databricks Unity Catalog and answers the dashboard's `/api/v1/*` calls
in the shapes the frontend's TypeScript models expect (`{ data, meta }`, camelCase).

## Set up

Needs [uv](https://docs.astral.sh/uv/) and Python 3.12 (uv installs it if missing).

```bash
uv sync                      # creates .venv with runtime + dev dependencies
cp .env.example .env         # then fill in the Databricks values
uv run pre-commit install    # run lint/format/security checks before every commit
```

## Run

```bash
uv run uvicorn dashboard_api.main:create_app --factory --reload
```

- API docs: http://localhost:8000/docs
- Point the frontend at it with `VITE_API_BASE_URL=http://localhost:8000` in the frontend's `.env`.
- Without Databricks settings, the server still starts. `/health` works, and data endpoints answer `503 data_unavailable`.

## Checks (run before raising a PR)

```bash
uv run ruff format .         # format
uv run ruff check .          # PEP 8, imports, bugs, security (S), Google docstrings (D)
uv run pylint src            # code smells
uv run bandit -c pyproject.toml -r src   # security
uv run vulture               # unused code
uv run pip-audit             # known vulnerabilities in dependencies
uv run pytest                # tests
```

`pre-commit` runs ruff, ruff-format, pylint and bandit automatically on commit.

## Project layout

```
config/                 non-secret configuration, tracked in git
  dashboard.json        thresholds, targets, cost rates, tool labels, table → business area names, Cristal's schemas
  releases.json         agent versions (chart markers, Release history)
  assistants.json       options for the Assistant filter
.env.example            template for .env, which holds secrets and environment values (git-ignored)
src/dashboard_api/
  main.py               entry point: create_app(), logging set-up, service wiring, request logging, CORS
  settings.py           all settings (pydantic-settings, read from env / .env)
  logging_setup.py      logging configuration (plain or JSON lines)
  api/                  HTTP layer only: routes, query parsing, error handlers
    routes/             one module per dashboard area
    dependencies.py     shared services, global filter query (from/to/channel/person/type/result/prevFrom/prevTo)
    errors.py           { code, message } error responses
    http_cache.py       ETag / Cache-Control and 304 answers for data endpoints
  schemas/              request/response models (camelCase on the wire), mirroring the frontend's models/*.ts
  domain/               pure rules, no I/O: facts (one row per question / step), rules (failed? cause? tool? cost?), metrics
  services/             one module per page: executive, ops_sections, ops_issues, operations (left column), explorer;
                        store.py caches warehouse reads per data version; disruptions.py is shared
  repositories/         the only code that runs SQL (Databricks SQL connector, named parameters)
    sql/                the SQL itself, one file per query
tests/                  pytest, against a fake warehouse (no Databricks needed)
```

Layer rules: routes call services; services call repositories; only repositories run SQL.
Values are always bound as named parameters. Only validated catalog/schema names go into SQL text.

## Data sources (Unity Catalog)

| Object | Used for |
| --- | --- |
| `copilot_turns` | Freshness (`updated_at`, `turn_start`), channels, people, date range, first question per person |
| `e2e_turns` (view) | One row per question with the linked Cristal trace: duration, state, tokens, cost, SQL, tool errors (`sql/turns.sql`) |
| `copilot_otel_spans` | Copilot steps: tool call timings, errors, the explorer flow (`sql/turns.sql`, `sql/spans.sql`) |
| `sql_agent_otel_spans` | Cristal steps: errors, run_sql attempts, prompt sizes, the explorer flow |
| `system.information_schema.tables` | When the tables Cristal queries were last changed (Source data freshness) |

## How figures are worked out

The backend reads one row per question for the requested window (and the steps only where a section needs them), then
computes every figure in Python with the rules in `domain/rules.py`. At current volumes this is fast and keeps every
formula in one readable place; heavy aggregations can move into SQL or summary tables when volumes grow.

- **DAU** (daily active users) = average number of people per day across the selected days (days without use count as
  0). **MAU** (monthly active users) = people who used it in the 30 days up to the period's last day (the Adoption
  card shows MAU). **Stickiness** = DAU / MAU.
- **Summary › Going well / Needs attention** come from `/executive/summary`: `changes` (other figures with their previous
  values; the frontend splits them by `better`) and `problems` (failed questions out of those counted and their top
  cause, slow answers, blocked access). Disruptions and outage days are Operations figures, not Executive ones. The five cards already show their own targets and changes.
- **Answered** = Copilot reported success and, if Cristal was called, its trace didn't end in `ERROR`.
- **Failure cause** (first that matches, from the error text of every failed step): blocked access → timeout → service
  down (5xx) → Cristal called but no trace → Cristal error → Copilot error. Blocked access isn't counted as a failure.
- **Tool** = Cristal when `uses_databricks`; otherwise the first Copilot tool, named with `dashboard.json › tools`.
- **Data area** = first table after FROM/JOIN in Cristal's SQL, named with `dashboard.json › dataAreas` (keys can be bare
  table names). Tables not listed show their own name without catalog and schema (`line_item` → "Line item"); the
  full `catalog.schema.table` stays in tooltips (`detail`) and in Source data freshness (`fullName`).
- **Cost incurred** = cost of the questions in the selected period only (no forecast, projection or budget anywhere):
  **Copilot** = Copilot Credits × `usdPerCopilotCredit` ($0.01): each question uses one generative answer (2 credits) plus
  one agent action (5 credits) per tool or agent Copilot called, Cristal included, per Copilot Studio's billing rates
  (https://learn.microsoft.com/en-us/microsoft-copilot-studio/requirements-messages-management). Usage by Microsoft 365
  Copilot licensed users isn't charged per credit; set the price to 0 if that applies. **Cristal** = model cost from the
  MLflow trace when recorded (else tokens × rate), plus the SQL rate per question and the endpoint per day. All rates
  are in `dashboard.json › cost`; the Databricks ones are placeholders until real rates are filled in.
- **Fixed on retry** = an answered Cristal question with at least one failed tool step. **Throttled** = a step error
  mentioning 429 / rate limit.
- **Time split**: Cristal = its trace duration; handoff = the Copilot call to Cristal minus that; other agents = Copilot's
  other tool calls; Copilot = the rest.
- Hours (busy times, busiest hour) and day boundaries are **UTC** until the business time zone is agreed.

**Not available yet** (the figure shows the reason instead of a number): everything that needs the automatic quality
checks or user feedback (Answer quality, positive feedback, low-score and thumbs-down lists, Quality checks and review),
"returned no rows", Copilot model calls, storage growth and telemetry cost.

## API and caching

- Every data endpoint answers `{ data, meta: { dataVersion, dataThrough, generatedAt } }`; errors answer `{ code, message }`.
- `dataVersion` is a short hash of the latest `copilot_turns.updated_at` and `turn_start`, so it changes after each pipeline run.
- Freshness is read from the warehouse at most once a minute (`FRESHNESS_TTL_SECONDS`); requests arriving together share one read.
- **One read per data version:** all questions and their steps (without inputs/outputs) for the last `HISTORY_DAYS`
  (default 400) are read once when the data version changes, then every section, window and filter is answered from
  memory. Step inputs/outputs are read only for the question opened in the explorer. Concurrent requests for the same
  data wait for one read. Connections to the SQL warehouse are pooled and reused.
- **Finished answers are shared:** each answer is kept per data version, endpoint, filters and section options
  (`Answer.respond` in `api/dependencies.py`). The first person to open a view with given filters works it out; everyone
  else (other people, other tabs, going back and forward) gets the same answer straight from memory until the next
  pipeline run changes the data version, which clears them all.
- **Browser caching:** data answers carry a weak `ETag` (hash of data version + path + query string + an id made at
  each backend start, so a restart after a code or config change never serves old copies) and
  `Cache-Control: private, no-cache` (`api/http_cache.py`). A browser that already holds the answer gets an empty
  `304 Not Modified`, so repeat views don't download the body again and never show data older than the current version.
  `/api/v1/freshness` and error responses are `no-store`. When sign-in arrives, the person's role must be added to both
  the answer key and the ETag.
- There's no Redis, as agreed; revisit if there's more than one instance, or if `HISTORY_DAYS` of data no longer fits
  comfortably in memory (then move aggregations into SQL or summary tables).
- Each warehouse query is logged at INFO with its name, row count and duration (never the SQL or values), so slow
  steps are easy to spot.
- `status: "delayed"` when nothing has loaded for more than twice `PIPELINE_INTERVAL_MINUTES`.
- Day boundaries are UTC for now; the business time zone is still to be agreed with the client.
- Logs never contain query strings, question text or names: request lines log method, path, status and time only.

| Endpoint | Status |
| --- | --- |
| `GET /health` | ✅ |
| `GET /api/v1/freshness`, `/meta` | ✅ (releases come from `config/releases.json`; fill in real dates) |
| `GET /api/v1/overview` | ✅ |
| `GET /api/v1/executive/summary`, `/adoption`, `/experience`, `/reliability`, `/cost` | ✅ |
| `GET /api/v1/executive/quality` | ✅ shape only: quality checks and feedback not connected yet |
| `GET /api/v1/operations/summary`, `/issues`, `/issues/{box}` | ✅ |
| `GET /api/v1/operations/{section}` (10 sections) | ✅ (`quality-checks` not connected yet) |
| `GET /api/v1/explorer/conversations`, `/conversations/{id}`, `/turns/{turnId}/flow` | ✅ |

Every response shape mirrors the frontend's `src/models/*.ts`. Tests run every endpoint against a fake warehouse with
realistic rows (`tests/fake_data.py`).

## Dependencies

| Package | Why |
| --- | --- |
| `fastapi` | Web framework, agreed for the backend |
| `uvicorn` | ASGI server to run FastAPI |
| `pydantic-settings` | Typed settings from env / `.env` (replaces python-dotenv) |
| `databricks-sql-connector` | Query Unity Catalog through a SQL warehouse |

Development only: `ruff`, `pylint`, `bandit`, `vulture`, `pip-audit` (static analysis, as the engineering standards require), `pytest` + `httpx` (tests; FastAPI's TestClient needs httpx), `pre-commit`.

## Still to decide

- Connect quality checks (MLflow assessments) and user feedback (`copilot_feedback_events` via `e2e_turns`).
- Content restriction by role: question, answer and step inputs/outputs are returned to everyone until sign-in exists.
- Sign-in and roles (backend-for-frontend with Entra ID cookie was the plan); content fields will be null for roles that may not see them.
- Pre-warming common views when the data version changes (the backend's own freshness check notices it; no cron).
  Today the first person after a pipeline run waits for the one read; everyone after that is answered from memory.
- Authentication to Databricks in shared environments: service principal (OAuth M2M) instead of a personal token.
- Business time zone for day boundaries.
- Hosting.
