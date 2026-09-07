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
`POST /api/projects/{project_id}/sources` for UTF-8 TXT/Markdown and PDF files.
Projects and parsed documents are persisted in SQLite by default. Set the
`DATABASE_URL` environment variable to use another SQLAlchemy-supported
database.

Run the tests with:

```bash
pytest
```
