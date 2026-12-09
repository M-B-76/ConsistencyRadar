# Consistency Radar

Evidence-based consistency, compliance, and knowledge-drift detection across
documents, policies, requirements, and source code.

## Repository structure

```text
consistency-radar/
├── backend/
│   ├── app/
│   │   ├── api/
│   │   ├── core/
│   │   ├── models/
│   │   ├── services/
│   │   │   ├── ingestion/
│   │   │   ├── parsing/
│   │   │   ├── embeddings/
│   │   │   ├── claims/
│   │   │   ├── retrieval/
│   │   │   ├── analysis/
│   │   │   └── evidence/
│   │   └── main.py
│   └── tests/
├── frontend/
├── workers/
├── evaluation/
│   ├── datasets/
│   ├── benchmarks/
│   └── scripts/
├── docs/
├── docker/
└── README.md
```

The initial implementation will follow the milestones and design principles
described in the project specification.

## Local development

Install the backend and development dependencies:

```bash
python -m pip install -e ".[dev]"
```

Run the API from the repository root:

```bash
uvicorn app.main:app --app-dir backend --reload
```

The initial ingestion slice exposes `GET /health`, `POST /api/projects`, and
`POST /api/projects/{project_id}/sources` for TXT, Markdown, PDF, DOCX, and
HTML files (text in UTF-8, with a Windows-1252 fallback). Page numbers (PDF)
and section headings (Markdown, HTML, DOCX heading styles) are kept on chunks
and claims; HTML scripts, styles, and navigation are skipped, and table rows
are kept as `cell | cell` lines.

Configuration files (JSON, YAML, TOML, `.env`, INI/CFG) are flattened into
`key.path = value` lines, each a configuration claim: `auth.password.minLength = 8`
can violate a rule or contradict a README, and two files setting the same key
to different text values (`database.engine = mysql` vs `postgresql`) conflict.
Spreadsheets (CSV, TSV, XLSX) become one line per cell, labelled by the row's
first cell and the column header (`Invoices Retention = 7 years`), so a policy
matrix can contradict prose or violate a rule (XLSX dates appear as Excel
serial numbers; formulas as their last computed value). Files without
extractable text, such as scanned PDFs, are rejected with an explanation (OCR
is not supported), and PDFs with textless pages get a warning.
Source code (Python, JavaScript/TypeScript) contributes the facts
documentation describes: upper-case constants (`SESSION_TIMEOUT_SECONDS = 30 * 60`
becomes 1800 seconds, since a unit in the key applies to the number),
FastAPI/Flask/Express routes, the required fields of Pydantic request models,
and model field constraints. A README saying "the session timeout is 15
minutes" then contradicts the code. Code files without such facts are skipped
by the CLI; function bodies and logic are not interpreted.
Dependency manifests (`requirements*.txt`, `package.json`, `pyproject.toml`)
become one line per declaration (`dependency fastapi = >=0.115,<1.0`,
`runtime node = >=20`), so documented versions can be compared with declared
ones and manifests pinning different versions of a package conflict.
OpenAPI/Swagger documents are summarised per operation (`POST /users required
fields = email, username`, field constraints, responses, security). Values of
secret-looking keys and credentials in URLs are redacted from the extracted
text; the original file is stored as uploaded. The CLI skips dependency and
build folders (`node_modules`, `venv`, `dist`, ...), lock files, and files over 5 MB.
Projects and parsed documents are persisted in SQLite by default. Set the
`DATABASE_URL` environment variable to use another SQLAlchemy-supported
database; for PostgreSQL install the `postgres` extra
(`pip install -e ".[postgres]"`) and use `postgresql+psycopg://...`.

The schema is managed with Alembic (`backend/app/migrations`). The API applies
pending migrations at startup; databases created before migrations existed
are upgraded in place and stamped. After changing a model, create a revision
with `alembic revision --autogenerate -m "describe the change"` and review it.
PostgreSQL DDL has been checked with `alembic upgrade head --sql`, but the
application has not yet been run against a PostgreSQL server.

Each parsed document is split into provenance-preserving chunks and indexed
with a deterministic local embedding provider. Search is available through
`GET /api/projects/{project_id}/search?query=...`. The local provider avoids a
model download during development and is replaceable by a hosted or
transformer-based provider later.

Azure OpenAI is supported as an opt-in LLM provider through
`AZURE_OPENAI_ENDPOINT`, `AZURE_OPENAI_API_KEY`, `AZURE_OPENAI_DEPLOYMENT`, and
optionally `AZURE_OPENAI_API_VERSION`. The current default analysis remains
deterministic; Azure reasoning will be added only to semantic comparison and
explanation steps, with retrieved evidence supplied in the prompt.

For embeddings, the default is the offline deterministic hash provider.
For real semantic retrieval, install `nomic-embed-text` on the Ollama machine:

```powershell
ollama pull nomic-embed-text
```

Then configure the API machine to use it:

```powershell
$env:EMBEDDING_PROVIDER="ollama"
$env:OLLAMA_BASE_URL="http://OTHER-PC-IP:11434"
$env:OLLAMA_EMBEDDING_MODEL="nomic-embed-text"
```

Restart the API after setting these variables. Existing chunks created with
the hash provider need to be re-ingested or re-indexed before semantic search
uses the new embedding dimension.

The ingestion pipeline also extracts deterministic claim candidates from
structured sentences and preserves their evidence offsets. Retrieve claims
for a document with
`GET /api/projects/{project_id}/documents/{document_id}/claims`. This first
extractor is intentionally conservative and is designed to be evaluated
before adding LLM-assisted semantic extraction.

Each claim keeps its original text and also stores a normalized structure:
the value kind (`quantity`, `version`, `number`), its dimension (`duration`,
`data_size`, `temperature`, `count:user`, `version:tls`, ...), the value in a
base unit (seconds, bytes, °C), the bound (`exact`, `min`, `max`) and stemmed
key terms. Numbers with thousands separators, spelled-out numbers, and
`KEY = value` configuration lines are recognised. The deterministic comparator
only compares claims with matching key terms and compatible dimensions, then
checks values against their bounds, so "60 minutes" and "1 hour" agree while
"at most 30 days" and "90 days" conflict.

Run contradiction analysis with `POST /api/projects/{project_id}/analyze`.
Findings retain both claims, their evidence offsets, confidence, severity,
status, and an explanation. Re-running analysis is idempotent for an existing
claim pair.

Finding statuses can be updated through
`PATCH /api/projects/{project_id}/findings/{finding_id}` with one of
`needs_review`, `confirmed`, `dismissed`, or `resolved`.

Analysis uses deterministic comparison by default. Azure semantic comparison
is opt-in with `POST /api/projects/{project_id}/analyze?provider=azure`; it
requires the Azure environment variables listed above and returns `503` when
the provider is not configured.

Ollama/Qwen semantic comparison is available with
`POST /api/projects/{project_id}/analyze?provider=ollama`. Configure
`OLLAMA_BASE_URL` and `OLLAMA_CHAT_MODEL` (default: `qwen2.5:7b`) in the API
process. The request sends only candidate claims, not full documents.

With an LLM provider the analysis is hybrid: deterministic conflicts become
findings directly, and the model is asked only about semantically similar pairs
the rules did not flag. Model decisions are cached per claim pair and model, so
re-running an analysis (or resuming one that timed out) skips pairs already
compared.

### Source versions

Uploading a file with the same name as an existing source creates a new
version (an identical file is rejected). Only current versions are analyzed;
open findings whose evidence came from a replaced version are resolved
automatically with a note, while confirmed or dismissed findings keep their
status. `GET /api/projects/{project_id}/sources/{source_id}/changes` lists the
claims changed, added, and removed compared with the previous version.

### Deleting projects and sources

`DELETE /api/projects/{project_id}` and
`DELETE /api/projects/{project_id}/sources/{source_id}` (`?all_versions=true`
for every version of the file) permanently remove the data and everything
derived from it: claims, findings, cached model decisions, rules, run history,
and the stored original files. Deleting the current version of a file makes
the previous version current again. Both are refused (409) while an analysis
is running. The dashboard asks for a second click before deleting.

### Outdated documents

Each document's last-update date is taken from its text ("Last updated: 3 March
2025", "Effective date: …", front matter `date:`), or else from DOCX or PDF
metadata. When two dated documents conflict, the recommendation names the
older one as possibly outdated, and an issue without a majority value points
to the most recently updated source.

### Compliance rules

`POST /api/projects/{project_id}/rules` with `{"text": "Passwords must be at
least 12 characters.", "severity": "CRITICAL"}` adds a rule. Rules are parsed
like claims (a rule without a checkable value is rejected with guidance) and
checked deterministically on every analysis run: a document requiring at
least 16 characters complies, one allowing 8 does not. Rules can be disabled,
re-prioritised, or deleted together with their findings.

### Issues, recommendations, and reports

Findings that share claims are grouped into issues
(`GET /api/projects/{project_id}/finding-groups`) showing how many claims state
each value, so a single outdated document stands out; `PATCH` on a group sets
the status of all its findings. Each finding and issue carries a rule-based
recommendation. `GET /api/projects/{project_id}/report?format=html|markdown|csv|json`
exports an audit report (optionally filtered with `status=`); the HTML report
is print-ready for saving as PDF.

### Command-line check for CI and pull requests

```bash
consistency-radar check docs/ README.md --rules compliance-rules.txt --fail-on HIGH
```

Checks the files (directories recursively, hidden folders skipped) with the
deterministic engine and any rules, prints the issues with their evidence, and
exits with status 1 when a finding reaches the `--fail-on` severity (`never`
to only report; 2 on usage errors). `--format markdown|json|html|csv` and
`--output` produce the same reports as the API. Nothing leaves the machine.
A rules file holds one rule per line, optionally prefixed with a severity
such as `[CRITICAL]`; `#` starts a comment. In a GitHub workflow:

```yaml
- run: pip install "consistency-radar @ git+https://github.com/<owner>/ConsistencyRadar"
- run: consistency-radar check docs/ --rules docs/compliance-rules.txt --fail-on HIGH
```

### Continuous monitoring of a folder

```bash
consistency-radar sync docs/ --server http://127.0.0.1:8000 --project "Security docs" \
    --create --analyze ollama --watch 300
```

Each pass uploads new files and files whose content changed (they become new
versions, which retires findings based on the old text), skips unchanged files
by content hash, reports files removed locally (`--prune` deletes them on the
server), and when something changed runs an analysis and prints how many
findings were added and resolved. `--watch SECONDS` repeats until interrupted;
`API_TOKEN` is sent when set.

### Unsupported claims

In analysis runs with an LLM provider, capability, performance, and
certification claims ("supports 50,000 concurrent users", "99.99% uptime",
"SOC 2 certified") are checked against the most similar excerpts of the
project's *other* documents. The model answers supported, contradicted, or
unsupported; "supported" must cite an excerpt. Unsupported and contradicted
claims are listed at `GET /api/projects/{project_id}/unsupported-claims` (add
`include_supported=true` for all), have a review status (`PATCH`), appear in
the dashboard and in reports, and each claim is checked once per model.
`UNSUPPORTED_CLAIM_CHECK=false` turns the check off.

### Background analysis runs

`POST /api/projects/{project_id}/analysis-runs?provider=...` queues a run and
returns `202`; poll `GET /api/projects/{project_id}/analysis-runs/{run_id}` for
`status`, `phase` (`loading_claims`, `deterministic`, `retrieval`, `semantic`,
`saving_findings`), `progress_current`/`progress_total`, claim and pair counts,
and per-phase `timings` in milliseconds. Only one run per project can be active:
a second request returns `409` with the active `run_id`. Runs left active by an
API restart are marked failed at startup (one API process per database is
assumed).

### Worker processes

By default (`RUN_EXECUTION=inline`) runs execute inside the API process and a
restart marks them failed. With `RUN_EXECUTION=worker` the API only queues
runs and one or more `consistency-radar worker` processes execute them (same
`DATABASE_URL` and settings as the API). A run is claimed with a conditional
update, so it executes once; a run whose worker stops reporting progress is
queued again, at most twice. `POST /api/projects/{id}/analysis-runs/{run_id}/cancel`
cancels a queued run or stops a running one at its next progress update
(completed LLM comparisons are kept, so starting again is cheap).

### Metrics

`GET /metrics` serves Prometheus metrics: request counts and durations, and
projects, documents, findings (by status and severity), analysis runs (by
status and provider), and evidence-check verdicts. Labels never contain
document content or project names. It needs the token in token mode and an
administrator in users mode.

### Checking the Ollama host

`GET /health/ollama` reports whether `OLLAMA_BASE_URL` is reachable and whether
the configured chat and embedding models are installed (`200` when ready,
`503` with a reason otherwise).

### Configuration

| Variable | Default | Purpose |
|---|---|---|
| `ANALYSIS_TIMEOUT_SECONDS` | `1800` | Total time budget for one analysis run; completed comparisons are kept. |
| `ANALYSIS_MAX_PAIRS` | `500` | Maximum semantic candidate pairs sent to the model per run. |
| `CLAIM_SIMILARITY_THRESHOLD` | `0.35` | Minimum embedding similarity for a candidate pair. |
| `OLLAMA_CHAT_TIMEOUT` | `300` | Seconds per Ollama chat request (a timed-out request is retried once). |
| `OLLAMA_EMBEDDING_TIMEOUT` | `180` | Seconds per Ollama embedding request (allows for loading the model). |
| `OLLAMA_EMBEDDING_BATCH_SIZE` | `32` | Texts per batch embedding request. |
| `AZURE_OPENAI_TIMEOUT` | `60` | Seconds per Azure OpenAI request. |
| `AUTH_MODE` | `none` / `token` | `users` for accounts and project roles, `token` for one shared token, `none` for no authentication. |
| `API_TOKEN` | unset | Require this token for the API (see Access token). |
| `CORS_ORIGINS` | `http://127.0.0.1:5500,http://localhost:5500` | Origins allowed to call the API from a separately served dashboard. |
| `FRONTEND_PATH` | `frontend/` | Dashboard files served at `/app`. |
| `LOG_FORMAT` | `text` | `json` for one JSON object per line (ids, counts, timings; never document text). |
| `LOG_LEVEL` | `INFO` | Application log level. |
| `OLLAMA_NUM_CTX` | `2048` | Context window for Ollama chat requests; small keeps more of the model on the GPU. |
| `OLLAMA_KEEP_ALIVE` | `30m` | How long Ollama keeps the model loaded between requests. |
| `LLM_CLAIM_EXTRACTION` | `true` | Let LLM analysis runs extract statements without numbers. |
| `UNSUPPORTED_CLAIM_CHECK` | `true` | Check capability/performance claims for supporting evidence in LLM runs. |
| `RUN_EXECUTION` | `inline` | `worker` to execute runs in `consistency-radar worker` processes. |
| `NOTIFY_WEBHOOK_URL` | unset | Incoming webhook (Slack-compatible `{"text": ...}`) called when a run finds new findings. |
| `NOTIFY_MIN_SEVERITY` | `HIGH` | Lowest severity that triggers a notification. |
| `NOTIFY_INCLUDE_TEXT` | `false` | Include claim text in notifications (otherwise only counts, project name, and a link). |
| `PUBLIC_BASE_URL` | `http://127.0.0.1:8000` | Base URL for dashboard links in notifications. |

List endpoints for documents, claims, and findings accept optional `limit`
(1–1000) and `offset` query parameters.

Measure pipeline performance on generated document sets with
`python evaluation/scripts/run_scale_test.py --sizes 500 1500 3000`.

Dashboard-ready counts are available from
`GET /api/projects/{project_id}/findings/summary`, grouped by severity and
status.

Original uploads are stored locally under `SOURCE_STORAGE_PATH` (default:
`storage/`) and can be downloaded through the source `download_url`. Findings
include source and document identifiers plus the same download URL, preserving
the chain from a comparison back to the original evidence file.

Run the tests with:

```bash
pytest
```

Run the contradiction benchmark (36 labelled cases across direct, paraphrase,
unit, version, drift, compliance, and false-positive categories):

```bash
python evaluation/scripts/run_benchmark.py
python evaluation/scripts/run_benchmark.py --provider ollama --output evaluation/benchmarks/ollama.json
python evaluation/scripts/run_benchmark.py --dataset evaluation/datasets/contradictions_holdout.json
```

CI (`.github/workflows/ci.yml`) runs the tests on Python 3.11 and 3.12, checks
that the dashboard script parses, and fails if either benchmark drops below
F1 0.80 or reports any false positive (`--min-f1`, `--max-fpr`).

`contradictions_holdout.json` was written after the deterministic rules were
designed and must not be used to tune them; it checks that benchmark gains
generalise.

It reports precision, recall, F1, false-positive rate, per-category results,
claim extraction coverage, and latency. Saved baselines live in
`evaluation/benchmarks/`.

The API also serves the dependency-free dashboard: start the API and open
`http://127.0.0.1:8000/app/`. Interactive API documentation is at
`http://127.0.0.1:8000/docs`. A `?project=<id>` link opens a project directly,
and the dashboard reopens the last project you used.

For frontend development the dashboard can still be served separately
(`python -m http.server 5500 --directory frontend`, then
`http://127.0.0.1:5500`); `CORS_ORIGINS` (comma-separated) controls which
separate origins may call the API.

### Docker

```bash
docker compose up --build
```

This builds `docker/Dockerfile` and serves the dashboard at
`http://localhost:8000/app/`. The SQLite database and original uploads live in
the `radar-data` volume (`/data` in the container); back it up with
`docker run --rm -v consistencyradar_radar-data:/data -v "$PWD":/backup alpine
tar czf /backup/radar-data.tgz -C /data .`. Set `OLLAMA_BASE_URL`,
`EMBEDDING_PROVIDER`, and the other variables above in your shell or a `.env`
file. The port is bound to `127.0.0.1` only; expose it on the network
deliberately, and set `API_TOKEN` when you do.

### User accounts and project roles

Set `AUTH_MODE=users` for personal accounts. Create the first administrator
with `consistency-radar create-user admin --admin` (it prompts for the
password, or reads it from the variable named by `--password-env`); the
database is the one `DATABASE_URL` points to. Users sign in from the dashboard
(`POST /api/auth/login`, HttpOnly session cookie; API clients send the returned
token as `Authorization: Bearer`). Passwords are hashed with scrypt and only a
hash of each session token is stored; sessions last 12 hours.

Each project has members with a role: **viewer** (read), **editor** (upload,
analyse, rules, review), or **owner** (settings, deletion, members; at least
one per project). The creator of a project is its owner. People who are not
members get 404 for a project, so its existence is not revealed.
Administrators see every project and manage users (`GET/POST /api/users`).
Members are managed with `GET/PUT /api/projects/{id}/members` and
`DELETE /api/projects/{id}/members/{user_id}`, or in the dashboard.
`AUTH_MODE` defaults to `token` when `API_TOKEN` is set, otherwise `none`.

### Access token

Set `API_TOKEN` to require a shared token for every `/api/*` route and
`/health/ollama`. API clients send `Authorization: Bearer <token>`; the
dashboard asks for the token once and exchanges it (`POST /api/session`) for
an HttpOnly, SameSite=Strict session cookie that holds an HMAC of the token,
not the token itself. Set `SESSION_COOKIE_SECURE=true` when serving over
HTTPS. `/`, `/health`, `/docs`, and the dashboard files stay public. This is a
single shared secret, not per-user accounts.
