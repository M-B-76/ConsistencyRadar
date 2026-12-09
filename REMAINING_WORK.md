# Consistency Radar — Remaining Work

This document records what is built and what is still needed, measured
against the project vision in `Consistency_Radar.md`. Item numbers are kept
stable across revisions.

## Current status

The MVP "Definition of Done" (spec §22) is met and measured, most of Phase 2
is built, and parts of Phase 3 exist. What works today:

- **Ingestion:** TXT, Markdown, PDF, DOCX, HTML, CSV/TSV/XLSX, JSON, YAML,
  TOML, `.env`, INI/CFG, OpenAPI/Swagger, and Python/JavaScript/TypeScript
  source code, with page and section provenance. Re-uploads become versions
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
  Compose, Alembic migrations, optional shared-token authentication, project
  and source deletion, per-project permission for external LLM providers,
  structured logs without document content, database and Ollama health checks.

### Measured quality

| | Accuracy | Recall | False-positive rate |
|---|---|---|---|
| Rules only, main set (36) | 83% | 73% | 0% |
| Rules only, held-out (16) | 88% | 78% | 0% |
| Rules + qwen2.5:7b, main set | 94% | 100% | 14% (2 of 14 traps) |
| Rules + qwen2.5:7b, held-out | 100% | 100% | 0% |

Latency with the LLM: about 12 s per case on the LAN host (GPU/CPU split).

On two real long-form documents the LLM path finds the real contradictions
(4 office days vs. 3 remote days; EU-only storage vs. replicas in Singapore and
Virginia) at 0.95 confidence, but also flags many consistent sentence pairs at
MEDIUM severity and made one factual error ("Amsterdam is outside the EU").
Grouping reduces this to one issue per document, but precision on long prose
is the main open quality problem.

## Status by item

| # | Item | Status |
|---|---|---|
| 1 | Large-file observability | Done |
| 2 | Large-document performance | Mostly done |
| 3 | Evaluation | Mostly done |
| 4 | Richer claim structure | Mostly done |
| 5 | Claim normalization | Mostly done |
| 6 | Unsupported-claim detection | Built, not yet measured on the LLM host |
| 7 | Outdated-information detection | Done (file versions and document dates) |
| 8 | Compliance rules | Done |
| 9 | Recommendations | Done (rule-based) |
| 10 | DOCX / HTML (and spreadsheets) | Done |
| 11 | Source-code and configuration ingestion | Mostly done (no Git history) |
| 12 | Documentation-versus-code analysis | Partly done (via code facts and the LLM) |
| 13 | Alembic migrations | Done |
| 14 | PostgreSQL | Partly done (DDL checked, never run on a server) |
| 15 | Dedicated vector store | Not started |
| 16 | Durable worker system | Done (database-backed queue, workers, retries, cancellation) |
| 17 | Analysis history | Done |
| 18 | Authentication and authorization | Done (accounts and project roles; no SSO) |
| 19 | Sensitive-document protection | Mostly done |
| 20 | Ollama host security | Done (firewall guide, proxy key `OLLAMA_API_KEY`) |
| 21 | Deployment | Done (Docker build not yet run) |
| 22 | CI/CD | Done |
| 23 | Monitoring | Done (logs, health checks, Prometheus metrics; alert rules not included) |
| 24 | Continuous monitoring | Mostly done (`sync --watch`, CI check, pre-commit hook) |
| 25 | CI / pull-request integration | Done (CLI) |
| 26 | Notifications | Done (webhook) |
| 27 | Reports and exports | Done |
| 28 | Feedback and false-positive tracking | Done |

## Remaining work in detail

### LLM precision on long prose (highest priority)

Needs the LLM host to measure. Ideas, each to be kept only if the benchmark
does not lose recall:

- Tell the comparison prompt that statements scoped to different
  environments, products, tiers, or regions are unrelated (one of the two
  remaining benchmark false positives).
- Require the model to name the two conflicting values; drop answers that
  cannot.
- Skip document-summary sentences ("This means that the handbook
  simultaneously establishes…") that restate other sentences.
- A minimum confidence for `potential_inconsistency` (risky: OAuth vs. JWT
  was found at 0.70).
- Turn the two real documents into labelled pair-level evaluation cases.

### 2. Large-document performance

- Parallel or batched LLM requests (sequential today; the host has one GPU).
- Deterministic comparison is quadratic within a dimension group.

### 3. Evaluation

- Claim extraction accuracy against labelled expected claims.
- Candidate retrieval precision and recall; evidence-link accuracy.
- Real-document cases (see above).

### 4–5. Claims and normalization

- Numbers separated from their noun by modifiers ("5 failed login attempts");
  the LLM path catches these, the rules do not.
- Time ranges, effective dates, and date normalization (XLSX dates appear as
  serial numbers).
- Entity synonyms for the rules ("user data" vs. "customer records"); the LLM
  path handles these.

### 6. Unsupported claims

Built (evidence check phase in LLM runs) and tested with a scripted model;
measure it on real documents with the LLM host, and extend the selection of
checkable claims beyond the keyword list if needed.

### 7. Outdated information

Inferring that one document is outdated relative to a *different*, newer
document (by dates or version numbers inside the documents).

### 11–12. Code

Git history (which commit changed a value), dependency manifests
(`requirements.txt`, `package.json` dependency versions vs. documented
versions), and more frameworks (Django, Spring, Go).

### 14. PostgreSQL

Run the test suite against a PostgreSQL server (e.g. a CI service container)
and check timezone handling (aware datetimes, `TIMESTAMP WITHOUT TIME ZONE`).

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

Run `docker compose up --build` once and add the image build to CI.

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

1. With the LLM host: measure and reduce false positives on long prose, and
   turn the two real documents into labelled evaluation cases.
2. Measure unsupported-claim detection on real documents (item 6).
3. Push, and check the new PostgreSQL and Docker CI jobs.
