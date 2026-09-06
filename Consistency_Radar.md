# Consistency Radar

> **AI-powered evidence-based consistency, compliance, and knowledge-drift detection across documents, policies, requirements, and source code.**

## 1. Vision

Consistency Radar is an AI system that analyzes a collection of heterogeneous sources and identifies information that is inconsistent, outdated, unsupported, or potentially non-compliant.

The goal is **not** to build another "chat with your PDFs" application.

The core idea is:

> **Turn a collection of documents and source code into a continuously checkable knowledge base, then surface contradictions and risks with traceable evidence.**

Every finding should be explainable and backed by the exact source passages, files, or code locations that produced it.

---

## 2. Problem

Organizations accumulate information across:

- Requirements
- Technical documentation
- Policies
- Contracts
- Reports
- Manuals
- READMEs
- API documentation
- Source code
- Configuration files
- Different versions of the same document

Over time, these sources drift apart.

Examples:

### Documentation vs Code

Documentation:

> `POST /users` requires `email`.

Current implementation:

```text
email
username
phone
```

Radar:

> 🟠 Documentation may be outdated.  
> Current implementation accepts fields not described in the API documentation.

### Policy vs Policy

Policy A:

> User data is retained for 30 days.

Policy B:

> User data is retained for 90 days.

Radar:

> 🔴 Potential contradiction detected.  
> Retention period: 30 days vs 90 days.

### Requirement vs Implementation

Requirement:

> Authentication must use OAuth2.

Implementation:

> Authentication appears to use JWT-based authentication.

Radar:

> 🔴 Requirement may not be satisfied.  
> Evidence is available in the requirement document and authentication module.

### Claim vs Evidence

Report:

> The system supports 10,000 concurrent users.

Benchmark:

> Performance degradation begins at approximately 7,500 concurrent users.

Radar:

> 🟠 Claim requires review.

---

# 3. Core Features

## 3.1 Multi-source ingestion

Support several source types:

### Documents

- PDF
- DOCX
- TXT
- Markdown
- HTML

### Software

- Git repositories
- Source files
- Configuration files
- API specifications

Potential future support:

- Jira issues
- Confluence pages
- GitHub/GitLab issues
- Database schemas

The architecture should make adding new connectors possible without redesigning the system.

---

## 3.2 Intelligent document processing

The ingestion pipeline should:

1. Load the source.
2. Extract text and metadata.
3. Preserve document structure.
4. Split content into meaningful chunks.
5. Generate embeddings.
6. Store chunks and metadata.
7. Extract potentially important claims/rules.
8. Maintain links back to the original source.

Metadata should include information such as:

```json
{
  "source_id": "doc-123",
  "source_type": "pdf",
  "filename": "security-policy.pdf",
  "page": 7,
  "section": "Data Retention",
  "version": "2.1",
  "created_at": "...",
  "content_hash": "..."
}
```

The system must preserve provenance.

---

# 4. Claim Extraction

A central component is the **Claim Extraction Engine**.

Instead of comparing entire documents, the system converts relevant content into structured claims.

Example:

```json
{
  "claim": "User data is retained for 90 days.",
  "subject": "user data",
  "predicate": "retention period",
  "value": "90 days",
  "source_id": "policy-02",
  "location": "page 12",
  "confidence": 0.94
}
```

Possible claim categories:

- Requirement
- Policy
- Configuration
- Technical fact
- Numerical claim
- Temporal claim
- Security rule
- Business rule
- API behavior
- Dependency/version information

Claims should always retain their original evidence.

---

# 5. Knowledge Graph / Claim Store

The extracted claims should form a searchable knowledge layer.

Conceptually:

```text
Document
   ↓
Section
   ↓
Claim
   ↓
Entity / Attribute / Value
```

Example:

```text
Policy.pdf
   ↓
Data Retention
   ↓
Retention Period
   ↓
90 days
```

Another source:

```text
Privacy.pdf
   ↓
Data Retention
   ↓
Retention Period
   ↓
30 days
```

This structure allows the system to compare semantically related claims instead of blindly comparing every chunk against every other chunk.

---

# 6. Consistency Engine

The Consistency Engine is the core reasoning component.

It should detect several classes of problems.

## 6.1 Direct contradictions

Example:

```text
Source A → Maximum temperature = 80°C
Source B → Maximum temperature = 60°C
```

Result:

> 🔴 Contradiction

---

## 6.2 Potential contradictions

Example:

```text
Source A → Maximum operating temperature = 80°C
Source B → Device must shut down above 75°C
```

These statements may not be strictly contradictory, so the system should mark them as:

> 🟠 Potential inconsistency

rather than making an absolute claim.

---

## 6.3 Outdated information

Compare source versions and timestamps.

Example:

```text
README — updated 2025
Source code — updated 2026
```

README:

> Application uses PostgreSQL.

Current configuration:

> MySQL.

Result:

> 🟠 Documentation may be outdated.

---

## 6.4 Unsupported claims

A document makes a claim for which the system cannot find sufficient supporting evidence.

Example:

> "The application supports 50,000 concurrent users."

Radar:

> 🟡 Unsupported claim — no benchmark or technical evidence found.

---

## 6.5 Compliance violations

Given a set of explicit rules:

```text
Rule:
Passwords must be at least 12 characters.
```

Document/configuration:

```text
Minimum password length = 8
```

Result:

> 🔴 Compliance violation.

This feature should use explicit rules where possible rather than relying exclusively on an LLM's judgment.

---

# 7. Evidence Engine

This is one of the most important parts of the project.

**No finding should exist without evidence.**

Every finding should contain:

```text
Finding
 ├── Type
 ├── Severity
 ├── Confidence
 ├── Claim A
 ├── Evidence A
 ├── Claim B
 ├── Evidence B
 ├── Explanation
 └── Recommendation
```

Example:

```text
Finding #42

Type:
Contradiction

Severity:
HIGH

Confidence:
94%

Claim A:
"The retention period is 30 days."

Source:
privacy-policy.pdf
Page 8

Claim B:
"Customer records are retained for 90 days."

Source:
data-policy.pdf
Page 14

Explanation:
Both statements describe the retention period for
customer data but specify different durations.

Recommendation:
Review the two policies and establish a single
authoritative retention period.
```

The UI should allow the user to open the source evidence directly.

---

# 8. Confidence Model

The system should distinguish:

### Confidence

How confident the AI is that the relationship/finding is correct.

### Severity

How important the finding is.

These are different concepts.

Example:

```text
Confidence: 96%
Severity: LOW
```

could mean the contradiction is definitely real but not particularly important.

Possible severity levels:

- CRITICAL
- HIGH
- MEDIUM
- LOW
- INFO

Possible finding states:

- Confirmed
- Needs Review
- Dismissed
- Resolved

---

# 9. Architecture

Initial architecture:

```text
                         ┌──────────────────┐
                         │      Web UI      │
                         └────────┬─────────┘
                                  │
                                  ▼
                         ┌──────────────────┐
                         │     Backend      │
                         │      API         │
                         └────────┬─────────┘
                                  │
                 ┌────────────────┼────────────────┐
                 │                │                │
                 ▼                ▼                ▼
          Ingestion         Query/RAG       Analysis Engine
                 │                │                │
                 ▼                ▼                ▼
          Document Store    Vector Search     Claim Store
                 │                │                │
                 └────────────────┼────────────────┘
                                  │
                                  ▼
                         ┌──────────────────┐
                         │ Evidence Store   │
                         └──────────────────┘
```

---

# 10. Suggested Technology Stack

The exact technologies are not mandatory, but a reasonable initial stack is:

## Backend

**Python + FastAPI**

Reasons:

- Excellent AI/ML ecosystem
- Easy integration with embedding models
- Good async API support
- Simple service architecture

## Frontend

**React / Next.js**

Possible alternative:

**Angular**, especially if you want to reuse your existing experience.

## Vector Database

Start with:

**Qdrant**

Alternative:

**Chroma** for a simpler local prototype.

## Relational Database

**PostgreSQL**

Use it for:

- Users
- Projects
- Sources
- Documents
- Claims
- Findings
- Rules
- Analysis runs

## Embeddings

Possible models:

- BGE
- E5

Start with a smaller model during development and switch to a larger model if needed.

## LLM

Keep the LLM provider abstract.

Possible providers:

- OpenAI
- Anthropic
- Local models
- Other OpenAI-compatible APIs

Do not hard-code the application around one provider.

## Background Processing

Potentially:

- Celery
- Redis
- RQ
- Dramatiq

For the MVP, a simpler background task mechanism is acceptable.

---

# 11. Data Model

A possible initial relational model:

```text
Project
 ├── Source
 │    ├── Document
 │    │    └── Chunk
 │    └── Repository
 │         └── File
 │
 ├── Claim
 │    └── Evidence
 │
 ├── Rule
 │
 └── Finding
      ├── Claim
      ├── Evidence
      └── Resolution
```

Important relationships:

```text
Source → Documents
Document → Chunks
Chunk → Claims
Claim → Evidence
Claim ↔ Claim
Claim ↔ Rule
Claim ↔ Finding
```

---

# 12. Analysis Pipeline

A complete analysis should look roughly like this:

```text
1. Create project
        ↓
2. Add sources
        ↓
3. Ingest sources
        ↓
4. Parse documents/code
        ↓
5. Chunk content
        ↓
6. Generate embeddings
        ↓
7. Extract claims
        ↓
8. Normalize claims
        ↓
9. Retrieve semantically related claims
        ↓
10. Compare candidate claims
        ↓
11. Apply deterministic rules
        ↓
12. LLM reasoning where necessary
        ↓
13. Generate findings
        ↓
14. Attach evidence
        ↓
15. Calculate confidence/severity
        ↓
16. Store results
        ↓
17. Display Radar
```

---

# 13. Important Design Principle: Hybrid AI

Do **not** make the entire system:

```text
Documents → LLM → "Find contradictions"
```

That would be difficult to trust and evaluate.

Instead use:

```text
                Retrieval
                   +
          deterministic logic
                   +
             embeddings
                   +
          LLM reasoning
                   +
              evidence
```

Use deterministic logic whenever the problem can be expressed as a rule.

Example:

```text
required_version = 3.2
actual_version = 3.1
```

There is no reason to ask an LLM to determine that `3.1 != 3.2`.

Use the LLM for harder semantic reasoning:

> "Do these two statements describe the same concept and conflict with each other?"

---

# 14. MVP

Do **not** start by implementing everything.

The first version should be:

## MVP Scope

Input:

```text
5–20 PDF / Markdown / TXT documents
```

Pipeline:

```text
Upload
  ↓
Parse
  ↓
Chunk
  ↓
Embed
  ↓
Extract claims
  ↓
Find related claims
  ↓
Detect contradictions
  ↓
Show evidence
```

Output:

```text
Dashboard

12 findings

🔴 2 High
🟠 6 Medium
🟡 4 Low
```

Clicking a finding should show:

```text
CLAIM A
source + exact passage

VS

CLAIM B
source + exact passage

WHY
AI-generated explanation

CONFIDENCE
93%

STATUS
Needs Review
```

That is enough for a strong first prototype.

---

# 15. Phase 2

After the MVP works:

- Version-aware analysis
- Code repository ingestion
- Documentation-vs-code drift
- Compliance rules
- Finding resolution workflow
- User feedback
- False-positive tracking
- Analysis history
- Project-level dashboards

---

# 16. Phase 3

Potential advanced capabilities:

### Continuous monitoring

Connect a Git repository and automatically analyze changes.

```text
Git push
   ↓
Changed files
   ↓
Affected claims
   ↓
Re-analysis
   ↓
New findings
```

### CI/CD integration

Example:

```text
Pull Request
     ↓
Consistency Radar
     ↓
⚠️ Documentation contradicts implementation
     ↓
PR check
```

### Slack/Email notifications

Example:

> 🔴 New critical consistency issue detected in the authentication documentation.

### Explainable reports

Generate:

- PDF audit reports
- Compliance reports
- Technical consistency reports
- Change reports

---

# 17. Evaluation

Evaluation is critical.

Create a synthetic benchmark containing deliberately created cases.

Example:

```text
Document A:
Retention = 30 days

Document B:
Retention = 90 days
```

Expected:

```text
Contradiction = TRUE
```

Also create negative examples:

```text
Document A:
Session timeout = 30 minutes

Document B:
Report generation timeout = 30 minutes
```

Expected:

```text
Contradiction = FALSE
```

Measure:

- Precision
- Recall
- F1 score
- False-positive rate
- Evidence accuracy
- Claim extraction accuracy

For contradiction detection specifically, **false positives should be treated as a major metric**.

---

# 18. Security and Privacy

Documents may contain sensitive information.

The system should therefore consider:

- Authentication
- Authorization
- Project isolation
- Encryption
- Secure file storage
- API key protection
- Logging without leaking document contents
- Configurable data retention
- Optional local LLM deployment

Never send private documents to an external LLM without making that behavior explicit and configurable.

---

# 19. UI Concept

The main dashboard could be a radar-style interface:

```text
┌──────────────────────────────────────────────┐
│ CONSISTENCY RADAR                            │
├──────────────────────────────────────────────┤
│                                              │
│   🔴 2 Critical     🟠 7 Warnings           │
│   🟡 12 Review      🟢 143 Consistent        │
│                                              │
│              ╭───────────╮                   │
│              │   RADAR   │                   │
│              │     ●     │                   │
│              │  ●     ●  │                   │
│              ╰───────────╯                   │
│                                              │
├──────────────────────────────────────────────┤
│ Recent Findings                              │
│                                              │
│ 🔴 Retention policy conflict       HIGH      │
│ 🟠 API documentation outdated      MEDIUM    │
│ 🟠 Authentication mismatch         MEDIUM    │
│ 🟡 Unsupported performance claim   LOW       │
└──────────────────────────────────────────────┘
```

The "radar" is primarily the product metaphor. The actual value is the **evidence-backed analysis underneath it**.

---

# 20. Project Structure

A possible repository:

```text
consistency-radar/
│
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
│   │
│   └── tests/
│
├── frontend/
│
├── workers/
│
├── evaluation/
│   ├── datasets/
│   ├── benchmarks/
│   └── scripts/
│
├── docs/
│
├── docker/
│
├── docker-compose.yml
├── README.md
└── LICENSE
```

---

# 21. First Development Milestones

## Milestone 1 — Ingestion

- [ ] Create repository
- [ ] Create FastAPI backend
- [ ] Implement project creation
- [ ] Implement file upload
- [ ] Parse PDF/TXT/Markdown
- [ ] Store documents
- [ ] Store metadata

## Milestone 2 — RAG foundation

- [ ] Implement chunking
- [ ] Generate embeddings
- [ ] Set up Qdrant
- [ ] Implement semantic search
- [ ] Return source/page metadata

## Milestone 3 — Claims

- [ ] Design claim schema
- [ ] Implement claim extraction
- [ ] Store claims
- [ ] Link claims to evidence
- [ ] Normalize claims

## Milestone 4 — Contradiction detection

- [ ] Retrieve candidate claim pairs
- [ ] Implement deterministic comparison
- [ ] Add LLM semantic comparison
- [ ] Generate findings
- [ ] Add confidence scores

## Milestone 5 — UI

- [ ] Dashboard
- [ ] Findings list
- [ ] Finding details
- [ ] Evidence viewer
- [ ] Filtering by severity/status

## Milestone 6 — Evaluation

- [ ] Create benchmark dataset
- [ ] Add positive contradiction cases
- [ ] Add negative cases
- [ ] Measure precision/recall/F1
- [ ] Track false positives

## Milestone 7 — Advanced features

- [ ] Git repository ingestion
- [ ] Documentation drift
- [ ] Compliance rules
- [ ] Continuous monitoring
- [ ] CI/CD integration

---

# 22. Definition of Done

The MVP is considered successful when a user can:

1. Create a project.
2. Upload several documents.
3. Start an analysis.
4. Wait for processing to finish.
5. See detected inconsistencies.
6. Open a finding.
7. See the two conflicting claims.
8. See the exact evidence supporting each claim.
9. Understand why the system considers them inconsistent.
10. Mark the finding as confirmed, dismissed, or resolved.

The system should be able to demonstrate measurable performance on a manually constructed evaluation dataset.

---

# 23. Guiding Principle

The project should always prioritize:

> **Evidence over confidence.**

A finding saying:

> "The AI thinks these documents contradict each other."

is weak.

A finding saying:

> "These two sources make different claims about the same entity and attribute. Here is the exact evidence from both sources, the reasoning used to classify the relationship, and the confidence score."

is the goal.

**Consistency Radar is an evidence engine first, an AI system second, and a dashboard third.**
