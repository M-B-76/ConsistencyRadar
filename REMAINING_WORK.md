# Consistency Radar — Remaining Work

This document records what is built and what is still needed, measured
against the project vision in `Consistency_Radar.md`. Item numbers are kept
stable across revisions.

## Current status

The MVP "Definition of Done" (spec §22) is met and measured, most of Phase 2
is built, and parts of Phase 3 exist. What works today:

- **Ingestion:** TXT, Markdown, PDF, DOCX, HTML, CSV/TSV/XLSX, JSON, YAML,
  TOML, `.env`, INI/CFG, OpenAPI/Swagger, dependency manifests, and
  Python/JavaScript/TypeScript source code, with page and section provenance
  and document dates. Re-uploads become versions
  with a claim-level "what changed"; files without text (scanned PDFs) are
  rejected with an explanation; secrets in configuration are redacted.
- **Claims:** rule-based extraction with normalized values (units, bounds,
  versions, spelled-out numbers, units named in keys), plus LLM extraction of
  statements without numbers (the model selects source sentences by number,
  so evidence is always exact text).
- **Analysis:** deterministic contradictions, explicit compliance rules, and
  hybrid LLM comparison (rules decide what they can; the model judges the
  rest) with cached decisions; background runs with progress, timeouts, one
  active run per project, restart recovery, and per-run history.
- **Review:** findings grouped into issues with value breakdowns,
  recommendations, bulk status, an in-app evidence viewer, and automatic
  resolution when a new source version replaces the evidence.
- **Outputs and automation:** HTML (print to PDF), Markdown, CSV, and JSON
  reports; `consistency-radar check` for CI and pull requests;
  `consistency-radar sync --watch` to keep a project in step with a folder.
- **Quality:** 36-case benchmark and 16-case held-out set, deterministic and
  LLM baselines recorded (see below), a scale test, precision tracked from
  reviewer decisions, CI with benchmark quality gates.
- **Operations and security:** dashboard served by the API, Docker and
  Compose, Alembic migrations, user accounts with project roles (or a shared
  token), worker processes with cancellation, project and source deletion,
  per-project permission for external LLM providers, structured logs and
  Prometheus metrics without document content, health checks, webhook
  notifications, and an authenticating-proxy option for the Ollama host.

### Measured quality

| | Accuracy | Recall | False-positive rate |
|---|---|---|---|
| Rules only, main set (36) | 83% | 73% | 0% |
| Rules only, held-out (16) | 88% | 78% | 0% |
| Rules + qwen2.5:7b, main set | 97% | 100% | 7% (1 of 14 traps) |
| Rules + qwen2.5:7b, held-out | 100% | 100% | 0% |

Latency with the LLM: about 12 s per case on the LAN host (GPU/CPU split).

Long documents (5 cases, 2 of them real documents, 20 labelled conflicts):
18 of 20 conflicts found at 50% pair-level precision, 48 findings in total;
unsupported claims 3 of 4 found. Precision on long prose remains the main
open quality problem (see docs/evaluation.md).

## Status by item

| # | Item | Status |
|---|---|---|
| 1 | Large-file observability | Done |
| 2 | Large-document performance | Mostly done |
| 3 | Evaluation | Done (short, held-out, and long-document sets) |
| 4 | Richer claim structure | Mostly done |
| 5 | Claim normalization | Mostly done |
| 6 | Unsupported-claim detection | Done (3 of 4 found on long documents) |
| 7 | Outdated-information detection | Done (file versions and document dates) |
| 8 | Compliance rules | Done |
| 9 | Recommendations | Done (rule-based) |
| 10 | DOCX / HTML (and spreadsheets) | Done |
| 11 | Source-code and configuration ingestion | Mostly done (no Git history) |
| 12 | Documentation-versus-code analysis | Partly done (via code facts and the LLM) |
| 13 | Alembic migrations | Done |
| 14 | PostgreSQL | Done (full test suite passes against PostgreSQL 16 in CI) |
| 15 | Dedicated vector store | Not started |
| 16 | Durable worker system | Done (database-backed queue, workers, retries, cancellation) |
| 17 | Analysis history | Done |
| 18 | Authentication and authorization | Done (accounts and project roles; no SSO) |
| 19 | Sensitive-document protection | Mostly done |
| 20 | Ollama host security | Done (firewall guide, proxy key `OLLAMA_API_KEY`) |
| 21 | Deployment | Done (image built, started, and health-checked in CI) |
| 22 | CI/CD | Done |
| 23 | Monitoring | Done (logs, health checks, Prometheus metrics; alert rules not included) |
| 24 | Continuous monitoring | Mostly done (`sync --watch`, CI check, pre-commit hook) |
| 25 | CI / pull-request integration | Done (CLI) |
| 26 | Notifications | Done (webhook) |
| 27 | Reports and exports | Done |
| 28 | Feedback and false-positive tracking | Done |

## Remaining work in detail

### LLM precision on long prose (highest priority)

Measured: 50% pair-level precision at 90% recall on long documents. Done so
far: the rules veto, a prompt that must name the conflict, skipping summary
sentences and different-environment pairs, and dropping verdicts the model's
own explanation denies. Remaining false alarms are complementary conditions,
different metrics about one system, and restated sentences. Options:

- A second "verify" pass on findings before they are shown (doubles the cost
  of flagged pairs only).
- A larger model on a host that holds it entirely on the GPU.
- Group restated sentences of one document before comparison.

### 2. Large-document performance

- Parallel or batched LLM requests (sequential today; the host has one GPU).
- Deterministic comparison is quadratic within a dimension group.

### 3. Evaluation

Done: short and held-out sets with CI gates, long-document pair-level
evaluation with real documents. Possible additions: claim extraction accuracy
against labelled claims, and candidate retrieval recall.

### 4–5. Claims and normalization

- Numbers separated from their noun by modifiers ("5 failed login attempts");
  the LLM path catches these, the rules do not.
- Time ranges (dates, deadlines, and XLSX date cells are normalized).
- Entity synonyms for the rules ("user data" vs. "customer records"); the LLM
  path handles these.

### 6. Unsupported claims

Measured on long documents: 3 of 4 labelled unsupported claims found, 3 false
flags. The selection of checkable claims is a keyword list.

### 7. Outdated information

Done: file versions, and document dates (stated "Last updated" lines or
DOCX/PDF metadata) name the older of two conflicting documents. Version
numbers inside documents are not yet used for this.

### 11–12. Code

Git history (which commit changed a value) and more frameworks (Django,
Spring, Go). Dependency manifests are done.

### 14. PostgreSQL

Done: CI runs the full test suite against a PostgreSQL 16 service container.
Not yet exercised: a long-running production database (backups, connection
pooling settings).

### 15. Vector store

In-process numpy over JSON embeddings; consider Qdrant or `pgvector` beyond
tens of thousands of claims.

### 16. Durable workers

Done with a database-backed queue (`RUN_EXECUTION=worker`). A message broker
(Redis, RabbitMQ) would only matter at much larger scale.

### 18–20. Security

- Single sign-on (OIDC/SAML) and password reset; accounts and project roles exist.
- Encryption at rest for stored originals; configurable retention periods.
- Ollama host: firewall setup and an authenticating proxy (`OLLAMA_API_KEY`)
  are documented in docs/operations.md.

### 21. Deployment

Done: CI builds the Docker image, starts it, and checks `/health` and the
dashboard. Publishing the image to a registry is not set up.

### 23. Monitoring

Structured logs, health checks, and `/metrics` exist. Alert rules (e.g. on
`radar_analysis_runs{status="failed"}`) belong to the monitoring system.

### 24. Continuous monitoring

`sync --watch` polls a folder; `check` runs in CI and as a pre-commit hook.
Missing: repository webhooks, and re-analysing only the claims affected by a
change.

### 26. Notifications

Webhook notifications exist (Slack-compatible). Email delivery is not built.

## Recommended next milestone

1. Try a verify pass on LLM findings with the long-document evaluation
   (`python evaluation/scripts/run_long_eval.py`, about 40 minutes).
2. Optional depth: Git history for code, single sign-on, encryption at rest,
   a vector store for very large projects.
