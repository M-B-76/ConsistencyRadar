# Consistency Radar — Remaining Work

This document records what is built and what is still needed, measured
against the project vision in `Consistency_Radar.md`. Item numbers are kept
stable across revisions.

## Current status

The MVP "Definition of Done" (spec §22) is met, and most Phase 2 features
exist. What works today:

- **Ingestion:** TXT, Markdown, PDF, DOCX, and HTML with page and section
  provenance; re-uploads become versions with a claim-level "what changed".
- **Claims:** normalized values (units, bounds, versions, spelled-out numbers,
  thousands separators) stored next to the original text.
- **Analysis:** deterministic contradictions, explicit compliance rules, and
  hybrid LLM comparison (Ollama/Azure) with cached decisions; background runs
  with progress, timeouts, one active run per project, and restart recovery.
- **Review:** findings grouped into issues with value breakdowns,
  recommendations, bulk status, an in-app evidence viewer, and automatic
  resolution when a source version replaces the evidence.
- **Outputs:** HTML (print to PDF), Markdown, CSV, and JSON reports; a
  `consistency-radar check` CLI for CI and pull requests.
- **Quality:** 36-case benchmark plus a 16-case held-out set (deterministic:
  83% / 88% accuracy, 0 false positives), a scale test, precision tracked from
  reviewer decisions, CI with benchmark quality gates.
- **Operations:** dashboard served by the API, Docker and Compose, Alembic
  migrations, optional shared-token authentication, `/health/ollama`.

## Blocked on access to the LLM host

These need the Ollama machine (or another LLM provider) and cannot be
finished or measured without it:

- Run and record the Ollama/Qwen benchmark baseline
  (`run_benchmark.py --provider ollama`), including real latency.
- Evaluate real long-form documents. The two handbook/report documents in the
  local database contain contradictions that need reasoning (4 office days
  vs. 3 remote days per week; EU-only storage vs. replicas in Singapore and
  Virginia) — no numeric rule can catch them. Add them to the benchmark once
  the LLM path can be measured.
- **6. Unsupported-claim detection** — deciding that evidence is missing needs
  semantic search plus judgement.
- **12. Documentation-versus-code analysis** — depends on 11 and on semantic
  comparison of descriptions with code.
- Real embedding quality (`nomic-embed-text`) for candidate retrieval.

## Status by item

| # | Item | Status |
|---|---|---|
| 1 | Large-file observability | Done |
| 2 | Large-document performance | Mostly done |
| 3 | Evaluation | Partly done |
| 4 | Richer claim structure | Mostly done |
| 5 | Claim normalization | Mostly done |
| 6 | Unsupported-claim detection | Blocked (LLM) |
| 7 | Outdated-information detection | Done for re-uploaded versions |
| 8 | Compliance rules | Done |
| 9 | Recommendations | Done (rule-based) |
| 10 | DOCX / HTML | Done |
| 11 | Source-code and configuration ingestion | Not started |
| 12 | Documentation-versus-code analysis | Not started (needs 11, LLM) |
| 13 | Alembic migrations | Done |
| 14 | PostgreSQL | Partly done (DDL checked, never run on a server) |
| 15 | Dedicated vector store | Not started |
| 16 | Durable worker system | Not started |
| 17 | Analysis history | Partly done |
| 18 | Authentication and authorization | Partly done (shared token) |
| 19 | Sensitive-document protection | Partly done |
| 20 | Ollama host security | Partly done |
| 21 | Deployment | Done (Docker build not yet run) |
| 22 | CI/CD | Done |
| 23 | Monitoring | Partly done |
| 24 | Continuous monitoring | Not started |
| 25 | CI / pull-request integration | Done (CLI) |
| 26 | Notifications | Not started |
| 27 | Reports and exports | Done |
| 28 | Feedback and false-positive tracking | Done |

## Remaining work in detail

### 2. Large-document performance

- Parallel or batched LLM comparison requests (currently sequential).
- Deterministic comparison is still quadratic within a dimension group
  (~3 s for 3,000 claims with few distinct attributes).
- Pagination for sources (no source list endpoint).

### 3. Evaluation

- The Ollama baseline (blocked, see above).
- Claim extraction accuracy against labelled expected claims (only coverage
  is measured today).
- Candidate retrieval precision and recall; evidence-link accuracy.
- More cases taken from real documents rather than single sentences.

### 4–5. Claims and normalization

- Numbers separated from their noun by modifiers ("5 failed login attempts");
  this is the only miss on the held-out set.
- Non-numeric values ("uses PostgreSQL", `DATABASE_ENGINE=mysql`, "OAuth2").
- Time ranges, effective dates, and date normalization.
- Entity synonyms ("user data" vs. "customer records").
- Attribute matching for long prose sentences (key-term sets get large).

### 7. Outdated information

Done for versions of the same file. Still missing: inferring that one
document is outdated relative to a *different*, newer document (by date or
version metadata inside the documents).

### 11. Source-code and configuration ingestion

Git repositories, source directories, configuration files (YAML, JSON, TOML,
`.env`), API specifications (OpenAPI), and dependency manifests. The parser
interface and `KEY = value` claim extraction are a starting point.

### 14. PostgreSQL

Run the test suite against a PostgreSQL server (e.g. a CI service container).
Check timezone handling: timestamps are timezone-aware in code but stored in
`TIMESTAMP WITHOUT TIME ZONE` columns.

### 15. Vector store

Retrieval is in-process numpy over embeddings stored as JSON. Consider Qdrant
or `pgvector` once projects exceed tens of thousands of claims.

### 16. Durable workers

Runs use FastAPI background tasks in a single process; restart recovery marks
interrupted runs failed and cached LLM decisions make a re-run cheap. A queue
(RQ, Dramatiq, Celery) is needed for multiple workers, retries, and
cancellation.

### 17. Analysis history

Runs, versions, and resolution notes are stored. Missing: which run created
or resolved each finding, and comparing results between runs.

### 18–20. Security

- Per-user accounts and project-level permissions (today: one shared token).
- Configurable retention and deletion of projects and sources (no delete API).
- Encryption at rest for stored originals.
- An explicit setting that forbids external LLM providers for a project.
- Authentication in front of the Ollama host (proxy) and firewall guidance.

### 21. Deployment

Run `docker compose up --build` once (Docker was not running when the files
were written) and add the image build to CI.

### 23. Monitoring

Structured logs, request and analysis metrics, alerts on repeated failures.

### 24–26. Later phases

- **24. Continuous monitoring:** watch a folder or repository and re-analyze
  only affected claims (versioning and cached decisions make this feasible).
- **26. Notifications:** email or Slack for new critical findings.

## Recommended next milestone

1. With the LLM host: record the Ollama benchmark and analyze the two real
   long-form documents; add them as benchmark cases.
2. Configuration and OpenAPI ingestion (item 11) — deterministic and a
   natural fit for the existing `KEY = value` and rule machinery.
3. Run PostgreSQL and the Docker build in CI.
4. Fix the "5 failed login attempts" extraction gap.
