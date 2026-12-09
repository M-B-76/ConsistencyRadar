# Architecture

Consistency Radar is a FastAPI application with a relational database, a
dependency-free dashboard, and optional LLM and embedding providers (Ollama on
the local network, or Azure OpenAI). The guiding principle is *hybrid
analysis*: deterministic logic decides everything it can, the LLM handles what
needs language understanding, and nothing is reported without exact evidence.

## Pipeline

```text
upload ─► parse ─► chunk ─► extract claims ─► embed ─► store
                                                         │
analysis run ◄───────────────────────────────────────────┘
  1. semantic_extraction   (LLM) select checkable sentences rules missed
  2. loading_claims        current versions only, rules excluded
  3. deterministic         compare normalized values of same-attribute claims
  4. compliance            check claims against the project's rules
  5. retrieval             (LLM) similar claim pairs the rules cannot decide
  6. semantic              (LLM) contradiction / potential / unrelated, cached
  7. evidence_check        (LLM) capability claims vs. other documents' excerpts
  8. saving_findings       retire findings of replaced versions, store new ones
```

Runs execute inline (a FastAPI background task) or in separate worker
processes (`RUN_EXECUTION=worker`). Progress, counts, and per-phase timings
are written to the run row at most once per second, which is also when
cancellation requests are noticed.

## Parsing (`services/parsing`)

Every parser returns text plus provenance: page offsets (PDF), section
offsets (headings in Markdown, HTML, DOCX), and the document date. Structured
sources are turned into `key = value` lines so one claim engine handles them
all:

| Source | Lines |
|---|---|
| Configuration | `auth.password.minLength = 8` |
| Spreadsheet | `Invoices Retention = 7 years` |
| OpenAPI | `POST /users required fields = email, username` |
| Code | `SESSION_TIMEOUT_SECONDS = 1800`, `schema NewUser field password min length = 8` |
| Manifest | `dependency fastapi = >=0.115,<1.0` |

Secrets are redacted from configuration text. Chunks are about 1,000
characters with 100 characters of overlap; claims are extracted from the whole
document and attached to the chunk that contains them, so overlaps never
duplicate a claim.

## Claims (`services/claims`)

The rule-based extractor keeps a sentence when it has a value: a quantity with
a unit, a version, a date, or a number with claim language ("must", "policy",
"supports"...). Each claim stores its original text and offsets plus a
normalized structure:

- **value kind and dimension**: `quantity` / `duration`, `data_size`,
  `temperature`, `count:user`...; `version` / `version:tls`; `date`; `text`
  (configuration values);
- **normalized value** in a base unit (seconds, bytes, °C, ISO dates);
- **bound**: `exact`, `min` ("at least", "from"), `max` ("at most", "by");
- **key terms**: stemmed content words describing the attribute.

With an LLM provider, the model receives each chunk as numbered sentences and
answers with sentence numbers. Claims are therefore always exact source
sentences: the model cannot paraphrase evidence into existence.

## Comparison (`services/analysis`)

- **Deterministic**: two claims are compared when their key terms match (or
  one is a more specific version of the other) and their dimensions are
  compatible; values are compared after unit normalization and against their
  bounds. Configuration keys must match exactly.
- **Rules veto**: pairs the rules can evaluate are never sent to the LLM, so
  "60 minutes" vs. "1 hour" is never second-guessed.
- **Candidate retrieval**: embedding similarity (numpy, blocked matrix
  products) proposes pairs; optionally only each claim's k nearest neighbours.
- **LLM comparison**: the model must name the conflicting values; a conflict it
  cannot name is not reported. Decisions are cached per claim pair and model.
- **Evidence check**: capability claims are compared with the most similar
  excerpts of the *other* documents; "supported" must cite an excerpt.

## Findings (`services/findings`)

Findings link two claims (or a rule and a claim). Findings sharing claims are
grouped into issues with a per-value breakdown and a majority hint.
Recommendations depend on the claim categories, bounds, rule involvement, and
document dates. Reviewer decisions feed per-detector precision.

## Data model

```text
Project ─┬─ Source (versions) ─ Document ─ Chunk ─ Claim
         ├─ Rule ─────────────────────────────────┘ (a claim in the rules source)
         ├─ Finding (claim A, claim B, run created/resolved)
         ├─ EvidenceCheck (claim, verdict, searched excerpts)
         ├─ PairComparison (cached LLM decisions)
         ├─ AnalysisRun (progress, timings, attempts, cancellation)
         └─ ProjectMember ─ User ─ UserSession
```

The schema is managed by Alembic; migrations run at startup. SQLite is the
default; PostgreSQL is supported through `DATABASE_URL`.

## Security model

- `AUTH_MODE=none`: local single-user use.
- `AUTH_MODE=token`: one shared `API_TOKEN` (Bearer header or HttpOnly cookie).
- `AUTH_MODE=users`: accounts with scrypt password hashes, hashed session
  tokens, per-project roles enforced by one router dependency, 404 for
  non-members.
- External LLM providers need per-project permission; logs and metrics never
  contain document text; notifications send text only when enabled.
