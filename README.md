# Consistency Radar

[![CI](https://github.com/M-B-76/ConsistencyRadar/actions/workflows/ci.yml/badge.svg)](https://github.com/M-B-76/ConsistencyRadar/actions/workflows/ci.yml)
![Python 3.11+](https://img.shields.io/badge/python-3.11%2B-blue)
[![License: MIT](https://img.shields.io/badge/license-MIT-green)](LICENSE)

Evidence-based consistency, compliance, and knowledge-drift detection across
documents, policies, requirements, configuration, and source code.

Consistency Radar reads a collection of sources, extracts the checkable
claims they make, and reports where they contradict each other, break an
explicit rule, rely on outdated information, or make capability claims that
nothing backs up. Every finding points at the exact sentences involved, so a
reviewer can confirm or dismiss it in seconds.

> Evidence over confidence: a finding without exact evidence is not reported.

## Quick start

```bash
python -m pip install -e ".[dev]"
uvicorn app.main:app --app-dir backend --reload
```

Open the dashboard at <http://127.0.0.1:8000/app/>, create a project, upload
documents, and run an analysis. Interactive API documentation is at
<http://127.0.0.1:8000/docs>.

With Docker: `docker compose up --build` (dashboard at
<http://localhost:8000/app/>). See [docs/operations.md](docs/operations.md) for
deployment, the LLM host, authentication, and backups.

For LLM analysis, point the API at an [Ollama](https://ollama.com) host with
`qwen2.5:7b` and `nomic-embed-text` installed:

```bash
export OLLAMA_BASE_URL=http://<ollama-host>:11434
export EMBEDDING_PROVIDER=ollama
```

and choose "Qwen via Ollama" in the dashboard. Without an LLM, the rule-based
engine runs entirely offline.

Try it without the dashboard:

```bash
mkdir demo
echo "User data is retained for 30 days." > demo/privacy.md
echo "User data is retained for 90 days." > demo/retention.md
echo "Passwords must be at least 12 characters." > demo/rules.txt
echo "PASSWORD_MIN_LENGTH = 8" > demo/settings.py
consistency-radar check demo/privacy.md demo/retention.md demo/settings.py --rules demo/rules.txt
```

```text
2 finding(s) at or above HIGH.
Checked 3 file(s): 2 issue(s), 2 finding(s).

[HIGH] User data is retained for …
  '30 days', 1 claim(s):
    - privacy.md: User data is retained for 30 days.
  '90 days', 1 claim(s):
    - retention.md: User data is retained for 90 days.
  -> Sources disagree without a clear majority. Select an authoritative source and align the others.

[HIGH] Passwords must be at least …
  at least '12 characters' (rule), 1 claim(s):
    - compliance-rules.txt: Passwords must be at least 12 characters.
  at least '8', 1 claim(s):
    - settings.py: PASSWORD_MIN_LENGTH = 8
  -> Bring the non-compliant sources into line with the rule, or record an approved compliance exception.
```

"60 minutes" and "1 hour", or "30 days" and "at most 90 days", are not
reported: values are compared after unit conversion and against their bounds.

## What it checks

| Check | How |
|---|---|
| **Contradictions** | Rules compare normalized values (units, bounds, versions, dates); an LLM judges what rules cannot (paraphrases, statements without numbers) |
| **Compliance rules** | Plain-language rules ("Passwords must be at least 12 characters") checked against every claim, directionally (stricter documents comply) |
| **Outdated information** | New versions of a file retire findings based on the old text; conflicts between dated documents name the older one |
| **Unsupported claims** | Capability, performance, and certification claims are checked against excerpts of the other documents |
| **Documentation vs code** | Constants, API routes, request fields, and dependency versions extracted from code, manifests, and OpenAPI specs |

## Sources

| Kind | Formats | What becomes a claim |
|---|---|---|
| Documents | TXT, Markdown, PDF, DOCX, HTML | Sentences with values; with an LLM, any checkable statement |
| Spreadsheets | CSV, TSV, XLSX | `Invoices Retention = 7 years` (row label, column header, cell) |
| Configuration | JSON, YAML, TOML, `.env`, INI/CFG | `auth.password.minLength = 8` (secrets redacted) |
| API specifications | OpenAPI / Swagger | `POST /users required fields = email, username` |
| Code | Python, JavaScript, TypeScript | Constants, routes, Pydantic model fields and constraints |
| Manifests | `requirements*.txt`, `package.json`, `pyproject.toml` | `dependency fastapi = >=0.115`, `runtime node = >=20` |

Page numbers and section headings are kept as provenance. Re-uploading a file
creates a new version with a claim-level "what changed". Scanned PDFs without a
text layer are rejected with an explanation (no OCR).

## Reviewing findings

- **Issues** group findings that share claims and show how many sources state
  each value, so the one outdated document stands out.
- Each finding and issue has a **recommendation**, a **severity**, a
  **confidence**, and a **status** (needs review, confirmed, dismissed,
  resolved); confirmations and dismissals feed precision statistics
  (`/api/projects/{id}/quality`).
- **View in context** opens the source text with the claim highlighted.
- **Reports** in HTML (print to PDF), Markdown, CSV, and JSON.

## Automation

```bash
# CI / pull requests: fail when a HIGH finding appears (offline, rules only)
consistency-radar check docs/ src/ --rules compliance-rules.txt --fail-on HIGH

# Keep a server project in step with a folder, re-analysing on change
consistency-radar sync docs/ --server http://127.0.0.1:8000 --project "Docs" --create --analyze ollama --watch 300

# Execute queued analysis runs outside the API (RUN_EXECUTION=worker)
consistency-radar worker

# Create a user account (AUTH_MODE=users)
consistency-radar create-user admin --admin
```

As a [pre-commit](https://pre-commit.com) hook in another repository:

```yaml
- repo: https://github.com/M-B-76/ConsistencyRadar
  rev: main
  hooks:
    - id: consistency-radar
      args: [docs/, README.md, --rules, compliance-rules.txt, --fail-on, HIGH]
```

Webhook notifications (Slack-compatible) can announce new important findings.

## Quality

| | Accuracy | Recall | False positives |
|---|---|---|---|
| Rules only, 36-case benchmark | 83% | 73% | 0% |
| Rules + qwen2.5:7b, 36-case benchmark | 97% | 100% | 7% |
| Rules + qwen2.5:7b, 16-case held-out set | 100% | 100% | 0% |

On long, multi-document sets the LLM finds all 9 labelled conflicts at 50%
pair-level precision (about one false alarm per real conflict found).
See [docs/evaluation.md](docs/evaluation.md) for datasets, methods, and
current results.

## Status and limitations

Consistency Radar is a working prototype: the
pipeline, dashboard, API, CLI, and deployment are complete and tested (234
tests, CI on Python 3.11 and 3.12, PostgreSQL, and Docker). Known limits:

- **LLM false alarms on long prose.** With a 7B local model, about half of the
  LLM findings on long documents are not real conflicts; review them as
  leads. Rule-based findings have had no false positives on the benchmarks.
- **Speed.** About 10 s per LLM comparison on a modest GPU; a long document
  takes several minutes. The rule-based check takes seconds.
- **No OCR** for scanned PDFs; code analysis covers Python and
  JavaScript/TypeScript constants, routes, and models, not program logic.
- **Single-node.** Embeddings are searched in-process; very large projects
  (tens of thousands of claims) would need a vector store.

See [REMAINING_WORK.md](REMAINING_WORK.md) for the roadmap.

## Configuration

| Variable | Default | Purpose |
|---|---|---|
| `DATABASE_URL` | `sqlite:///./consistency_radar.db` | Database; PostgreSQL via `postgresql+psycopg://...` and the `postgres` extra. |
| `SOURCE_STORAGE_PATH` | `storage` | Where original uploads are stored. |
| `EMBEDDING_PROVIDER` | `hash` | `ollama` for semantic embeddings (`nomic-embed-text`); `hash` is offline. |
| `OLLAMA_BASE_URL` | `http://127.0.0.1:11434` | Ollama host for chat and embeddings. |
| `OLLAMA_CHAT_MODEL` | `qwen2.5:7b` | Chat model for comparison, extraction, and evidence checks. |
| `OLLAMA_EMBEDDING_MODEL` | `nomic-embed-text` | Embedding model. |
| `OLLAMA_NUM_CTX` | `2048` | Context window; small keeps more of the model on the GPU. |
| `OLLAMA_KEEP_ALIVE` | `30m` | How long Ollama keeps the model loaded. |
| `OLLAMA_CHAT_TIMEOUT` | `300` | Seconds per chat request (a timed-out request is retried once). |
| `OLLAMA_EMBEDDING_TIMEOUT` | `180` | Seconds per embedding request. |
| `OLLAMA_API_KEY` | unset | Bearer key for an authenticating proxy in front of Ollama. |
| `OLLAMA_EMBEDDING_BATCH_SIZE` | `32` | Texts per embedding request. |
| `AZURE_OPENAI_ENDPOINT`, `AZURE_OPENAI_API_KEY`, `AZURE_OPENAI_DEPLOYMENT` | unset | Azure OpenAI provider (external: needs per-project permission). |
| `AZURE_OPENAI_TIMEOUT` | `60` | Seconds per Azure request. |
| `LLM_CLAIM_EXTRACTION` | `true` | LLM runs extract statements without numbers. |
| `UNSUPPORTED_CLAIM_CHECK` | `true` | LLM runs check capability claims for evidence. |
| `CLAIM_SIMILARITY_THRESHOLD` | `0.35` | Minimum embedding similarity for an LLM candidate pair. |
| `CLAIM_NEIGHBORS` | `0` | Pair each claim only with its k most similar claims (0: no limit). |
| `ANALYSIS_MAX_PAIRS` | `500` | Maximum LLM candidate pairs per run. |
| `ANALYSIS_TIMEOUT_SECONDS` | `1800` | Time budget per run; completed comparisons are kept. |
| `RUN_EXECUTION` | `inline` | `worker` to execute runs in `consistency-radar worker` processes. |
| `AUTH_MODE` | `none` / `token` | `users` for accounts and project roles; `token` for one shared `API_TOKEN`. |
| `API_TOKEN` | unset | Shared token (token mode). |
| `SESSION_COOKIE_SECURE` | `false` | Mark session cookies Secure (set behind HTTPS). |
| `CORS_ORIGINS` | `http://127.0.0.1:5500,http://localhost:5500` | Origins allowed for a separately served dashboard. |
| `FRONTEND_PATH` | `frontend/` | Dashboard files served at `/app`. |
| `NOTIFY_WEBHOOK_URL` | unset | Webhook called when a run finds new important findings. |
| `NOTIFY_MIN_SEVERITY` | `HIGH` | Lowest severity that triggers a notification. |
| `NOTIFY_INCLUDE_TEXT` | `false` | Include claim text in notifications. |
| `PUBLIC_BASE_URL` | `http://127.0.0.1:8000` | Base URL for links in notifications. |
| `LOG_FORMAT` | `text` | `json` for one JSON object per line (never document text). |
| `LOG_LEVEL` | `INFO` | Log level. |

## Development

```bash
pytest                                            # tests
python evaluation/scripts/run_benchmark.py        # rule-based benchmark
alembic revision --autogenerate -m "change"       # after changing a model
```

```text
backend/app/
  api/          HTTP routes, accounts and authorization
  core/         database, auth middleware, logging, metrics
  models/       SQLAlchemy entities and API schemas
  migrations/   Alembic revisions (applied at startup)
  services/
    parsing/    documents, spreadsheets, config, OpenAPI, code, manifests, dates
    claims/     rule-based and LLM claim extraction
    analysis/   comparator, candidate retrieval, LLM comparison, evidence check, runner
    rules/      compliance rules
    findings/   grouping, recommendations, quality
    ingestion/  the service facade used by the API, CLI, and workers
    ...         embeddings, llm, reports, storage, deletion, versioning, notifications
  cli.py        consistency-radar check | sync | worker | create-user
  sync.py       folder synchronisation client
frontend/       dependency-free dashboard
evaluation/     datasets, benchmark scripts, recorded results
docs/           architecture, operations, evaluation
```

See [docs/architecture.md](docs/architecture.md) for how the pipeline works
and [REMAINING_WORK.md](REMAINING_WORK.md) for open items. The original
project specification is [Consistency_Radar.md](Consistency_Radar.md).

## License

[MIT](LICENSE)
