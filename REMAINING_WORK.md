# Consistency Radar — Remaining Work

This document records the work still needed beyond the current functional MVP.
The priorities are based on the project vision in `Consistency_Radar.md` and the
features currently implemented in the repository.

## Current status

The project currently provides an end-to-end local MVP:

- FastAPI backend and REST API.
- Browser dashboard.
- Project and source management.
- TXT, Markdown, and PDF ingestion.
- Provenance-preserving chunking and evidence offsets.
- SQLite persistence and local source storage.
- Deterministic embeddings and search.
- Ollama `nomic-embed-text` embeddings.
- Rule-based claim extraction.
- Semantic claim candidate retrieval.
- Deterministic contradiction comparison.
- Qwen2.5:7B analysis through Ollama.
- Structured LLM response validation.
- Evidence-linked findings with severity, confidence, and status.
- Background analysis runs with status tracking.
- Automated tests and a small deterministic benchmark.

## Priority 1 — Improve the current MVP

### 1. Make large-file analysis more observable — done

Runs report phase, progress counters, claim/pair counts, and per-phase and
per-LLM-request timings; uploads report chunk/claim counts and timings; the
dashboard shows run progress; Ollama/Azure timeouts, connection failures, and
missing models produce actionable errors; request and run timeouts are
configurable; only one run per project can be active, and runs interrupted by
a restart are recovered. `GET /health/ollama` checks the host and models.

### 2. Improve large-document performance — mostly done

Done: configurable pair limit, batched Ollama embeddings (with fallback for
older servers), vectorized candidate retrieval, grouped deterministic
comparison, throttled progress commits, cached LLM decisions per claim pair,
pagination for documents, claims, and findings, and a scale test
(`evaluation/scripts/run_scale_test.py`; ~5 s for 3,000 claims excluding model
time). Fixed: overlapping chunks used to store claims twice.

Remaining:

- **Group findings by attribute.** One drifting value conflicts with every
  agreeing claim, so a single real issue can produce dozens of findings
  (3,000 generated claims with 3% drift → ~3,700 findings). Findings should be
  clustered per attribute ("user data retention: 30 days ×14, 90 days ×1").
- Parallel or batched LLM comparison requests (currently sequential).
- Measure with real large documents and real Ollama latency.
- Deterministic comparison is still quadratic within a dimension group.
- Pagination for sources (no source list endpoint yet).

### 3. Strengthen evaluation — partly done

Done: 36-case benchmark across paraphrase, unrelated-similar-wording,
numerical, unit, temporal/version, requirement-vs-implementation, drift,
compliance, and false-positive categories; a 16-case held-out set; precision,
recall, F1, false-positive rate, per-category results, extraction coverage,
and latency; saved baselines in `evaluation/benchmarks/`.

Remaining:

- Run and record the Ollama/Qwen baseline.
- Claim extraction accuracy against labelled expected claims (currently only
  coverage is measured).
- Candidate retrieval precision and recall.
- Evidence-link accuracy.
- More cases from real documents rather than single sentences.

## Priority 2 — Complete the core product capabilities

### 4. Add richer claim structure — mostly done

Done: unit, normalized value, value kind, dimension, version identifiers,
bound (exact/min/max), key terms, category, and extraction confidence are
stored on each claim.

Remaining:

- Time ranges and effective dates ("since 2024", "until v3").
- Numbers separated from their noun by modifiers ("5 failed login attempts").
- Non-numeric values ("uses PostgreSQL", `DATABASE_ENGINE=mysql`, "OAuth2").
- Better attribute matching for long prose sentences, where key-term sets are
  large and rarely match (e.g. a short claim phrase instead of the whole
  sentence).

### 5. Add claim normalization — mostly done

Done: thousands separators, spelled-out numbers, unit conversion to base units
(durations, data sizes, °F/°C, percentages), version comparison, simple
stemming and verb synonyms (kept/stored → retain), original text preserved.

Remaining:

- Entity synonyms and abbreviations ("user data" vs "customer records").
- Dates and date ranges.

### 6. Add unsupported-claim detection

Identify claims for which the project cannot find sufficient supporting evidence.
Each result should include the claim, searched evidence scope, confidence, and
an explicit review status.

### 7. Add outdated-information detection

Compare source versions, timestamps, and claims to identify documentation that
may no longer match newer sources or implementations.

### 8. Add explicit compliance rules

Implement a rule model and rule-management workflow for requirements such as:

- Minimum password length.
- Required authentication method.
- Required dependency version.
- Data-retention limits.
- Configuration constraints.

Use deterministic rules where possible and reserve LLM reasoning for ambiguous
relationships.

### 9. Add recommendations to findings

Extend findings with an optional recommendation, such as:

- Review both sources.
- Select an authoritative source.
- Update the outdated document.
- Verify the implementation.
- Create a compliance exception.

## Priority 3 — Expand supported sources

### 10. Add additional document formats

- DOCX.
- HTML.
- Structured text formats where useful.

Preserve metadata such as page, section, heading, and table location whenever
the source format provides it.

### 11. Add source-code and configuration ingestion

- Git repositories.
- Local source directories.
- Configuration files.
- API specifications.
- Dependency manifests.

The ingestion interface should allow new connectors without redesigning the
analysis pipeline.

### 12. Add documentation-versus-code analysis

Compare claims from documentation with source-code, configuration, and API
specification evidence to detect implementation drift.

## Priority 4 — Improve persistence and architecture

### 13. Replace lightweight schema migration logic

Introduce Alembic migrations instead of relying on table creation and ad hoc
SQLite column migrations.

### 14. Add a production database option

Support PostgreSQL for deployments that need stronger concurrency, larger data
volumes, backups, and multi-user access.

### 15. Add a dedicated vector store option

Evaluate Qdrant or another vector database for larger collections. Keep the
current local approach available for development.

### 16. Add a production worker system

Replace or complement FastAPI background tasks with a durable worker system
such as Celery, RQ, Dramatiq, or an equivalent queue architecture.

The worker design should support retries, cancellation, job ownership, and
recovery after process restarts.

### 17. Add analysis history

Persist the relationship between projects, analysis runs, source versions, and
generated findings so users can compare results across runs.

## Priority 5 — Security and multi-user readiness

### 18. Add authentication and authorization

- User accounts or an equivalent identity mechanism.
- Project-level access control.
- Source and finding permissions.
- Secure API endpoints.

### 19. Protect sensitive documents

- Secure file storage.
- Configurable retention and deletion.
- Encryption where appropriate.
- API key protection.
- Logs that do not expose document contents.
- Explicit configuration for whether content may leave the local network.

### 20. Improve Ollama host security

- Restrict the Ollama service to the private network.
- Document firewall requirements.
- Add connection-health checks.
- Add authentication or a protected proxy if the deployment environment
  requires it.

## Priority 6 — Operations and delivery

### 21. Add deployment support

- Production application-server configuration.
- Containerization where useful.
- Environment-specific configuration.
- Persistent volume configuration for the database and source files.
- Backup and restore instructions.

### 22. Add CI/CD

Automate:

- Test execution.
- Linting and formatting checks.
- Type checking where applicable.
- Frontend validation.
- Build and deployment checks.

### 23. Add monitoring

- Structured application logs.
- Health checks for the API, database, and Ollama service.
- Analysis failure tracking.
- Latency and resource metrics.
- Alerts for repeated analysis failures.

## Priority 7 — Product features from the later phases

### 24. Continuous monitoring

Monitor repository or document changes and automatically re-analyze affected
claims instead of reprocessing the entire project.

### 25. CI/CD and pull-request integration

Add a check that reports documentation, configuration, or implementation
inconsistencies during pull requests.

### 26. Notifications

Support configurable notifications for important findings through channels such
as email, Slack, or another approved integration.

### 27. Reports and exports

Generate:

- PDF audit reports.
- Compliance reports.
- Technical consistency reports.
- Change and analysis-history reports.

### 28. User feedback and false-positive tracking

Use confirmed, dismissed, and resolved findings to evaluate quality and improve
candidate retrieval and comparison behavior.

## Recommended next milestone

1. Run the Ollama/Qwen benchmark and a real-document analysis with Ollama
   embeddings; record latency and failure cases.
2. Group findings by attribute so one drifting value is one reviewable issue.
3. Add recommendations to findings (item 9).
4. Unsupported-claim detection (item 6).
