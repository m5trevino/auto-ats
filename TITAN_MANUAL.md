# TITAN MANUAL — Auto-ATS v1.0

## Table of Contents
1. [Executive Summary](#1-executive-summary)
2. [Architecture Overview](#2-architecture-overview)
3. [Data Flow Traces](#3-data-flow-traces)
4. [Component Reference](#4-component-reference)
5. [Agent Specifications](#5-agent-specifications)
6. [Database Schema](#6-database-schema)
7. [Evidence Log](#7-evidence-log)
8. [Failure Modes & Mitigations](#8-failure-modes--mitigations)
9. [Invariant Checklist](#9-invariant-checklist)
10. [Configuration](#10-configuration)
11. [API Reference](#11-api-reference)
12. [Pipeline Scripts Deep Dive](#12-pipeline-scripts-deep-dive)
13. [PDF Generation](#13-pdf-generation)
14. [Domain Tagging System](#14-domain-tagging-system)
15. [ATS Scoring Engine](#15-ats-scoring-engine)
16. [Job Import Engine](#16-job-import-engine)
17. [Prompts](#17-prompts)
18. [Template & Rendering](#18-template--rendering)
19. [Changelog](#19-changelog)

---

## 1. Executive Summary

**Auto-ATS** is a self-hosted, database-driven resume tailoring system that ingests job descriptions from any source, runs them through a 6-agent AI strike team, and produces targeted resumes with ATS-compatibility scoring and PDF generation.

### Core Capabilities
- **Multi-source job ingestion**: Indeed (via Tampermonkey userscript), Apify, LinkedIn, JSON feeds, manual entry
- **Domain-tagged resume content**: Master resume parsed into sections tagged with domain tags (technology, transportation, food-service, operations, sales, customer-service, general)
- **6-agent strike team**: NEON_TERMINATOR (JD recon) → IMPLICATOR (implied skills) → SUMMARY_FORGE → SKILLS_ARRAY → PROJECTS_EDU_CERTS → FINAL_POLISH
- **Difficulty-based inference**: TB-100 uses difficulty-rate reasoning with calibrated confidence, not pure semantic matching
- **ATS scoring engine**: Keyword-weighted scoring against TB-101 recon, with partial credit for inferred skills
- **LaTeX PDF generation**: luaLaTeX with semantic tagging, ATS-optimized single-column layout
- **Web UI**: Indeed-clone camouflage interface (Flask)
- **Dual pipeline paths**: Legacy `server.py`→`strike_handler.py` pipeline, new SQLModel `orchestrator.py` pipeline

### Scale
- **Files**: 6 Python modules, 6 agent JSON specs, 5 prompt templates, 1 LaTeX template, 1 pipeline manifest, 1 database schema
- **Agents**: 6 LLM agents with full input/output contracts, hard gates, error states, exemplars
- **Domains**: 7 domain tags covering technology, transportation, food-service, operations, sales, customer-service, general
- **Database**: 11 SQLModel tables in `resume.db`, 1 legacy table in `jobs.db`

---

## 2. Architecture Overview

### 2.1 C4 Context Diagram

```mermaid
C4Context
  title Auto-ATS System Context
  Person(job_seeker, "Job Seeker", "Uploads master resume, approves jobs, retrieves tailored resumes + PDFs")
  Person(llm_api, "LLM API", "OpenAI-compatible chat-completions endpoint (FreeLLM, Groq, OpenAI, etc.)")
  Person(jd_source, "Job Source", "Indeed, Apify, LinkedIn, manual JSON, or userscript")

  System(auto_ats, "Auto-ATS", "Resume tailoring system")

  Rel(job_seeker, auto_ats, "Uses web UI / CLI")
  Rel(auto_ats, llm_api, "Calls /chat/completions per agent")
  Rel(jd_source, auto_ats, "Imports job data")
```

### 2.2 C4 Container Diagram

```mermaid
C4Container
  title Auto-ATS Container Architecture

  Container_Ext(web_ui, "Flask Web UI", "Indeed-clone interface, job feed, approval workflow", "static/camouflage/")
  Container_Ext(cli, "CLI Orchestrator", "Python CLI for init/seed/ingest/add-job/run-approved", "orchestrator.py")
  Container_Ext(web_api, "Flask API", "REST endpoints for jobs, provider config, scoring, PDF", "server.py")

  Container(broker, "Strike Handler", "6-strike pipeline orchestrator", "pipeline-scripts/strike_handler.py")
  Container(db_jobs, "Jobs DB", "SQLite: jobs table", "jobs.db")
  Container(db_resume, "Resume DB", "SQLite: 11 tables via SQLModel", "resume.db")

  Container_Ext(agent_100, "TB-100 IMPLICATOR", "Implied skills inference", "agents/tb-100.json")
  Container_Ext(agent_101, "TB-101 NEON_TERMINATOR", "JD keyword reconnaissance", "agents/tb-101.json")
  Container_Ext(agent_102, "TB-102 SUMMARY_FORGE", "Summary rewrite", "agents/tb-102.json")
  Container_Ext(agent_103, "TB-103 SKILLS_ARRAY", "Skills reordering", "agents/tb-103.json")
  Container_Ext(agent_104, "TB-104 PROJECTS_EDU", "Projects/edu/certs alignment", "agents/tb-104.json")
  Container_Ext(agent_105, "TB-105 FINAL_POLISH", "Terminal polish & audit", "agents/tb-105.json")

  Container_Ext(pdf_engine, "PDF Engine", "luaLaTeX + Jinja2 rendering", "pdf_engine.py")
  Container_Ext(scorer, "ATS Scorer", "Weighted keyword matching", "pipeline-scripts/ats_scorer.py")

  Rel(job_seeker, web_ui, "Interacts")
  Rel(job_seeker, cli, "Interacts")
  Rel(web_ui, web_api, "AJAX calls")

  Rel(web_api, broker, "execute_strike(job_id)")
  Rel(broker, agent_101, "Strike 1")
  Rel(agent_101, agent_102, "jd_recon")
  Rel(agent_101, agent_100, "jd_recon")
  Rel(agent_100, agent_103, "implied_skills")
  Rel(agent_102, agent_103, "resume_json")
  Rel(agent_103, agent_104, "resume_json")
  Rel(agent_104, agent_105, "resume_md")

  Rel(broker, scorer, "score_resume_text_vs_jd()")
  Rel(broker, pdf_engine, "generate_pdf(job_id)")

  Rel(web_api, db_jobs, "READ/WRITE")
  Rel(cli, db_resume, "READ/WRITE")
```

### 2.3 C4 Component Diagram — Core Pipeline

```mermaid
C4Component
  title Strike Handler Pipeline Components

  Container(b, "Strike Handler", "pipeline-scripts/strike_handler.py", "Full pipeline orchestrator")

  Component(llm_caller, "call_llm()", "OpenAI-compatible API caller with retry/backoff")
  Component(json_extractor, "extract_json()", "Multi-strategy JSON extraction from LLM output")
  Component(contact_overlay, "_clean_resume_json()", "Contact info overlay from master resume")
  Component(markdown_parser, "_parse_markdown_resume()", "Markdown-to-JSON fallback parser")
  Component(keyword_parser, "parse_neon_output()", "TB-101 output parser (JSON + legacy)")
  Component(keyword_blocker, "_build_weighted_keyword_block()", "Formatted priority block for prompt injection")
  Component(baseline_scoring, "run_baseline_ats_score()", "Pre-strike ATS score")
  Component(post_scoring, "run_post_strike_ats_score()", "Post-strike ATS score + improvement")

  Rel(b, llm_caller, "uses")
  Rel(b, json_extractor, "uses")
  Rel(b, contact_overlay, "uses")
  Rel(b, markdown_parser, "uses as fallback")
  Rel(b, keyword_parser, "uses")
  Rel(b, keyword_blocker, "uses")
  Rel(b, baseline_scoring, "uses")
  Rel(b, post_scoring, "uses")
```

---

## 3. Data Flow Traces

### 3.1 Job Ingestion Flow

```mermaid
sequenceDiagram
    autonumber
    participant User
    participant UI as Web UI
    participant API as Flask API
    participant Import as job_import.py
    participant DB as jobs.db

    User->>UI: Paste JSON / upload file / userscript
    UI->>API: POST /api/import_jobs or /api/add_job
    API->>Import: normalize_job(record)
    Import->>Import: _normalize_salary()
    Import->>Import: _calc_freshness()
    Import->>Import: _calculate_score()
    Import->>DB: INSERT INTO jobs
    DB-->>API: added/skipped
    API-->>UI: {"status":"success","stats":{}}
```

### 3.2 Web UI Strike Pipeline

```mermaid
sequenceDiagram
    autonumber
    participant UI as Web UI
    participant API as Flask API
    participant Handler as strike_handler.py
    participant LLM as LLM API
    participant Scorer as ats_scorer.py
    participant PDF as pdf_engine.py
    participant DB as jobs.db

    UI->>API: POST /api/process_job {job_id, model, temp}
    API->>Handler: execute_strike(job_id)
    Handler->>Handler: get_db() → job raw_json
    Handler->>Handler: run_baseline_ats_score()
    Handler->>Handler: call_llm(prompt1) → TB-101 output
    Handler->>Handler: parse_neon_output()
    Handler->>Handler: _build_weighted_keyword_block()
    Handler->>Handler: Loop strikes 2-6: call_llm(prompt_N)
    Handler->>Handler: extract_json(last_output)
    Handler->>Handler: _clean_resume_json(json_payload)
    Handler->>Handler: run_post_strike_ats_score()
    Handler->>Scorer: score_resume_text_vs_jd()
    Handler->>Handler: save_final_score()
    Handler->>Handler: pdf_engine.generate_pdf(job_id)
    Handler->>DB: UPDATE jobs SET status='DELIVERED'
    Handler-->>API: {"status":"success","target_dir":"...", "pdf_url":"..."}
    API-->>UI: {baseline_score, final_score, improvement}
```

### 3.3 CLI Orchestrator Pipeline

```mermaid
sequenceDiagram
    autonumber
    participant CLI
    participant Orch as orchestrator.py
    participant DB as resume.db
    participant LLM as LLM API

    CLI->>Orch: init-db
    Orch->>DB: CREATE TABLE agents, resumes, ..., agent_runs
    CLI->>Orch: seed --agents-dir agents
    Orch->>DB: INSERT INTO agents from tb-*.json files
    CLI->>Orch: ingest-master
    Orch->>DB: Load domain_resumes/*.json → resumes table
    CLI->>Orch: add-job --jd-file jd.txt
    Orch->>DB: INSERT INTO jobs
    CLI->>Orch: run-approved
    Orch->>Orch: run_job() for each APPROVED job
    loop EXECUTION_ORDER = [TB-101, TB-100, TB-102, TB-103, TB-104, TB-105]
        Orch->>Orch: get_agent(agent_id)
        Orch->>Orch: ASSEMBLERS[agent_id](session, job) → payload
        Orch->>Orch: render_prompt(agent, payload) → full prompt
        Orch->>LLM: call_llm(agent_id, prompt, payload)
        LLM-->>Orch: raw JSON output
        Orch->>Orch: parse_json_output(raw)
        Orch->>Orch: validate_against_contract(agent, data)
        Orch->>DB: INSERT INTO agent_runs (SUCCEEDED/FAILED)
    end
    Orch->>Orch: _finalize_job() → resume.json + ATS scores + PDF
```

### 3.4 Data Schema — Resume JSON Contract

All agents produce and consume this flat resume schema:

```json
{
  "name": "string",
  "email": "string",
  "phone": "string",
  "linkedin": "string",
  "github": "string",
  "location": "string",
  "contact_info": "string",
  "summary": "string",
  "skills": ["string", ...],
  "experience": [
    {
      "company": "string",
      "role": "string",
      "dates": "string",
      "location": "string",
      "bullets": ["string", ...]
    }
  ],
  "projects": [
    {
      "name": "string",
      "role": "string",
      "description": "string",
      "bullets": ["string", ...]
    }
  ],
  "education": [
    {
      "degree": "string",
      "institution": "string",
      "location": "string",
      "date": "string"
    }
  ],
  "certifications": ["string", ...],
  "adaptation_warnings": ["string", ...],
  "polish_warnings": ["string", ...],
  "inferred_skills_used": ["string", ...]
}
```

---

## 4. Component Reference

### 4.1 orchestrator.py

**File**: `orchestrator.py` | **Lines**: ~650 | **Role**: New SQLModel-based strike team runner

| Function | Line | Purpose |
|----------|------|---------|
| `main()` | ~550 | CLI arg parser: init-db, seed, ingest-master, add-job, run-approved, status, smoke |
| `seed()` | ~475 | Load tb-*.json files into agents table |
| `ingest_master()` | ~520 | Load domain_resumes/*.json into resumes table |
| `run_approved()` | ~505 | Run all APPROVED jobs in sequence |
| `run_job()` | ~460 | Execute 6-strike pipeline for one job, persist each agent_run |
| `render_prompt()` | ~280 | Assemble full prompt from agent spec fields |
| `call_llm()` | ~250 | Single-agent API call with MOCK_LLM fallback |
| `parse_json_output()` | ~310 | Extract JSON from LLM output, strip fences |
| `validate_against_contract()` | ~340 | JSON Schema validation against agent output_contract |
| `assemble_resume_flat()` | ~400 | Normalize domain resume JSON to flat schema |
| `asm_tb101()` | ~420 | TB-101 payload assembler |
| `asm_tb100()` | ~430 | TB-100 payload assembler |
| `asm_tb102()` | ~435 | TB-102 payload assembler |
| `asm_tb103()` | ~440 | TB-103 payload assembler |
| `asm_tb104()` | ~450 | TB-104 payload assembler |
| `asm_tb105()` | ~455 | TB-105 payload assembler |
| `_run_ats_scores()` | ~520 | Compute baseline + final ATS scores |
| `_generate_pdf_for_job()` | ~545 | Generate PDF from final resume JSON |
| `_post_process_resume()` | ~560 | ATS cleanup: normalize dates, drop unaligned projects, cap skills |

**SQLModel Tables** (11 total):
- `agents` — Agent specs (agent_id, input/output contracts, hard gates, exemplars)
- `resumes` — Resume containers with parsed_json
- `resume_headers` — Contact info, summary per resume
- `resume_experiences` — Experience entries
- `resume_skills` — Skills with domains
- `resume_projects` — Projects
- `resume_education` — Education entries
- `resume_certifications` — Certifications
- `resume_sections` — Domain-tagged content sections (section_type, domains, body_text, bullets)
- `jobs` — Job records linked to resumes, with target_domains and allow_inferred
- `agent_runs` — Per-strike execution records (input/output JSON, status, latency, tokens)

### 4.2 server.py

**File**: `server.py` | **Lines**: ~540 | **Role**: Flask web API + camouflage UI

| Route | Method | Purpose |
|-------|--------|---------|
| `/` | GET | Serve static camouflage UI |
| `/api/status` | GET | Session stats + all-time counts |
| `/api/resumes` | GET | List resume files |
| `/api/upload_resume` | POST | Upload/paste resume text |
| `/api/models` | GET | LLM model options |
| `/api/jobs` | GET | Job list (filterable by status, view_mode) |
| `/api/get_job_details` | GET | Job description + skills |
| `/api/harvest_tag` | POST | Tag management |
| `/api/approve` | POST | Approve job |
| `/api/deny` | POST | Deny job |
| `/api/restore` | POST | Restore to NEW |
| `/api/boneyard` | POST | Send to BONEYARD |
| `/api/blacklist` | POST | Blacklist term |
| `/api/migrate` | POST | Bulk import from scrape files |
| `/api/add_job` | POST | Manual single job |
| `/api/import_jobs` | POST | Bulk JSON import |
| `/api/tm-save` | POST | Tampermonkey userscript saves |
| `/api/provider` | GET/POST | LLM provider config |
| `/api/generate_pdf` | POST | PDF generation trigger |
| `/api/prompts` | GET/POST | Prompt management |
| `/api/get_prompt_content` | POST | Get prompt content |
| `/api/scores` | GET | Get ATS scores |
| `/api/process_job` | POST | Execute strike pipeline |
| `/done/<path>` | GET | Serve generated PDFs |

**Key Helpers**:
- `extract_json()` — Multi-strategy JSON extraction (fenced, first{last}, direct parse)
- `get_target_dir()` — Stable target directory path: `targets/<title>_<company>_<job_id>`
- `_extract_indeed_job()` — Parse Indeed HTML into canonical job record
- `get_provider_config()` — Merged .env + provider_config.json config
- `save_provider_config()` — Persist provider config

### 4.3 resume_ingester.py

**File**: `resume_ingester.py` | **Lines**: ~420 | **Role**: Parse master.txt into domain-tagged ResumeSection rows

| Function | Purpose |
|----------|---------|
| `parse_master_txt()` | Parse master.txt into section dicts |
| `auto_tag_sections()` | Tag each section with domain tags from LOCKED_DOMAIN_MAP |
| `suggest_domains()` | Suggest tags using locked map + fallback keyword spotting |
| `_parse_skills()` | Parse tabular skills block |
| `_parse_projects()` | Parse project blocks with name/role/description/bullets |
| `_parse_experience()` | Parse experience including ventures/consulting formats |
| `_parse_education()` | Parse education + certifications |

**LOCKED_DOMAIN_MAP**: ~70 entries mapping normalized text to domain tags (technology, transportation, food-service, operations, sales, customer-service, general, all)

### 4.4 pdf_engine.py

**File**: `pdf_engine.py` | **Lines**: ~120 | **Role**: Jinja2 → LaTeX → PDF via luaLaTeX

| Function | Purpose |
|----------|---------|
| `generate_pdf()` | Main entry: load JSON, render template, compile PDF |
| `get_job_data()` | DB lookup for job title/company → target directory |
| `tex_escape()` | LaTeX special character escaping |
| `escape_dict()` | Recursive dict/list LaTeX escaping |

**Compilation**: Uses `/usr/local/texlive/2025/bin/x86_64-linux/lualatex` with `-interaction=nonstopmode` in the target directory.

### 4.5 migration_engine.py

**File**: `migration_engine.py` | **Lines**: ~160 | **Role**: Process scrape JSON files into jobs.db records

| Function | Purpose |
|----------|---------|
| `process_files()` | Iterate files, normalize each record, batch insert |

### 4.6 provider_config.json

**File**: `provider_config.json` | **Role**: LLM provider configuration (overrides .env)

| Field | Description |
|-------|-------------|
| `url` | OpenAI-compatible `/v1` endpoint |
| `api_key` | Bearer token |
| `model` | Default model (or "auto") |

---

## 5. Agent Specifications

### 5.1 Pipeline Execution Order

```
TB-101 (NEON_TERMINATOR) ──→ jd_recon
     │
     ├──→ TB-100 (IMPLICATOR) ──→ implied_skills
     │      │
     │      └──→ (advisory: nothing blocks on this)
     │
     ├──→ TB-102 (SUMMARY_FORGE) ──→ resume_json (summary updated)
     │      │
     │      └──→ TB-103 (SKILLS_ARRAY) ──→ resume_json (skills reordered + inferred)
     │             │
     │             └──→ TB-104 (PROJECTS_EDU_CERTS) ──→ resume_json (projects aligned)
     │                    │
     │                    └──→ TB-105 (FINAL_POLISH) ──→ FINAL_RESUME_JSON
     │
     └──→ TB-103 (also receives jd_recon directly from TB-101)
```

### 5.2 TB-101: NEON_TERMINATOR — JD Reconnaissance

**File**: `agents/tb-101.json`
**Inputs**: `resume_text` (string), `job_description` (string)
**Outputs**: `hard_skills[]`, `soft_skills[]`, `domain_keywords[]`, `gatekeeper_credentials[]`, `required_priorities[]`, `preferred_priorities[]`
**Protocol Steps**: 11 (SEGMENT → EXTRACT_HARD → EXTRACT_SOFT → EXTRACT_DOMAIN → EXTRACT_CREDENTIALS → COUNT → SCORE → CLASSIFY → DEDUPE → PARTITION → EMIT)
**Hard Gates**: 9 (G1: JD-only extraction, G5: resume neutral, G7-9: raw JSON only)
**Key Features**:
- Canonical map for skill name normalization (JS → JavaScript, K8s → Kubernetes, etc.)
- Priority scoring: 9-10 for multi-mention or required, 6-8 for single required, 3-5 for preferred, 1-2 for implied
- **Zero inference rule**: G1 rejects any keyword not explicitly in the JD

### 5.3 TB-100: IMPLICATOR — Implied Skills Inference

**File**: `agents/tb-100.json`
**Inputs**: `resume_flat` (object), `jd_recon` (object)
**Outputs**: `implied_skills[]` (skill, confidence, evidence, basis)
**Protocol Steps**: 10 (LOAD → CANDIDATE → FORBID_CREDENTIALS → DIFFICULTY_RATE → INFER → CALIBRATE → EVIDENCE → RANK → CAP → EMIT)
**Hard Gates**: 8 (G1: exact JD keyword, G2: skip if verbatim, G3: no credentials, G4: verbatim evidence, G5: confidence band 0.50-0.92)
**Key Features**:
- **Difficulty-based reasoning**: trivial/easy → emit, hard → drop
- **Three basis types**: skill_derivation, tool_analogy, domain_transfer
- **Calibrated confidence bands**: skill_derivation 0.75-0.92, tool_analogy 0.65-0.88, domain_transfer 0.55-0.80
- **Consumer policy**: ≥0.85 → full ATS credit, 0.50-0.84 → 0.7x credit, <0.50 → dropped
- **Cap**: 16 inferred skills max
- **Advisory only**: nothing in the pipeline blocks on TB-100

### 5.4 TB-102: SUMMARY_FORGE — Summary Rewrite

**File**: `agents/tb-102.json`
**Inputs**: `resume_json` (object), `job_description` (string), `jd_recon` (object)
**Outputs**: Full resume schema with updated summary
**Protocol Steps**: 8 (LOAD → RANK → TRUTH_CHECK → SELECT → COMPOSE → VERIFY_COVERAGE → ASSEMBLE → ANNOTATE)
**Hard Gates**: 7 (G1: ≤55 words/≤3 sentences, G2: no keyword stuffing, G3: no invention, G4: byte-identical pass-through)
**Key Features**:
- Every field except summary is PASS_THROUGH byte-identical
- Truth check: only keywords traceable to resume facts
- Composes 2-3 sentences: role/years → keyword weave → domain close

### 5.5 TB-103: SKILLS_ARRAY — Core Competencies Reordering

**File**: `agents/tb-103.json`
**Inputs**: `resume_json` (object), `job_description` (string), `jd_recon` (object), `implied_skills[]` (array), `max_skills` (int)
**Outputs**: Full resume schema with reordered skills + `inferred_skills_used[]`
**Protocol Steps**: 8 (LOAD → VERIFY → RETAIN → ACCEPT_INFERRED → RANK → CLUSTER → CAP → EMIT)
**Hard Gates**: 7 (G1: never invent, G2: required in top 5, G3: pass-through unchanged, G4: cap enforced)
**Key Features**:
- Skill bins: VERIFIED::required, VERIFIED::preferred, INFERRED::eligible, RETAINED::existing
- Inferred skills enter the skills array but never replace VERIFIED items
- Never weaves inferred skills into experience/project bullets
- Clusters related skills: languages, frameworks, infrastructure, data, tooling, soft

### 5.6 TB-104: PROJECTS_EDU_CERTS — Projects / Education / Certifications Alignment

**File**: `agents/tb-104.json`
**Inputs**: `resume_json` (object), `job_description` (string), `jd_recon` (object)
**Outputs**: Full resume schema with updated projects/education/certifications
**Protocol Steps**: 6 (LOAD → GATEKEEPER_SCAN → PROJECT_SCAN → EDU_SCAN → ASSEMBLE → ANNOTATE)
**Hard Gates**: 7 (G1: never invent, G2: no invented metrics, G3: weave requires evidence, G5: education byte-identical)
**Key Features**:
- Gatekeeper credentials scanned and reordered in certifications
- Projects reordered by JD-keyword coverage, keywords woven into descriptions
- Education passes through byte-identical

### 5.7 TB-105: FINAL_POLISH — Terminal Node

**File**: `agents/tb-105.json`
**Inputs**: `resume_md` (string), `job_description` (string), `weighted_keyword_block` (string), `implied_skills[]` (array)
**Outputs**: Final resume schema + optional `polish_warnings[]`
**Protocol Steps**: 9 (PARSE → EXTRACT_MUSTHAVES → AUDIT_SUMMARY → AUDIT_SKILLS → AUDIT_ROLES → AUDIT_BULLETS → AUDIT_STRUCTURE → REPAIR_LOOP → EMIT)
**Hard Gates**: 10 (G1-G3: degrade to warnings, G5: fabrication = fatal, G10: inferred skills in bullets = reject)
**Key Features**:
- Two-pass repair loop for summary, skills, roles, bullets, structure
- Self-check: TOP_5 in summary, REQUIRED in skills, ≥1 REQUIRED per role, metrics in every bullet, zero fabricated facts
- Standard section headers enforced: Professional Summary, Core Competencies, Professional Experience, Projects, Education, Certifications

---

## 6. Database Schema

### 6.1 resume.db (SQLModel — New Pipeline)

| Table | Columns | Purpose |
|-------|---------|---------|
| `agents` | id, agent_id, name, version, classification, identity, processing_protocol[], input_contract{}, output_contract{}, hard_gates[], error_states[], validation{}, type_map{}, canonical_map{}, exemplar{}, input_payload{}, is_active | Agent specs loaded from tb-*.json |
| `resumes` | id, name, raw_text, parsed_json{}, is_active, created_at | Resume containers |
| `resume_headers` | id, resume_id, name, email, phone, linkedin, github, location, contact_info, summary | Contact/sync info |
| `resume_experiences` | id, resume_id, company, role, dates, location, bullets[], sort_order | Experience entries |
| `resume_skills` | id, resume_id, skill, category, sort_order | Skills (domain-tagged) |
| `resume_projects` | id, resume_id, name, role, description, bullets[], sort_order | Projects |
| `resume_education` | id, resume_id, degree, institution, location, date, sort_order | Education |
| `resume_certifications` | id, resume_id, name, sort_order | Certifications |
| `resume_sections` | id, resume_id, section_type, sort_order, domains[], title, subtitle, location, dates, body_text, bullets[], extra{} | Domain-tagged content sections |
| `jobs` | id, resume_id, raw_jd_text, status, target_domains[], allow_inferred, error, created_at | Job records |
| `agent_runs` | id, job_id, agent_id, seq, input_json{}, input_hash, output_json{}, status, error, warnings[], tokens_in, tokens_out, latency_ms, created_at, finished_at | Per-strike execution records |

### 6.2 jobs.db (SQLite — Legacy Pipeline)

| Column | Type | Purpose |
|--------|------|---------|
| id | TEXT PK | Job identifier |
| title | TEXT | Job title |
| company | TEXT | Company name |
| city | TEXT | Location city |
| state | TEXT | State code |
| date_posted | INTEGER | Days since posted |
| annual_pay | INTEGER | Normalized annual salary |
| pay_fmt | TEXT | Formatted salary display |
| score | INTEGER | Auto-calculated relevance score |
| raw_json | TEXT | Canonical job JSON |
| status | TEXT | NEW, APPROVED, DENIED, DELIVERED, BONEYARD, AUTO_DENIED |

---

## 7. Evidence Log

All architectural claims are cited with `file_path:line_number`:

### Core Modules
| Module | File | Lines | Import |
|--------|------|-------|--------|
| Orchestrator | `orchestrator.py` | ~650 | SQLModel engine, resume ingestion, strike execution |
| Server | `server.py` | ~540 | Flask API, route definitions, JSON extraction |
| PDF Engine | `pdf_engine.py` | ~120 | Jinja2 template, luaLaTeX compilation |
| Resume Ingester | `resume_ingester.py` | ~420 | master.txt parsing, LOCKED_DOMAIN_MAP |
| Strike Handler | `pipeline-scripts/strike_handler.py` | ~580 | 6-strike pipeline, LLM caller, keyword parsing |
| ATS Scorer | `pipeline-scripts/ats_scorer.py` | ~270 | Weighted keyword scoring, implied skill credit |
| Job Import | `pipeline-scripts/job_import.py` | ~210 | Normalization, salary calculation, scoring |
| Migration | `migration_engine.py` | ~160 | Scrape file processing |

### Agent Specifications
| Agent | File | Role | Key Property |
|-------|------|------|-------------|
| TB-100 | `agents/tb-100.json` | Implied skills | difficulty-based inference, 16-skill cap |
| TB-101 | `agents/tb-101.json` | JD recon | canonical_map, priority bands |
| TB-102 | `agents/tb-102.json` | Summary rewrite | PASS_THROUGH, ≤55 words |
| TB-103 | `agents/tb-103.json` | Skills reorder | bin ordering, max_skills=24 |
| TB-104 | `agents/tb-104.json` | Projects/edu alignment | gatekeeper scan |
| TB-105 | `agents/tb-105.json` | Final polish | 2-pass repair loop |

### Pipeline Manifest
| Manifest | File | Lines |
|----------|------|-------|
| Strike team | `resume-strike-team.json` | ~1996 (full agent specs embedded) |

### Prompts
| Prompt | File | Purpose |
|--------|------|---------|
| Prompt 1 | `payloads/prompts/prompt1-hard-soft-domain-gatekeeper.md` | JD keyword extraction |
| Prompt 2 | `payloads/prompts/prompt2-summary.md` | Summary rewrite |
| Prompt 3 | `payloads/prompts/prompt3-skills.md` | Skills reordering |
| Prompt 4 | `payloads/prompts/prompt4-projects-edu-certs.md` | Projects/edu alignment |
| Prompt 5 | `payloads/prompts/prompt5-experience.md` | Final polish |

### Template
| Template | File | Purpose |
|----------|------|---------|
| LaTeX | `template.tex` | Single-column resume with semantic LuaLaTeX tagging |

---

## 8. Failure Modes & Mitigations

### 8.1 LLM API Failures
| Failure | Frequency | Mitigation |
|---------|-----------|------------|
| 429/502/503 rate limiting | Common | Exponential backoff retry (STRIKE_MAX_RETRIES=3, STRIKE_RETRY_BACKOFF=1.5s) |
| Connection timeout | Rare | 240s timeout (AI_ENGINE_TIMEOUT), falls through to MOCK_LLM |
| Invalid JSON output | Occasional | 3-strategy extract_json(): fenced → first{last} → direct parse |
| Markdown fence wrapping | Occasional | _FENCE_RE regex strips ```json and ``` markers |

### 8.2 Agent Contract Violations
| Violation | Mitigation |
|-----------|-----------|
| Missing required field | JSON Schema validation via jsonschema or _MiniValidator fallback |
| Extra fields | additionalProperties:false enforced |
| Prose output | Hard gate G7 fails on non-JSON |
| Fabricated facts | TB-105 G5: fabrication = fatal error, halt pipeline |
| Inferred skills in bullets | TB-105 G10: inferred skills rejected from role bullets |

### 8.3 PDF Generation Failures
| Failure | Mitigation |
|---------|-----------|
| luaLaTeX compilation error | Treats PDF existence as success even if returncode != 0 |
| LaTeX special characters | tex_escape() maps &, %, $, #, _, ~, ^, \ |
| Non-UTF8 data | escape_dict() recursive validation |

### 8.4 ATS Scoring Edge Cases
| Edge Case | Behavior |
|-----------|----------|
| No TB-101 recon | Falls back to raw JD token extraction (lower quality) |
| No resume text | Returns empty result |
| Implied skills at low confidence | 0.7x partial credit (0.50-0.84), no credit (<0.50) |
| Multi-word keywords | Bigram/trigram token building for compound matching |

### 8.5 Job Import Edge Cases
| Edge Case | Behavior |
|-----------|----------|
| Duplicate job ID | Skipped, status "skipped" |
| Blacklisted company/title | AUTO_DENIED, status filter excluded |
| Salary in non-standard units | _normalize_salary() handles HOUR, MONTH, WEEK, BIWEEKLY, YEAR |
| Missing datePublished | _calc_freshness() returns 0 |

---

## 9. Invariant Checklist

### Code Invariants
- [ ] **Zero Invention**: No agent may fabricate experience, dates, metrics, or technologies. Verified by hard gates G3 (TB-102), G1 (TB-104), G5 (TB-105)
- [ ] **Byte-Identical Pass-Through**: Fields not under an agent's scope pass through unchanged. Enforced by G4 (TB-102), G3 (TB-103), G4 (TB-104), G5 (TB-104)
- [ ] **Single API Call Per Agent**: orchestrator.py executes exactly one call_llm() per agent per job. Never chains conversations
- [ ] **JSON Only**: All agents output raw JSON. No prose, no markdown fences. Enforced by G7-G9 across all agents
- [ ] **Inferred Skills Isolation**: TB-100 output is advisory only. Inferred skills enter skills array via TB-103 but never weave into experience bullets (TB-105 G10)
- [ ] **Pipeline Resumability**: Each agent_run is persisted before the next agent starts. If a job fails, resume from the last SUCCEEDED run
- [ ] **ATS Scoring Determinism**: Score depends only on (resume_text, job_description, recon_data). No randomness
- [ ] **Candidate Key Preservation**: Job ID serves as primary key; duplicate detection prevents re-insertion

### ATS Compliance Invariants
- [ ] Single-column layout in template.tex
- [ ] Standard section headers: Professional Summary, Core Competencies, Professional Experience, Projects, Education, Certifications
- [ ] No tables, graphics, or embedded images in resume content
- [ ] Text layer must be selectable and copyable (verified via pdftotext -layout)
- [ ] luaLaTeX with `\DocumentMetadata{tagging = on}` for PDF accessibility
- [ ] Ligatures disabled: `\defaultfontfeatures{Ligatures=NoCommon}`

---

## 10. Configuration

### Environment Variables
| Variable | Default | Purpose |
|----------|---------|---------|
| `FREELLM_URL` | `http://localhost:3001/v1` | LLM API endpoint |
| `FREELLM_API_KEY` | (empty) | API bearer token |
| `FREELLM_MODEL` | `auto` | Default model |
| `MOCK_LLM` | (unset) | Set to "1" for deterministic offline tests |
| `ATS_GATE_THRESHOLD` | `35.0` | Minimum baseline score to continue |
| `ATS_GATE_MIN_SIGNAL` | `5.0` | Minimum keywords for valid scoring |
| `STRIKE_MAX_RETRIES` | `3` | LLM API retry count |
| `STRIKE_RETRY_BACKOFF` | `1.5` | Base retry delay in seconds |
| `AI_ENGINE_TIMEOUT` | `240` | LLM API timeout in seconds |
| `AUTOATS_DB` | `jobs.db` | Database path override |
| `AUTOATS_TARGETS` | `targets/` | Output directory override |

### Provider Configuration
`provider_config.json` overrides .env:
```json
{
  "url": "http://localhost:3001/v1",
  "api_key": "your-key",
  "model": "auto"
}
```

### Agent Runtime Configuration
| Setting | Value | Controlled By |
|---------|-------|--------------|
| TB-103 max_skills | 24 | asm_tb103() assembler |
| TB-100 cap | 16 | tb-100.json consumer_policy.cap |
| TB-100 confidence floor | 0.50 | tb-100.json processing_protocol step 6 |
| TB-100 confidence ceiling | 0.92 | tb-100.json hard gate G5 |
| ATS required_weight | 3.0 | ATSScorer.DEFAULT_REQUIRED_WEIGHT |
| ATS preferred_weight | 1.0 | ATSScorer.DEFAULT_PREFERRED_WEIGHT |
| Execution order | [TB-101, TB-100, TB-102, TB-103, TB-104, TB-105] | orchestrator.py EXECUTION_ORDER |

### Domain Tag Map
The `LOCKED_DOMAIN_MAP` in `resume_ingester.py` contains ~70 normalized key → domain tag mappings. Keys are created by stripping all non-alphanumeric characters and lowercasing the source text.

---

## 11. API Reference

### Flask API Endpoints

#### Job Management
| Endpoint | Method | Request | Response |
|----------|--------|---------|----------|
| `/api/jobs` | GET | `?status=NEW&view_mode=pending` | Job list JSON array |
| `/api/approve` | POST | `{"id": 42}` | `{"status":"approved"}` |
| `/api/deny` | POST | `{"id": 42}` | `{"status":"denied"}` |
| `/api/restore` | POST | `{"id": 42}` | `{"status":"restored"}` |
| `/api/boneyard` | POST | `{"id": 42}` | `{"status":"boneyard"}` |
| `/api/blacklist` | POST | `{"term": "spam"}` | `{"status": "blacklisted"}` |
| `/api/get_job_details` | GET | `?id=42` | `{description, skills, url}` |

#### Job Execution
| Endpoint | Method | Request | Response |
|----------|--------|---------|----------|
| `/api/process_job` | POST | `{"id":42, "model":"auto", "temp":0.3}` | `{status, target_dir, baseline_score, final_score, improvement}` |
| `/api/scores` | GET | `?id=42` | `{baseline: {...}, final: {...}}` |

#### Data Management
| Endpoint | Method | Request | Response |
|----------|--------|---------|----------|
| `/api/add_job` | POST | Job JSON object | `{status, id, score}` |
| `/api/import_jobs` | POST | `{"jobs": [...]}` or `[...]` | `{status, stats: {added, skipped, blacklisted}}` |
| `/api/tm-save` | POST | `[{"html":"...", "url":"...", "source":"indeed"}]` | `{status, imported, errors}` |
| `/api/resumes` | GET | — | File list |
| `/api/upload_resume` | POST | Form data with text | `{status, path}` |
| `/api/migrate` | POST | `{"files": ["a.json","b.json"]}` | `{status, stats}` |

#### Configuration
| Endpoint | Method | Request | Response |
|----------|--------|---------|----------|
| `/api/provider` | GET | — | `{url, api_key, model}` (masked key) |
| `/api/provider` | POST | `{"url":"...", "api_key":"...", "model":"auto"}` | `{"status":"saved"}` |
| `/api/models` | GET | — | Model options array |
| `/api/prompts` | GET | — | Prompt names list |
| `/api/prompts` | POST | `{"name":"...", "content":"..."}` | `{"status":"saved"}` |
| `/api/get_prompt_content` | POST | `{"name":"..."}` | `{"content":"..."}` |

#### PDF Generation
| Endpoint | Method | Request | Response |
|----------|--------|---------|----------|
| `/api/generate_pdf` | POST | `{"id":42}` | `{status, path, public_path}` |

### CLI Commands

| Command | Description |
|---------|-------------|
| `python orchestrator.py init-db --db resume.db` | Create schema |
| `python orchestrator.py seed --db resume.db --agents-dir agents` | Load agents |
| `python orchestrator.py ingest-master --db resume.db --master-file master.txt` | Ingest resume |
| `python orchestrator.py add-job --db resume.db --resume-id 1 --jd-file jd.txt` | Add job |
| `python orchestrator.py run-approved --db resume.db` | Run approved jobs |
| `python orchestrator.py status --db resume.db` | Check job status |
| `python orchestrator.py smoke --db resume.db` | Run offline smoke test |

---

## 12. Pipeline Scripts Deep Dive

### 12.1 strike_handler.py — Execution Flow

```
execute_strike(job_id)
  ├─ get_db() → job raw_json, title, company
  ├─ get_target_dir() → targets/<title>_<company>_<job_id>/
  ├─ Load master.txt → master_resume_text
  ├─ run_baseline_ats_score(jd, master, target_dir)
  │   └─ ATSScorer.score_resume_text_vs_jd() → baseline_score.json
  ├─ Strike 1: call_llm(prompt1) → NEON output
  │   └─ parse_neon_output() → {hard_skills, soft_skills, required_priorities, ...}
  │   └─ _build_weighted_keyword_block() → formatted priority block
  ├─ Strikes 2-6: Loop
  │   ├─ Load prompt template
  │   ├─ Inject [INJECT_JD_RECON] placeholder
  │   ├─ call_llm(prompt) → last_output
  │   ├─ extract_json(last_output) → json_payload
  │   └─ _clean_resume_json(json_payload, master_text)
  ├─ Save resume.json
  ├─ run_post_strike_ats_score(json_payload, jd, target_dir)
  │   └─ ATSScorer.score_resume_text_vs_jd() → final_score.json
  ├─ pdf_engine.generate_pdf(job_id) → resume.pdf
  └─ UPDATE jobs SET status='DELIVERED'
```

### 12.2 LLM Calling Strategy

```python
call_llm(prompt, model="auto", temp=0.7)
  ├─ MOCK_LLM=1 → _mock_llm_response() (deterministic fallback)
  ├─ Load provider_config.json (or .env)
  ├─ POST to {url}/chat/completions
  ├─ Retry loop (max STRIKE_MAX_RETRIES=3, backoff STRIKE_RETRY_BACKOFF=1.5s)
  │   ├─ 429/502/503 → retry
  │   └─ Other → break, fall to mock
  ├─ Extract content from choices[0].message.content
  ├─ Try extract_json(content) → if dict, return JSON
  └─ Else return raw text for downstream parsers
```

### 12.3 JSON Extraction Strategy

```python
extract_json(text)
  ├─ Strategy 1: ```json ... ``` fence → json.loads(match.group(1))
  ├─ Strategy 2: first { ... last } → json.loads(cleaned[start:end+1])
  └─ Strategy 3: json.loads(cleaned) direct
```

### 12.4 Contact Overlay Strategy

```python
_clean_resume_json(data, master_text)
  ├─ _extract_contact_from_master(master_text)
  │   ├─ Scan first 15 lines for email, phone, linkedin, github
  │   ├─ Derive name from email handle (known_map or regex)
  │   └─ Fallback: regex full name search
  ├─ Clean all strings: remove ** markers, strip whitespace
  ├─ Check placeholder detection for each field
  └─ Replace placeholder values with real contact info
```

---

## 13. PDF Generation

### 13.1 Pipeline

```
generate_pdf(job_id, db_file=None, resume_data=None, target_dir=None)
  ├─ get_job_data() → target_dir, dir_name, real_title, real_company
  ├─ Load resume.json (or use resume_data param)
  ├─ escape_dict(raw_data) → LaTeX-safe data
  ├─ Jinja2 render template.tex with custom delimiters:
  │   ├─ Block: [* ... *]
  │   ├─ Variable: (( ... ))
  │   └─ Comment: {## ... ##}
  ├─ Write resume.tex to target_dir
  ├─ lualatex -interaction=nonstopmode resume.tex (in target_dir)
  └─ Return {status, path, public_path}
```

### 13.2 Template.tex Structure

**File**: `template.tex` (~80 lines)

| Section | LaTeX Element | Purpose |
|---------|--------------|---------|
| Header | `\begin{center} ... \end{center}` | Name, location, email, phone, links |
| Summary | `\section{Professional Summary}` | 2-3 sentence summary |
| Skills | `\begin{itemize} ... \end{itemize}` | One skill per \item |
| Experience | `\jobheader{company}{dates}{role}{location}` + itemize | Job entries with bullets |
| Projects | `\noindent \textbf{name} \| \textit{role}` + itemize | Project descriptions |
| Education | `\noindent \textbf{degree} \hfill date` | Degree/institution |
| Certifications | `\begin{itemize} ... \end{itemize}` | One cert per \item |

**ATS-Safe Settings**:
- `\documentclass[11pt, letterpaper]{article}` — standard single-column
- `\usepackage[margin=0.75in]{geometry}` — comfortable margins
- `\titleformat{\section}{\large\bfseries\uppercase}{}{0em}{}[\titlerule]` — standard headers with rules
- `\DocumentMetadata{tagging = on}` — PDF accessibility tagging
- `\defaultfontfeatures{Ligatures=NoCommon}` — prevents broken ligature characters (pending addition)

### 13.3 Text Layer Verification

```bash
pdftotext -layout targets/<job>/resume.pdf -
# Should output logical top-to-bottom document with no interleaved columns
```

---

## 14. Domain Tagging System

### 14.1 LOCKED_DOMAIN_MAP

**File**: `resume_ingester.py`, lines ~12-82

~70 normalized entries mapping resume content to domain tags:
- `technology`: Python, Selenium, API, Docker, CI/CD, etc.
- `transportation`: trucking, dispatch, carrier, logistics, TMS, etc.
- `food-service`: kitchen, cook, servsafe, restaurant, etc.
- `operations`: warehouse, inventory, P&L, budget, efficiency
- `sales`: B2B, lead generation, fundraising, collector
- `customer-service`: communication, inquiry, service
- `general`: catch-all for general experience
- `all`: education and contact info always included

### 14.2 Suggest Domains Fallback

When a section doesn't match the locked map, keyword spotting applies:
```python
if any(k in text_lower for k in ["python", "selenium", "api", "docker"]):
    tags.add("technology")
if any(k in text_lower for k in ["truck", "dispatch", "carrier"]):
    tags.add("transportation")
# ... etc.
```

### 14.3 Domain-Filtered Resume Assembly

```python
_assemble_resume_flat(session, resume_id, target_domains)
  ├─ Load all ResumeSection rows for resume
  ├─ Filter: _matches_domain(section, target_domains)
  │   ├─ Section tagged "all" → always included
  │   ├─ Section domains ∩ target_domains → included
  │   └─ No overlap → excluded
  └─ Normalize filtered sections to flat resume schema
```

---

## 15. ATS Scoring Engine

### 15.1 Algorithm

```python
score_resume_text_vs_jd(resume_text, job_desc, implied_skills)
  ├─ Extract keywords from TB-101 recon
  │   ├─ required_priorities → weight=3.0
  │   ├─ preferred_priorities → weight=1.0
  │   └─ hard_skills/domain_keywords/soft_skills → fallback
  ├─ Build corpus from resume: unigrams + bigrams + trigrams
  ├─ For each keyword:
  │   ├─ _keyword_present(kw, corpus) → exact/token/substring/stem match
  │   ├─ If matched: raw_points += weight * priority
  │   └─ If not matched:
  │       ├─ _credit_for_implied(kw, implied_skills)
  │       ├─ ≥0.85 confidence → raw_points += weight * priority * 1.0
  │       ├─ 0.50-0.84 confidence → raw_points += weight * priority * 0.7
  │       └─ <0.50 or absent → missing
  ├─ score = (raw_points / max_points) * 100
  └─ Return {score, matched_keywords, missing_keywords, missing_critical, ...}
```

### 15.2 Keyword Matching

| Match Type | Description |
|------------|-------------|
| Exact token | `kw` in token set |
| Substring | `f" {kw} " in f" {text} "` |
| Word boundary | `re.search(r"\b" + re.escape(nv) + r"\b", text)` |
| Stem heuristic | For 6+ char keywords: prefix stem match |

### 15.3 Output Schema

```json
{
  "score": 77.6,
  "match_ratio": 0.75,
  "matched_keywords": ["Python", "AWS", ...],
  "matched_inferred": ["ServiceNow", "help desk"],
  "missing_keywords": ["Zoom", ...],
  "missing_critical": [],
  "required_keywords": ["Python", "AWS", ...],
  "preferred_keywords": ["Docker", "Kubernetes"],
  "raw_points": 66.8,
  "max_points": 86.0
}
```

---

## 16. Job Import Engine

### 16.1 Normalization Pipeline

```python
normalize_job(record)
  ├─ Extract ID, title, company, location, description, URL
  ├─ _normalize_salary(record) → (annual_pay_int, pay_fmt_string)
  │   ├─ Handle: HOUR → *2080, MONTH → *12, WEEK → *52, BIWEEKLY → *26
  │   └─ Support multiple field naming conventions
  ├─ _calc_freshness(record) → days_since_posted
  ├─ _calculate_score(job, tags_db) → relevance score (0-100)
  │   ├─ +10 per matching qualification/skill tag
  │   ├─ +5 per matching benefit tag
  │   ├─ -30 per denied tag
  │   ├─ +15 for senior/architect titles
  │   └─ -10 for junior/entry titles
  ├─ Blacklist check on title/company
  └─ Return canonical {id, title, company, score, raw_json, status}
```

### 16.2 Source Compatibility

| Source | Format | Supported |
|--------|--------|-----------|
| Indeed (userscript) | HTML + JSON | Yes (via `/api/tm-save`) |
| Apify | JSON Array | Yes (via `/api/import_jobs`) |
| LinkedIn | JSON | Yes (partial) |
| Manual | JSON Object | Yes (via `/api/add_job`) |
| CSV/Text | N/A | No (requires conversion) |

---

## 17. Prompts

### 17.1 Prompt Template System

All prompts use the `[INJECT_JD_RECON]` placeholder for keyword block injection. The placeholder is replaced by `_build_weighted_keyword_block()` with a structured priority block.

### 17.2 Prompt Evolution

| Prompt | Version | Key Features |
|--------|---------|--------------|
| prompt1 | JD recon | Extract hard/soft/domain/gatekeeper, priority scoring 1-10 |
| prompt2 | Summary | 2-3 sentence rewrite with TOP keywords, metric from resume |
| prompt3 | Skills | Reorder by priority, group related skills |
| prompt4 | Projects/Edu | Gatekeeper scan, project keyword weaving, quantification |
| prompt5 | Final Polish | 6-strike pipeline: keyword integration, metrics, ATS optimization |

### 17.3 Prompt Variables

| Variable | Source |
|----------|--------|
| `{{RESUME_TEXT}}` | master.txt content |
| `{{RESUME_MD}}` | Output from previous strike |
| `{{JOB_DESCRIPTION}}` | Job description text |
| `{{WEIGHTED_KEYWORD_BLOCK}}` | Generated from TB-101 output |
| `{{RESUME_JSON}}` | Previous agent output JSON |
| `{{RESUME_FLAT}}` | Normalized flat resume |
| `{{TB_101_OUTPUT}}` | TB-101 recon output |

---

## 18. Template & Rendering

### 18.1 LaTeX Template (template.tex)

**Engine**: luaLaTeX with `\DocumentMetadata{tagging=on}`
**Font**: TeX Gyre Heros (11pt)
**Margins**: 0.75in all sides
**Section Format**: Uppercase, bold, with horizontal rule
**Custom Command**: `\jobheader{company}{dates}{role}{location}` — two-column job header

**Pending ATS Fixes** (not yet applied):
- Add `\defaultfontfeatures{Ligatures=NoCommon}` to prevent broken ligature characters
- Verify output via `pdftotext -layout` confirms top-to-bottom reading order

### 18.2 Jinja2 Custom Delimiters

| Delimiter | Purpose |
|-----------|---------|
| `[* for x in y *]` | Loop block start |
| `[* endfor *]` | Loop block end |
| `[* if x *] ... [* endif *]` | Conditional block |
| `(( variable ))` | Variable interpolation |
| `{## comment ##}` | Comment |

### 18.3 Text Escaping

| LaTeX Special Char | Escape |
|-------------------|--------|
| `&` | `\&` |
| `%` | `\%` |
| `$` | `\$` |
| `#` | `\#` |
| `_` | `\_` |
| `{` | `\{` |
| `}` | `\}` |
| `~` | `\textasciitilde{}` |
| `^` | `\textasciicircum{}` |
| `\` | `\textbackslash{}` |

---

## 19. Changelog

### v1.0 — Current Release
| Component | Change | Rationale |
|-----------|--------|----------|
| TB-100 | Difficulty-based inference protocol | Better implied skill accuracy; replaces pure semantic matching |
| TB-100 | Cap raised from 8 to 16 | More inferred skills = higher coverage |
| TB-100 | Exact JD keyword matching gate | Prevents paraphrasing; outputs must match JD verbatim |
| TB-100 | Exemplar expanded to 31 real examples | Better few-shot guidance for LLM |
| TB-102/TB-103/TB-104/TB-105 | Output contracts padded | Accommodates extra fields (location, adaptation_warnings, inferred_skills_used) |
| ATS Scorer | `_credit_for_implied()` method | Partial credit (0.7x) for inferred skills at 0.50-0.84 confidence |
| Orchestrator | TB-100 inserted in pipeline execution order | Inference runs before skills/review agents |
| template.tex | LuaLaTeX with semantic tagging | ATS-compatible PDF with accessibility |

### v0.x — Legacy (strike_handler.py pipeline)
| Component | Change |
|-----------|--------|
| Pipeline | 5-strike markdown pipeline (prompts 1-5) |
| Scoring | Baseline + final ATS score, no inferred skill credit |
| PDF | LuaLaTeX generation via pdf_engine.py |
| UI | Indeed-clone camouflage interface |
| Import | Scraped JSON processing via migration_engine.py |

---

*End of TITAN MANUAL — Auto-ATS v1.0*
