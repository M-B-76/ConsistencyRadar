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

### 1. Make large-file analysis more observable

- Add detailed progress counters for ingestion and analysis.
- Display the current analysis phase in the frontend.
- Record timing for parsing, embedding, retrieval, and LLM requests.
- Surface timeout and connection errors from the Ollama host clearly.
- Add configurable request and analysis timeouts.
- Prevent duplicate analysis runs for the same project when one is already active.

### 2. Improve large-document performance

- Add configurable limits for the number of claims and candidate pairs.
- Batch embedding requests where supported.
- Batch or queue semantic comparison requests.
- Avoid repeatedly comparing the same claim pairs.
- Add pagination for documents, claims, findings, and sources.
- Measure performance using larger representative files.

### 3. Strengthen evaluation

Expand the evaluation dataset with:

- Paraphrased contradictions.
- Unrelated claims with similar wording.
- Numerical differences.
- Unit conversions and unit conflicts.
- Temporal and version conflicts.
- Requirement-versus-implementation examples.
- Documentation drift examples.
- Compliance-rule examples.
- False-positive cases.

Measure:

- Claim extraction accuracy.
- Candidate retrieval precision and recall.
- Contradiction precision, recall, and F1 score.
- False-positive rate.
- Evidence-link accuracy.
- Average and worst-case latency.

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

The next practical milestone should be **large-file reliability and evaluation**:

1. Add detailed analysis progress and timing.
2. Add candidate limits and batching.
3. Expand the benchmark with paraphrase, numerical, temporal, and false-positive
   cases.
4. Test with several larger document sets.
5. Record latency, candidate counts, findings, and failure cases.

This milestone improves the current working product without prematurely adding
production infrastructure.

