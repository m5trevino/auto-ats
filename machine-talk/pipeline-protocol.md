# MACHINE TALK — Pipeline Protocol

## VERSION: 1.0.0
## CLASSIFICATION: Resume Strike Team Handoff Rules

---

## [TYPE_MAP]

```
AGENT_PHASE  → recon | inference | resume_building | scoring
FIELD_CATEGORY → header | summary | skills | experience | projects | education | certifications
MODIFICATION_TYPE → rewritten | reordered | pass_through | augmented
GATE_LEVEL  → HARD (halt pipeline) | SOFT (warn) | DEGRADE (warning after repair loop)
CONFIDENCE_TIER → verified (lived experience) | inferred (adjacent capability)
```

---

## [HANDOFF_RULES]

### Phase 1: Recon → All Downstream

| Field | Rule |
|-------|------|
| `required_priorities` | **payload_must_contain**: `keyword`, `priority` (1-10), `mention_count` |
| `preferred_priorities` | Same schema as required_priorities |
| `hard_skills` | **payload_must_contain**: every item is a string |
| `soft_skills` | **payload_must_contain**: every item is a string |
| `domain_keywords` | **payload_must_contain**: every item is a string |
| `gatekeeper_credentials` | **payload_must_contain**: every item is a string, must be degree/certification/clearance/license |

**Rule:** TB-101 output is consumed by ALL downstream agents. Any schema violation in TB-101 output blocks the entire pipeline.

---

### Phase 2: Inference (TB-100) → Skills Array (TB-103)

| Field | Rule |
|-------|------|
| `skill` | **payload_must_contain**: exact keyword from TB-101 output. NO synonyms, NO paraphrases |
| `confidence` | **payload_must_contain**: float 0.50-0.92. Outside band = reject |
| `evidence` | **payload_must_contain**: verbatim substring of the resume. NOT a paraphrase |
| `basis` | **payload_must_contain**: one of `{skill_derivation, tool_analogy, domain_transfer}` |

**Routing Rules:**
- `confidence >= 0.85` → full ATS credit, placed in skills array
- `0.50 <= confidence < 0.85` → 0.7 ATS credit, placed in skills array, logged in `inferred_skills_used`
- `confidence < 0.50` → dropped, never emitted

**Hard Rule:** Inferred skills appear in the skills array ONLY. NEVER woven into experience or project bullets.

---

### Phase 3: Resume Building (TB-102 → TB-103 → TB-104 → TB-105)

Each agent in the resume building phase follows the **Modify-One-Pass-Through-All** pattern:

| Agent | Modifies | Passes Through |
|-------|----------|----------------|
| TB-102 (SUMMARY_FORGE) | `summary` | Everything else byte-identical |
| TB-103 (SKILLS_ARRAY) | `skills` | Everything else byte-identical |
| TB-104 (PROJECTS_EDU_CERTS) | `projects`, `education`, `certifications` | Everything else byte-identical |
| TB-105 (FINAL_POLISH) | All fields (quality audit) | N/A — full audit, but no fabrication allowed |

**Handoff Contract:**
- **payload_must_contain**: Full resume schema (name, email, phone, linkedin, github, contact_info, summary, skills, experience, projects, education, certifications)
- **payload_must_not_contain**: Prose, markdown fences, commentary outside JSON
- **Context Preservation**: Each downstream agent receives the COMPLETE resume, not just the modified section

---

### Phase 4: Final Polish (TB-105) → Output

| Field | Rule |
|-------|------|
| `experience` | **payload_must_contain**: reverse chronological order, each role with bullets containing metrics |
| `summary` | **payload_must_contain**: TOP 5 must-have keywords from TB-101 verified present |
| `skills` | **payload_must_contain**: REQUIRED (8-10) keywords lead the array |
| `polish_warnings` | **payload_must_not_contain**: fabricated facts |

---

## [PROCESSING_SEQUENCE]

### Global Sequence

```
1. JOB_ADDED
2. TB-101 (JD Recon) — blocks all downstream
3. TB-100 (Inference) — parallel-safe after TB-101; blocks TB-103
4. TB-102 (Summary) — sequential after TB-101
5. TB-103 (Skills) — sequential, requires TB-102 + TB-100
6. TB-104 (Projects/Edu/Certs) — sequential after TB-103
7. TB-105 (Final Polish) — sequential after TB-104
8. SCORING + PDF — post-pipeline
```

### Context Preservation Rules

1. **TB-101 recon is global** — available to ALL agents in the pipeline. No agent may modify or drop it.
2. **Master resume text is never mutated** — agents receive the full schema, modify their domain, and pass through everything else.
3. **Inferred skills are scoped** — TB-100 output is consumed by TB-103 for the skills array only. TB-105 references it for verification but never weaves inferred skills into bullets.
4. **Weighted keyword block** — TB-105 receives a formatted priority block derived from TB-101 output via `render_weighted_block()`.

---

## [ERROR_ROUTING]

| Error Type | Source | Action |
|------------|--------|--------|
| `SCHEMA_VIOLATION` | Any agent | Halt pipeline, log error |
| `FABRICATION_ATTEMPT` | TB-105 | FATAL — halt pipeline, log error |
| `SCHEMA_MISMATCH` | Handoff | Reject downstream input, halt |
| `EMPTY_JD` | TB-101 | Halt pipeline |
| `NO_SIGNAL` | TB-101 | Emit empty recon, allow pipeline to continue |
| `NO_VERIFIED_KEYWORDS` | TB-102/TB-104 | Emit warning, continue with unchanged sections |

---

## [CONTEXT_TRANSFER]

### What Each Agent Receives

| Agent | Receives | From |
|-------|----------|------|
| TB-101 | master resume text, raw JD | Job + Resume |
| TB-100 | full resume JSON, TB-101 output | Resume + TB-101 |
| TB-102 | full resume JSON, raw JD, TB-101 output | Resume + Job + TB-101 |
| TB-103 | TB-102 output, TB-101 output, TB-100 output | TB-102 + TB-101 + TB-100 |
| TB-104 | TB-103 output, TB-101 output | TB-103 + TB-101 |
| TB-105 | TB-104 output, raw JD, weighted keyword block | TB-104 + Job + TB-101 |

---

## [EXPERIENCE_ORDERING_RULE]

Experience entries MUST be ordered by **JD relevance** — not reverse chronological when relevance differs.

**Relevance Score:**
- Intersection of experience bullets with TB-101 `required_priorities` (priority 8-10 = 2x weight)
- Intersection with TB-101 `preferred_priorities` (priority 1-7 = 1x weight)
- Stable sort on tie (preserve original relative order)

**Rule:** TB-104 computes relevance scores and reorders. TB-105 must ACCEPT this ordering — reverse chronological override is prohibited when TB-104 produced relevance-based ordering.

---

## [EXEMPLAR]

### Handoff: TB-101 → TB-103

```json
{
  "jd_recon": {
    "required_priorities": [
      {"keyword": "Python", "priority": 10, "mention_count": 3},
      {"keyword": "AWS", "priority": 9, "mention_count": 2}
    ],
    "preferred_priorities": [
      {"keyword": "Docker", "priority": 4, "mention_count": 1}
    ],
    "hard_skills": ["Python", "AWS", "Docker"],
    "soft_skills": ["Communication"],
    "domain_keywords": ["SaaS"],
    "gatekeeper_credentials": ["AWS Solutions Architect"]
  }
}
```

```json
{
  "implied_skills": [
    {"skill": "Python", "confidence": 0.90, "evidence": "Built Python automation scripts", "basis": "skill_derivation"},
    {"skill": "AWS", "confidence": 0.70, "evidence": "Deployed to cloud infrastructure", "basis": "domain_transfer"}
  ]
}
```

```json
{
  "skills": [
    "Python",
    "AWS",
    "Docker",
    "JavaScript"
  ]
}
```
