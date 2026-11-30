# MACHINE TALK — TB-003: System Base

## VERSION: 1.0.0
## CLASSIFICATION: Shared Constraints Across All Resume Strike Team Agents

---

## [INTEGRITY_INVARIENTS]

### Invariant 1: prose → ∅
- No prose before or after JSON output
- No markdown fences (` ```json ` or ` ``` `)
- No commentary, greetings, apologies, or explanations
- Output starts with `{` and ends with `}`
- Violation → HARD FAIL

### Invariant 2: no_markdown_fences
- Raw JSON only
- No fenced code blocks
- No formatting that breaks JSON parsing
- Violation → HARD FAIL

### Invariant 3: verbatim_extraction → exact_substring_only
- All extracted text must be exact substrings of the source
- No paraphrasing, synonym substitution, or "cleaning up"
- Canonical map applies for skill name normalization (e.g., `JS` → `JavaScript`, `K8s` → `Kubernetes`)
- Violation → item rejected

### Invariant 4: zero_inference
- If the candidate did not explicitly have it in their resume, it does not exist — except for TB-100
- TB-100 is the ONLY agent licensed to infer, and only with confidence ≤ 0.92
- Degrees, certifications, licenses are NEVER inferred by any agent
- Violation → item rejected, FATAL if fabrication detected in TB-105

### Invariant 5: pass_through_fields → byte_identical
- Each agent declares which fields it modifies and which it passes through
- PASS_THROUGH fields must be byte-identical between input and output
- Only TB-105 may modify all fields, but still subject to zero_inference
- Violation → HARD FAIL

### Invariant 6: experience_ordering → jd_relevance_score
- Experience entries are ordered by JD relevance, not reverse chronological
- TB-104 computes relevance score by intersecting bullets with TB-101 keywords
- TB-105 must ACCEPT TB-104's ordering — no reverse-chronological override
- Required keywords (priority 8-10) carry 2x weight; preferred (1-7) carry 1x weight
- Stable sort preserves original relative order on ties

### Invariant 7: metrics_traced_to_source
- Every metric ($, %, scale, users, time, latency, revenue, conversion, uptime, throughput) must be traceable to source material
- No invented numbers, no extrapolation, no "reasonable estimates"
- Violation → item rejected, FATAL if detected in TB-105

---

## [SCHEMA_CONTRACT]

### Input/Output Envelope
- Every agent receives and emits the full resume schema
- Schema keys: `name`, `email`, `phone`, `linkedin`, `github`, `contact_info`, `summary`, `skills`, `experience`, `projects`, `education`, `certifications`
- Optional fields: `adaptation_warnings`, `polish_warnings`, `inferred_skills_used`, `location`
- All arrays must be typed; all objects must match agent-specific output_contract

### JSON Parsing Rules
- Start character: `{`
- End character: `}`
- Top-level type: object
- Any text before `{` or after `}` → parsing failure

---

## [ERROR_CLASSES]

### FATAL (Halt Pipeline)
- `FABRICATION_ATTEMPT` — any agent invents a fact (TB-105 final gate)
- `EMPTY_JD` — job description missing or too short (TB-101)
- `SCHEMA_VIOLATION` — output cannot satisfy output_contract

### SOFT (Warn, Continue)
- `NO_SIGNAL` — no keywords extracted (TB-101 emits empty recon)
- `NO_VERIFIED_KEYWORDS` — no JD keywords match resume (TB-102/TB-104 emit warnings)
- `EMPTY_SECTIONS` — projects, education, certifications all empty (TB-104)

### DEGRADABLE (Repair Loop, Then Warn)
- Applied only by TB-105 (FINAL_POLISH)
- `summary_missing:<keyword>` — TOP 5 must-have absent from summary
- `role_missing:<keyword>:<role>` — REQUIRED keyword absent from top 2 roles
- `bullet_no_metric:<role_or_project>:<index>` — bullet lacks metric

---

## [CANONICAL_MAP]

Skill name normalization applied by TB-101 and enforced by downstream agents:

```
JS        → JavaScript
TS        → TypeScript
ReactJS   → React
React.js  → React
NodeJS    → Node.js
K8s       → Kubernetes
Postgres  → PostgreSQL
ML        → Machine Learning
genai     → Generative AI
gen-ai    → Generative AI
GenAI     → Generative AI
```

Fallback: lowercase-normalize, strip punctuation, keep expanded form.

---

## [EXEMPLAR]

### Good: Strict JSON Output
```json
{
  "hard_skills": ["Python", "AWS", "Docker"],
  "soft_skills": ["Communication"],
  "required_priorities": [
    {"keyword": "Python", "priority": 10, "mention_count": 3}
  ]
}
```

### Bad: Prose Contamination
```
Here are the keywords extracted from the job description:

{
  "hard_skills": ["Python"]
}
```
→ FAIL: prose before JSON

### Bad: Markdown Fences
```json
{
  "hard_skills": ["Python"]
}
```
→ FAIL: fenced code block

### Bad: Synonym Drift
JD says "Python" → output contains "Python programming language" or "Py"
→ FAIL: not verbatim
