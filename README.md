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
