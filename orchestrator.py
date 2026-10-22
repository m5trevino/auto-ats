#!/usr/bin/env python3
"""
orchestrator.py — Resume Strike Team pipeline runner
SQLModel/SQLite + jsonschema validation loop. Zero LLM chain drift:
one API call per agent, one agent_runs row per strike, resume from any break.

Usage:
  python orchestrator.py init-db    --db resume.db
  python orchestrator.py seed       --db resume.db --agents-dir ./agents
  python orchestrator.py ingest-master --db resume.db --master-file master.txt
  python orchestrator.py add-job    --db resume.db --resume-id 1 --jd-file jd.txt
  python orchestrator.py run-approved --db resume.db
  python orchestrator.py status     --db resume.db
  python orchestrator.py smoke      --db resume.db
"""

import argparse
import hashlib
import json
import os
import re
import sys
import time
from datetime import datetime, timezone
from typing import Any, Callable, Dict, List, Optional

from sqlalchemy import Column, JSON, select
from sqlmodel import Field, Session, SQLModel, create_engine

# Reuse new domain-tagged ingester.
import resume_ingester as _ingester

# Make pipeline-scripts importable so we can reuse the existing FreeLLM wiring.
_pipeline_scripts_dir = os.path.normpath(
    os.path.join(os.path.dirname(__file__), "pipeline-scripts")
)
if _pipeline_scripts_dir not in sys.path:
    sys.path.insert(0, _pipeline_scripts_dir)

try:
    from strike_handler import call_llm as _strike_call_llm
except Exception as _import_err:  # noqa: F841
    _strike_call_llm = None

try:
    import jsonschema  # type: ignore
    _HAVE_JSONSCHEMA = True
except ImportError:
    _HAVE_JSONSCHEMA = False

# Reuse existing PDF engine and ATS scorer.
try:
    import pdf_engine
    _PDF_ENGINE = pdf_engine
except Exception as _pdf_err:  # noqa: F841
    _PDF_ENGINE = None

try:
    import ats_scorer
except Exception as _ats_err:  # noqa: F841
    ats_scorer = None

EXECUTION_ORDER = ["TB-101", "TB-100", "TB-102", "TB-103", "TB-104", "TB-105"]

# ---------------------------------------------------------------------------
# SQLModel result helpers
# ---------------------------------------------------------------------------

def _first(result) -> Any:
    """Return the first row as a model instance.

    SQLModel/SQLAlchemy sometimes returns a Row tuple; unwrap it if needed."""
    row = result.first()
    if row is None:
        return None
    if hasattr(row, "__table__"):
        return row
    return row[0] if row else None


def _all(result) -> List[Any]:
    """Return all rows as model instances, unwrapping Row tuples if needed."""
    rows = result.all()
    if rows and not hasattr(rows[0], "__table__"):
        return [r[0] for r in rows]
    return rows


# ---------------------------------------------------------------------------
# MODELS
# ---------------------------------------------------------------------------

class Agent(SQLModel, table=True):
    """Agent spec loaded from tb-*.json files. The DB is the runtime source."""
    __tablename__ = "agents"
    id: Optional[int] = Field(default=None, primary_key=True)
    agent_id: str = Field(index=True, unique=True)
    name: str
    version: str = "1.0.0"
    classification: str = ""
    identity: str = ""
    processing_protocol: list = Field(default_factory=list, sa_column=Column(JSON))
    input_contract: dict = Field(default_factory=dict, sa_column=Column(JSON))
    output_contract: dict = Field(default_factory=dict, sa_column=Column(JSON))
    hard_gates: list = Field(default_factory=list, sa_column=Column(JSON))
    error_states: list = Field(default_factory=list, sa_column=Column(JSON))
    validation: dict = Field(default_factory=dict, sa_column=Column(JSON))
    type_map: dict = Field(default_factory=dict, sa_column=Column(JSON))
    canonical_map: dict = Field(default_factory=dict, sa_column=Column(JSON))
    exemplar: dict = Field(default_factory=dict, sa_column=Column(JSON))
    input_payload: dict = Field(default_factory=dict, sa_column=Column(JSON))
    is_active: bool = True


class Resume(SQLModel, table=True):
    """Top-level resume container. The ingester parses master.txt into
    normalized tables and keeps the original raw_text for reference."""
    __tablename__ = "resumes"
    id: Optional[int] = Field(default=None, primary_key=True)
    name: str = ""
    raw_text: str = ""
    parsed_json: dict = Field(default_factory=dict, sa_column=Column(JSON))
    is_active: bool = True
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))


class ResumeHeader(SQLModel, table=True):
    __tablename__ = "resume_headers"
    id: Optional[int] = Field(default=None, primary_key=True)
    resume_id: int = Field(index=True)
    name: str = ""
    email: str = ""
    phone: str = ""
    linkedin: str = ""
    github: str = ""
    location: str = ""
    contact_info: str = ""
    summary: str = ""


class ResumeExperience(SQLModel, table=True):
    __tablename__ = "resume_experiences"
    id: Optional[int] = Field(default=None, primary_key=True)
    resume_id: int = Field(index=True)
    company: str = ""
    role: str = ""
    dates: str = ""
    location: str = ""
    bullets: list = Field(default_factory=list, sa_column=Column(JSON))
    sort_order: int = 0


class ResumeSkill(SQLModel, table=True):
    __tablename__ = "resume_skills"
    id: Optional[int] = Field(default=None, primary_key=True)
    resume_id: int = Field(index=True)
    skill: str = Field(index=True)
    category: str = ""
    sort_order: int = 0


class ResumeProject(SQLModel, table=True):
    __tablename__ = "resume_projects"
    id: Optional[int] = Field(default=None, primary_key=True)
    resume_id: int = Field(index=True)
    name: str = ""
    role: str = ""
    description: str = ""
    bullets: list = Field(default_factory=list, sa_column=Column(JSON))
    sort_order: int = 0


class ResumeEducation(SQLModel, table=True):
    __tablename__ = "resume_education"
    id: Optional[int] = Field(default=None, primary_key=True)
    resume_id: int = Field(index=True)
    degree: str = ""
    institution: str = ""
    location: str = ""
    date: str = ""
    sort_order: int = 0


class ResumeCertification(SQLModel, table=True):
    __tablename__ = "resume_certifications"
    id: Optional[int] = Field(default=None, primary_key=True)
    resume_id: int = Field(index=True)
    name: str = ""
    sort_order: int = 0


class ResumeSection(SQLModel, table=True):
    """Domain-tagged resume content. Each row is a piece of resume content
    that can be selectively included based on target job domain."""
    __tablename__ = "resume_sections"
    id: Optional[int] = Field(default=None, primary_key=True)
    resume_id: int = Field(index=True)
    section_type: str = Field(index=True)  # summary, skill, experience, project, education, certification, contact
    sort_order: int = 0
    domains: list = Field(default_factory=list, sa_column=Column(JSON))

    # Content fields (used depending on section_type)
    title: str = ""          # skill name, job title, project name, certification name
    subtitle: str = ""      # company, institution
    location: str = ""
    dates: str = ""
    body_text: str = ""     # summary text, project description, bullet text
    bullets: list = Field(default_factory=list, sa_column=Column(JSON))
    extra: dict = Field(default_factory=dict, sa_column=Column(JSON))


class Job(SQLModel, table=True):
    __tablename__ = "jobs"
    id: Optional[int] = Field(default=None, primary_key=True)
    resume_id: int = Field(index=True)
    raw_jd_text: str = ""
    status: str = Field(default="APPROVED", index=True)
    target_domains: list = Field(default_factory=list, sa_column=Column(JSON))
    allow_inferred: bool = True
    error: Optional[str] = None
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))


class AgentRun(SQLModel, table=True):
    __tablename__ = "agent_runs"
    id: Optional[int] = Field(default=None, primary_key=True)
    job_id: int = Field(index=True)
    agent_id: str = Field(index=True)
    seq: int
    input_json: str = ""
    input_hash: str = ""
    output_json: Optional[str] = None
    status: str = Field(default="QUEUED", index=True)
    error: Optional[str] = None
    warnings: list = Field(default_factory=list, sa_column=Column(JSON))
    tokens_in: int = 0
    tokens_out: int = 0
    latency_ms: int = 0
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    finished_at: Optional[datetime] = None


# ---------------------------------------------------------------------------
# LLM SEAM — reuse existing FreeLLM/OpenAI-compatible wiring
# ---------------------------------------------------------------------------

def _estimate_tokens(text: str) -> int:
    """Very rough token estimate (≈ 4 chars/token for English + JSON)."""
    return max(1, len(text) // 4)


_RESUME_SCHEMA_KEYS = (
    "name", "email", "phone", "linkedin", "github", "contact_info",
    "summary", "skills", "experience", "projects", "education", "certifications",
)


def _mock_llm_for_agent(agent_id: str, payload: dict) -> str:
    """Deterministic mock responses per agent so smoke tests work offline.

    Each agent returns only the fields in its output_contract — not the full resume.
    Agents TB-102/TB-103/TB-104/TB-105 receive full resume via resume_json or resume_md."""
    resume = payload.get("resume_json", {}) if isinstance(payload.get("resume_json"), dict) else {}

    # TB-105 receives resume_md (JSON string) — parse it to get the resume dict
    if agent_id == "TB-105" and not resume:
        resume_md = payload.get("resume_md", "")
        if resume_md:
            try:
                resume = json.loads(resume_md)
            except (json.JSONDecodeError, TypeError):
                resume = {}

    # Ensure resume has full schema keys (for pass-through agents)
    for key in _RESUME_SCHEMA_KEYS:
        if key not in resume:
            resume[key] = [] if key in ("skills", "experience", "projects", "education", "certifications") else ""

    if agent_id == "TB-101":
        return json.dumps({
            "hard_skills": ["Python", "AWS", "Docker"],
            "soft_skills": ["Communication", "Leadership"],
            "domain_keywords": ["SaaS", "Logistics"],
            "gatekeeper_credentials": ["AWS Solutions Architect"],
            "required_priorities": [
                {"keyword": "Python", "priority": 10, "mention_count": 3},
                {"keyword": "AWS", "priority": 9, "mention_count": 2},
            ],
            "preferred_priorities": [
                {"keyword": "Docker", "priority": 4, "mention_count": 1},
            ],
        })

    if agent_id == "TB-100":
        return json.dumps({
            "implied_skills": [
                {"skill": "scripting", "confidence": 0.85, "evidence": "Python", "basis": "skill_derivation"},
                {"skill": "deployment", "confidence": 0.70, "evidence": "AWS", "basis": "domain_transfer"},
            ]
        })

    if agent_id == "TB-102":
        resume["summary"] = "Systems architect with deep Python and AWS experience building resilient SaaS and logistics platforms."
        return json.dumps(resume)

    if agent_id == "TB-103":
        resume["skills"] = ["Python", "AWS", "Docker", "Kubernetes", "PostgreSQL", "Communication"]
        return json.dumps(resume)

    if agent_id == "TB-104":
        if resume.get("projects"):
            for p in resume["projects"]:
                desc = p.get("description", "")
                if "Python" not in desc:
                    p["description"] = (desc + " Built with Python and AWS.").strip()
        return json.dumps(resume)

    if agent_id == "TB-105":
        for exp in resume.get("experience", []):
            bullets = exp.get("bullets", [])
            if not bullets or not any(ch.isdigit() for ch in " ".join(bullets)):
                exp.setdefault("bullets", []).append("Improved throughput by 25% through system optimization.")
        resume.setdefault("polish_warnings", [])
        return json.dumps(resume)

    return json.dumps(resume)


def call_llm(agent_id: str, prompt: str, payload: dict) -> tuple[str, int, int]:
    """Single-agent API call. Returns (raw_text, tokens_in, tokens_out).

    Uses the existing strike_handler.call_llm wiring when available.
    Set MOCK_LLM=1 env var for deterministic offline smoke tests.
    One call per agent — never chain conversations across strikes."""
    if os.getenv("MOCK_LLM"):
        raw = _mock_llm_for_agent(agent_id, payload)
        return raw, _estimate_tokens(prompt), _estimate_tokens(raw)

    if _strike_call_llm is None:
        raise RuntimeError(
            "strike_handler.call_llm could not be imported. "
            "Set MOCK_LLM=1 for offline tests or fix the import path."
        )

    raw = _strike_call_llm(prompt, model="auto", temp=0.7)
    return raw, _estimate_tokens(prompt), _estimate_tokens(raw)


# ---------------------------------------------------------------------------
# PROMPT RENDERING
# ---------------------------------------------------------------------------

def render_prompt(agent: Agent, payload: dict) -> str:
    parts = [
        f"MACHINE TALK — {agent.agent_id}: {agent.name}",
        f"VERSION: {agent.version}",
        f"CLASSIFICATION: {agent.classification}",
        "",
        "IDENTITY",
        agent.identity,
        "",
        "PROCESSING PROTOCOL — execute in exact order. Do not skip. Do not reorder.",
        json.dumps(agent.processing_protocol, indent=1),
        "",
        "HARD GATES",
        json.dumps(agent.hard_gates, indent=1),
        "",
        "ERROR STATES",
        json.dumps(agent.error_states, indent=1),
        "",
        "TYPE_MAP",
        json.dumps(agent.type_map, indent=1),
        "",
        "VALIDATION",
        json.dumps(agent.validation, indent=1),
        "",
        "OUTPUT CONTRACT",
        json.dumps(agent.output_contract, indent=1),
        "",
        "EXEMPLAR",
        json.dumps(agent.exemplar, indent=1),
        "",
        "INPUT_PAYLOAD",
        json.dumps(payload, indent=1),
        "",
        "Respond with the OUTPUT CONTRACT object as raw JSON only. "
        "No markdown fences. No prose. No commentary before or after the JSON.",
    ]
    return "\n".join(parts)


# ---------------------------------------------------------------------------
# OUTPUT PARSING + VALIDATION
# ---------------------------------------------------------------------------

_FENCE_RE = re.compile(r"^```(?:json)?\s*|\s*```$", re.IGNORECASE | re.MULTILINE)
_BANNED_HTML_RE = re.compile(r"<(table|tr|td|th|img|div|span|html|br)\b", re.IGNORECASE)


def parse_json_output(raw: str) -> dict:
    text = raw.strip()
    text = _FENCE_RE.sub("", text).strip()
    start, end = text.find("{"), text.rfind("}")
    if start == -1 or end == -1 or end <= start:
        raise ValueError("no JSON object found in model output")
    return json.loads(text[start:end + 1])


class _MiniValidator:
    """Fallback validator covering the subset of JSON Schema these contracts use."""

    def validate(self, data, schema, path="$") -> List[str]:
        errs: List[str] = []
        t = schema.get("type")
        py_t = {"object": dict, "array": list, "string": str,
                "integer": int, "number": (int, float), "boolean": bool}.get(t)
        if py_t and not isinstance(data, py_t):
            return [f"{path}: expected {t}, got {type(data).__name__}"]
        if t == "integer" and isinstance(data, bool):
            return [f"{path}: expected integer, got boolean"]
        if t == "object":
            for req in schema.get("required", []):
                if req not in data:
                    errs.append(f"{path}: missing required field '{req}'")
            props = schema.get("properties", {})
            for k, sub in props.items():
                if k in data:
                    errs += self.validate(data[k], sub, f"{path}.{k}")
            if schema.get("additionalProperties") is False:
                for k in data:
                    if k not in props:
                        errs.append(f"{path}: unexpected field '{k}'")
        if t == "array" and "items" in schema:
            for i, item in enumerate(data):
                errs += self.validate(item, schema["items"], f"{path}[{i}]")
        if t in ("integer", "number"):
            if "minimum" in schema and data < schema["minimum"]:
                errs.append(f"{path}: {data} < minimum {schema['minimum']}")
            if "maximum" in schema and data > schema["maximum"]:
                errs.append(f"{path}: {data} > maximum {schema['maximum']}")
        return errs


_MINI = _MiniValidator()


def validate_against_contract(agent: Agent, data: dict) -> List[str]:
    errors: List[str] = []
    contract = agent.output_contract or {}
    if _HAVE_JSONSCHEMA:
        try:
            jsonschema.validate(data, contract)
        except jsonschema.ValidationError as e:
            errors.append(str(e.message))
    else:
        errors += _MINI.validate(data, contract)
    v = agent.validation or {}
    if v.get("no_tables_or_html") and isinstance(data, dict):
        blob = json.dumps(data)
        if _BANNED_HTML_RE.search(blob):
            errors.append("validation: tables/HTML detected")
    return errors


def extract_warnings(data: dict) -> List[str]:
    """adaptation_warnings and polish_warnings are degradations, not failures."""
    out: List[str] = []
    for key in ("adaptation_warnings", "polish_warnings"):
        val = data.get(key)
        if isinstance(val, list):
            out += [str(x) for x in val]
    return out


# ---------------------------------------------------------------------------
# INPUT ASSEMBLERS
# ---------------------------------------------------------------------------

def get_last_output(session: Session, job_id: int, agent_id: str) -> dict:
    run = _first(
        session.exec(
            select(AgentRun)
            .where(AgentRun.job_id == job_id, AgentRun.agent_id == agent_id,
                   AgentRun.status == "SUCCEEDED")
            .order_by(AgentRun.seq.desc())
        )
    )
    if run is None or not run.output_json:
        raise RuntimeError(f"no SUCCEEDED output for {agent_id} on job {job_id}")
    return json.loads(run.output_json)


def _matches_domain(section: ResumeSection, target_domains: List[str]) -> bool:
    """Return True if a section's domains overlap with the requested target domains.

    Sections tagged with 'all' are always included.
    """
    if not target_domains:
        return True
    section_domains = set(section.domains or [])
    if "all" in section_domains:
        return True
    targets = set(target_domains)
    return bool(section_domains & targets)


def _normalize_skills(skills: List[Any]) -> List[str]:
    """Flatten skill dicts or strings into a list of skill names."""
    out: List[str] = []
    for s in skills:
        if isinstance(s, dict):
            out.append(str(s.get("skill", s)))
        else:
            out.append(str(s))
    return out


def _normalize_resume_data(data: dict) -> dict:
    """Normalize a domain resume JSON into the flat TB resume schema."""
    contact = data.get("contact", {})
    flat = {
        "name": contact.get("name", data.get("name", "")),
        "email": contact.get("email", data.get("email", "")),
        "phone": contact.get("phone", data.get("phone", "")),
        "linkedin": contact.get("linkedin", data.get("linkedin", "")),
        "github": contact.get("github", data.get("github", "")),
        "location": contact.get("location", data.get("location", "")),
        "contact_info": data.get("contact_info", ""),
        "summary": data.get("summary", ""),
        "skills": _normalize_skills(data.get("skills", [])),
        "experience": data.get("experience", []),
        "projects": data.get("projects", []),
        "education": data.get("education", []),
        "certifications": data.get("certifications", []),
    }
    return flat


def assemble_resume_flat(session: Session, resume_id: int, target_domains: Optional[List[str]] = None) -> dict:
    """Build the full flat resume JSON from the Resume.parsed_json domain resume.

    Domain resumes are stored as complete JSON objects; this function normalizes
    them into the flat schema expected by the strike-team agents.
    """
    resume = session.get(Resume, resume_id)
    if resume is None:
        raise RuntimeError(f"resume {resume_id} not found")

    return _normalize_resume_data(resume.parsed_json or {})


def _kw(item: Any) -> str:
    return item["keyword"] if isinstance(item, dict) else str(item)


def _prio(item: Any) -> int:
    return int(item.get("priority", 5)) if isinstance(item, dict) else 5


def render_weighted_block(recon: dict) -> str:
    """TB-101 recon → formatted priority block for TB-105."""
    all_items = list(recon.get("required_priorities", [])) + list(recon.get("preferred_priorities", []))

    def tier(lo: int, hi: int) -> List[str]:
        return [_kw(i) for i in all_items if lo <= _prio(i) <= hi]

    top5 = [_kw(i) for i in sorted(all_items, key=_prio, reverse=True)[:5]]
    return "\n".join([
        "REQUIRED (Priority 8-10): " + ", ".join(tier(8, 10)),
        "HIGH PRIORITY (Priority 5-7): " + ", ".join(tier(5, 7)),
        "PREFERRED (Priority 1-4): " + ", ".join(tier(1, 4)),
        "TOP 5 MUST-HAVES: " + ", ".join(top5),
    ])


def asm_tb101(session: Session, job: Job) -> dict:
    return {
        "resume_text": json.dumps(assemble_resume_flat(session, job.resume_id)),
        "job_description": job.raw_jd_text,
    }


def _jd_recon(session: Session, job: Job) -> dict:
    return get_last_output(session, job.id, "TB-101")


def _implied_skills(session: Session, job: Job) -> list:
    """Return TB-100 implied skills, or empty list if inference is disabled."""
    if not job.allow_inferred:
        return []
    tb100 = get_last_output(session, job.id, "TB-100")
    if not isinstance(tb100, dict):
        return []
    return tb100.get("implied_skills", []) or []


def asm_tb100(session: Session, job: Job) -> dict:
    return {
        "resume_flat": assemble_resume_flat(session, job.resume_id),
        "jd_recon": _jd_recon(session, job),
    }


def asm_tb102(session: Session, job: Job) -> dict:
    return {
        "resume_json": assemble_resume_flat(session, job.resume_id),
        "job_description": job.raw_jd_text,
        "jd_recon": _jd_recon(session, job),
    }


def asm_tb103(session: Session, job: Job) -> dict:
    return {
        "resume_json": get_last_output(session, job.id, "TB-102"),
        "job_description": job.raw_jd_text,
        "jd_recon": _jd_recon(session, job),
        "max_skills": 24,
        "implied_skills": _implied_skills(session, job),
    }


def asm_tb104(session: Session, job: Job) -> dict:
    return {
        "resume_json": get_last_output(session, job.id, "TB-103"),
        "job_description": job.raw_jd_text,
        "jd_recon": _jd_recon(session, job),
    }


def asm_tb105(session: Session, job: Job) -> dict:
    recon = _jd_recon(session, job)
    return {
        "resume_md": json.dumps(get_last_output(session, job.id, "TB-104")),
        "job_description": job.raw_jd_text,
        "weighted_keyword_block": render_weighted_block(recon),
        "implied_skills": _implied_skills(session, job),
    }


ASSEMBLERS: Dict[str, Callable[[Session, Job], dict]] = {
    "TB-101": asm_tb101,
    "TB-100": asm_tb100,
    "TB-102": asm_tb102,
    "TB-103": asm_tb103,
    "TB-104": asm_tb104,
    "TB-105": asm_tb105,
}


# ---------------------------------------------------------------------------
# PIPELINE RUNNER
# ---------------------------------------------------------------------------

def get_agent(session: Session, agent_id: str) -> Agent:
    agent = _first(
        session.exec(
            select(Agent).where(Agent.agent_id == agent_id, Agent.is_active == True)  # noqa: E712
        )
    )
    if agent is None:
        raise RuntimeError(f"agent {agent_id} not found or inactive — run seed first")
    return agent


def _target_dir(job: Job, resume: Resume) -> str:
    """Return a stable target directory path for job artifacts."""
    from pdf_engine import sanitize_filename
    title = sanitize_filename(job.raw_jd_text.split("\n", 1)[0].strip())
    if not title:
        title = f"job_{job.id}"
    name = sanitize_filename(resume.name) if resume else "resume"
    path = os.path.join("targets", f"{title}_{name}_{job.id}")
    os.makedirs(path, exist_ok=True)
    return path


def _flatten_resume_to_text(resume_data: dict) -> str:
    """Flatten a resume JSON dict into searchable text for ATS scoring."""
    parts: List[str] = []
    if resume_data.get("summary"):
        parts.append(str(resume_data["summary"]))
    skills = resume_data.get("skills", [])
    if isinstance(skills, list):
        parts.append(" ".join(str(s.get("skill", s)) if isinstance(s, dict) else str(s) for s in skills))
    for exp in resume_data.get("experience", []):
        parts.append(str(exp.get("company", "")))
        parts.append(str(exp.get("role", "")))
        for bullet in exp.get("bullets", []):
            parts.append(str(bullet))
    for proj in resume_data.get("projects", []):
        parts.append(str(proj.get("name", "")))
        parts.append(str(proj.get("description", "")))
        for bullet in proj.get("bullets", []):
            parts.append(str(bullet))
    for edu in resume_data.get("education", []):
        parts.append(str(edu.get("degree", "")))
        parts.append(str(edu.get("institution", "")))
    for cert in resume_data.get("certifications", []):
        parts.append(str(cert))
    return " ".join(p for p in parts if p)


def _run_ats_scores(job: Job, resume: Resume, final_data: dict, target_dir: str, session: Session) -> None:
    """Compute baseline and final ATS scores using TB-101 recon and save them."""
    recon = get_last_output(session, job.id, "TB-101")
    if not recon:
        print("[!] no TB-101 recon available; skipping ATS scoring")
        return
    if ats_scorer is None:
        print("[!] ats_scorer not available; skipping ATS scoring")
        return

    scorer = ats_scorer.ATSScorer(recon)

    implied = _implied_skills(session, job) if job.allow_inferred else []

    baseline_result = scorer.score_resume_text_vs_jd(
        resume.raw_text or "", job.raw_jd_text, implied_skills=implied
    )
    scorer.save_baseline_score(baseline_result, target_dir)
    baseline_score = baseline_result.get("score", 0.0)

    final_text = _flatten_resume_to_text(final_data)
    final_result = scorer.score_resume_text_vs_jd(
        final_text, job.raw_jd_text, implied_skills=implied
    )
    scorer.save_final_score(final_result, target_dir, baseline_score=baseline_score)

    improvement = final_result.get("score", 0.0) - baseline_score
    print(f"[ATS] {baseline_score:.1f} → {final_result.get('score', 0.0):.1f} "
          f"({('+' if improvement >= 0 else '')}{improvement:.1f})")


def _generate_pdf_for_job(job: Job, final_data: dict, target_dir: str) -> Optional[str]:
    """Generate a PDF for the final resume and return the PDF path."""
    if _PDF_ENGINE is None:
        print("[!] pdf_engine not available; skipping PDF generation")
        return None

    result = _PDF_ENGINE.generate_pdf(
        job.id,
        resume_data=final_data,
        target_dir=target_dir,
    )
    if result.get("status") == "success":
        pdf_path = result.get("path") or os.path.join(target_dir, "resume.pdf")
        print(f"[PDF] generated {pdf_path}")
        return pdf_path
    print(f"[!] PDF generation failed: {result.get('message')}")
    return None


def _normalize_date(date_str: str) -> str:
    """Convert common date strings to ATS-friendly MM/YYYY - MM/YYYY format."""
    if not date_str:
        return ""
    # Strip en-dash, em-dash, hyphen, and surrounding spaces
    parts = re.split(r"\s*[-–—]\s*", date_str.strip())
    if len(parts) != 2:
        return date_str
    start, end = parts

    def convert(part: str) -> str:
        p = part.strip().lower()
        if p in ("present", "current", "now"):
            return "Present"
        # MM/YYYY or M/YYYY
        m = re.match(r"^(\d{1,2})/(\d{4})$", p)
        if m:
            return f"{int(m.group(1)):02d}/{m.group(2)}"
        # Month YYYY
        try:
            from datetime import datetime
            dt = datetime.strptime(p, "%B %Y")
            return dt.strftime("%m/%Y")
        except Exception:
            pass
        try:
            from datetime import datetime
            dt = datetime.strptime(p, "%b %Y")
            return dt.strftime("%m/%Y")
        except Exception:
            pass
        return part.strip()

    return f"{convert(start)} - {convert(end)}"


def _post_process_resume(resume_data: dict, recon: dict) -> dict:
    """Apply ATS cleanup rules to the generated resume before PDF/JSON output."""
    data = json.loads(json.dumps(resume_data))  # deep copy

    # 0. Fix LLM tokenizer artifacts — merged words like "Reducedmanual" → "Reduced manual"
    data = _fix_merged_words(data)

    # 0b. Reorder experience by JD relevance (code-level enforcement, not prompt)
    data["experience"] = _score_and_reorder_experience(data.get("experience", []), recon)

    # 1. Normalize dates
    for exp in data.get("experience", []):
        exp["dates"] = _normalize_date(exp.get("dates", ""))

    # 2. Drop experience entries with no bullets and no useful dates/location
    data["experience"] = [
        exp for exp in data.get("experience", [])
        if (exp.get("bullets") and any(b.strip() for b in exp.get("bullets", [])))
        or re.search(r"20\d{2}|Present", exp.get("dates", ""))
    ]

    # 3. Drop projects that share no keywords with the JD recon
    recon_kws = set()
    for key in ("required_priorities", "preferred_priorities", "hard_skills", "soft_skills", "domain_keywords"):
        for item in recon.get(key, []):
            if isinstance(item, dict):
                recon_kws.add(_normalize(item.get("keyword", "")))
            else:
                recon_kws.add(_normalize(str(item)))

    def text_from_project(p: dict) -> str:
        parts = [str(p.get("name", "")), str(p.get("description", "")), str(p.get("role", ""))]
        parts += [str(b) for b in p.get("bullets", [])]
        return " ".join(parts)

    filtered_projects = []
    for p in data.get("projects", []):
        text = _normalize(text_from_project(p))
        if any(kw in text for kw in recon_kws if len(kw) > 2):
            filtered_projects.append(p)
    data["projects"] = filtered_projects

    # 4. Cap skills to top 15 by JD relevance
    jd_skills = recon_kws
    skills = data.get("skills", [])
    scored = []
    for skill in skills:
        ns = _normalize(skill)
        match_score = sum(1 for kw in jd_skills if kw in ns or ns in kw)
        scored.append((match_score, skill))
    scored.sort(key=lambda x: (-x[0], x[1]))
    data["skills"] = [s for _, s in scored[:15]]

    # 5. Ensure education has a placeholder date if missing
    for edu in data.get("education", []):
        if not edu.get("date"):
            edu["date"] = ""

    return data


# LLM tokenizer artifacts: when the model outputs JSON, certain word boundaries
# are lost (e.g. "Reducedmanual" instead of "Reduced manual"). This module
# catches them and splits them back. It runs on every string in the resume JSON
# before the file is written to disk.
#
# Patterns are ordered: longest/most-specific first so they don't get partially
# matched by shorter patterns.
_TOKEN_MERGE_PATTERNS = [
    # Common verb+word merges (sorted longest first for greedy matching)
    (r"Streamlinedtroubleshooting", r"Streamlined troubleshooting"),
    (r"Supportedreliable", r"Supported reliable"),
    (r"Implementederror", r"Implemented error"),
    (r"Acceleratedonboarding", r"Accelerated onboarding"),
    (r"Boostedoperational", r"Boosted operational"),
    (r"ImplementedClaude", r"Implemented Claude"),
    (r"Providedactionable", r"Provided actionable"),
    (r"Reducedmanual", r"Reduced manual"),
    (r"Cutserver", r"Cut server"),
    (r"Improvedon", r"Improved on"),
    (r"Elevatedon", r"Elevated on"),
    (r"Reducedfuel", r"Reduced fuel"),
    (r"Enabledone", r"Enabled one"),
    (r"Createda", r"Created a"),
    (r"Earneda", r"Earned a"),
    (r"Increasednet", r"Increased net"),
    (r"Generated\$", r"Generated $"),
    (r"Generated1\.\d", r"Generated 1."),
]


def _fix_merged_words(data: object) -> object:
    """Recursively clean merged-words and invisible Unicode in all string values."""
    if isinstance(data, dict):
        return {k: _fix_merged_words(v) for k, v in data.items()}
    if isinstance(data, list):
        return [_fix_merged_words(item) for item in data]
    if isinstance(data, str):
        return _split_merged(data)
    return data


def _split_merged(text: str) -> str:
    """Apply merge-fix patterns, camelCase split, and Unicode cleanup."""
    # 1. Strip invisible Unicode formatting chars BEFORE any regex work
    #    U+2009 thin space, U+202F narrow no-break space, U+2002 en space,
    #    U+2003 em space, U+200B zero-width space, U+00AD soft hyphen
    text = re.sub(r"[\u2009\u202f\u2002\u2003\u200b]", " ", text)
    text = text.replace("\u00ad", "")

    # 2. Specific merge-split patterns (longest first)
    for pattern, replacement in _TOKEN_MERGE_PATTERNS:
        text = re.sub(pattern, replacement, text)

    # 3. General camelCase split: split CamelCase boundaries
    #    Catches any VerbNoun, NounPhrase, etc. not covered above
    text = re.sub(r"([a-z])([A-Z])", r"\1 \2", text)

    # 4. Run camelCase again (handles chains like "CutServer" → "Cut Server" → "Cut Server")
    text = re.sub(r"([a-z])([A-Z])", r"\1 \2", text)

    # 5. Clean double/triple spaces from above
    text = re.sub(r" {2,}", " ", text)

    # 6. Final trim
    return text.strip()


def _normalize(text: str) -> str:
    """Lowercase and strip punctuation for matching."""
    return re.sub(r"[^a-z0-9\s]", " ", text.lower()).strip()


def _score_and_reorder_experience(experiences: list, recon: dict) -> list:
    """Reorder experience entries by JD relevance score.

    For each experience, intersect its bullets with TB-101 required_priorities
    and preferred_priorities. Required keywords (priority 8-10) carry 2x weight,
    preferred (priority 1-7) carry 1x weight. Sort descending by total score,
    stable sort on ties (preserves original relative order).

    This is the authoritative experience ordering — applied AFTER the LLM pipeline
    so the prompt-level EXPERIENCE_SCAN in TB-104 is just a best-effort bonus,
    not the only mechanism.
    """
    if not experiences:
        return experiences

    # Build keyword → priority map from recon
    kw_priority = {}
    for item in recon.get("required_priorities", []):
        if isinstance(item, dict):
            kw_priority[item["keyword"].lower()] = item["priority"]
    for item in recon.get("preferred_priorities", []):
        if isinstance(item, dict):
            kw_priority[item["keyword"].lower()] = item["priority"]

    scored = []
    for idx, exp in enumerate(experiences):
        bullets = " ".join(exp.get("bullets", []) or [])
        role = str(exp.get("role", "")).lower()
        company = str(exp.get("company", "")).lower()
        text = bullets + " " + role + " " + company

        total_score = 0
        for kw, priority in kw_priority.items():
            if kw in text:
                weight = 2 if priority >= 8 else 1
                total_score += weight

        # Stable sort: (neg_score, original_index) so ties preserve order
        scored.append((total_score, idx, exp))

    scored.sort(key=lambda x: (-x[0], x[1]))
    return [item for _, _, item in scored]


def _finalize_job(session: Session, job: Job, final_data: dict) -> None:
    """Write resume.json, compute ATS scores, and generate PDF."""
    resume = session.get(Resume, job.resume_id)
    target_dir = _target_dir(job, resume)

    recon = get_last_output(session, job.id, "TB-101")
    cleaned_data = _post_process_resume(final_data, recon or {})

    json_path = os.path.join(target_dir, "resume.json")
    with open(json_path, "w", encoding="utf-8") as f:
        json.dump(cleaned_data, f, indent=2, ensure_ascii=False)
    print(f"[JSON] final resume written to {json_path}")

    _run_ats_scores(job, resume or Resume(), cleaned_data, target_dir, session)
    _generate_pdf_for_job(job, cleaned_data, target_dir)


def run_job(session: Session, job: Job) -> bool:
    job.status, job.error = "RUNNING", None
    session.add(job)
    session.commit()
    for seq, agent_id in enumerate(EXECUTION_ORDER, start=1):
        agent = get_agent(session, agent_id)
        payload = ASSEMBLERS[agent_id](session, job)
        run = AgentRun(
            job_id=job.id,
            agent_id=agent_id,
            seq=seq,
            input_json=json.dumps(payload),
            input_hash=hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest(),
            status="RUNNING",
        )
        session.add(run)
        session.commit()
        try:
            t0 = time.time()
            raw, tin, tout = call_llm(agent_id, render_prompt(agent, payload), payload)
            latency = int((time.time() - t0) * 1000)
            data = parse_json_output(raw)
            errors = validate_against_contract(agent, data)
            if errors:
                raise ValueError("contract violation: " + "; ".join(errors[:5]))
            run.status, run.output_json = "SUCCEEDED", json.dumps(data)
            run.warnings, run.tokens_in, run.tokens_out, run.latency_ms = \
                extract_warnings(data), tin, tout, latency
        except Exception as e:
            run.status, run.error = "FAILED", str(e)[:2000]
            run.finished_at = datetime.now(timezone.utc)
            session.add(run)
            session.commit()
            job.status, job.error = "FAILED", f"{agent_id}: {e}"[:2000]
            session.add(job)
            session.commit()
            print(f"[FAIL] job {job.id} at {agent_id}: {e}")
            return False
        run.finished_at = datetime.now(timezone.utc)
        session.add(run)
        session.commit()
        warn_note = f" warnings={run.warnings}" if run.warnings else ""
        print(f"[ OK ] job {job.id} {agent_id} ({run.latency_ms}ms, {run.tokens_in}+{run.tokens_out} tok){warn_note}")

    # Finalize: write resume.json, score, and generate PDF.
    final_data = get_last_output(session, job.id, "TB-105")
    _finalize_job(session, job, final_data)

    job.status = "SUCCEEDED"
    session.add(job)
    session.commit()
    print(f"[DONE] job {job.id} SUCCEEDED — final resume in agent_runs (TB-105)")
    return True


def run_approved(session: Session) -> None:
    jobs = _all(session.exec(select(Job).where(Job.status == "APPROVED")))
    if not jobs:
        print("no APPROVED jobs")
        return
    for job in jobs:
        run_job(session, job)


# ---------------------------------------------------------------------------
# DOMAIN RESUME LOADER
# ---------------------------------------------------------------------------

DEFAULT_DOMAINS = ["general", "transportation", "technology", "food-service"]


def _load_domain_resume(path: str) -> Dict[str, Any]:
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def ingest_domain_resumes(session: Session, domain_dir: str = "domain_resumes") -> List[Resume]:
    """Load domain-specific resume JSON files into the database as Resume rows."""
    resumes: List[Resume] = []
    for domain in DEFAULT_DOMAINS:
        path = os.path.join(domain_dir, f"{domain}.json")
        if not os.path.exists(path):
            continue
        data = _load_domain_resume(path)
        existing = _first(
            session.exec(select(Resume).where(Resume.name == domain))
        )
        if existing:
            resume = existing
            resume.parsed_json = data
        else:
            resume = Resume(name=domain, raw_text=json.dumps(data), parsed_json=data)
            session.add(resume)
        resumes.append(resume)
    session.commit()
    for r in resumes:
        session.refresh(r)
    return resumes


def _section_header(line: str) -> Optional[str]:
    line = line.strip()
    if not line:
        return None
    if "PROFESSIONAL MANIFESTO" in line or "💀" in line:
        return "summary"
    if "CORE COMPETENCIES" in line or "🛠️" in line:
        return "skills"
    if "TECHNICAL PROJECTS" in line or ("🚀" in line and "PROJECT" in line.upper()):
        return "projects"
    if "PROFESSIONAL EXPERIENCE" in line or ("🏛️" in line and "EXPERIENCE" in line.upper()):
        return "experience"
    if "FOUNDATIONAL VENTURES" in line or "🧬" in line:
        return "ventures"
    if "EDUCATION" in line or "🎓" in line:
        return "education"
    if "CONTINUOUS CONSULTING" in line or "📡" in line:
        return "consulting"
    if "ONBOARDING DEBRIEF" in line or "📑" in line:
        return "footer"
    return None


def ingest_master(session: Session, master_path: str, resume_name: str = "master") -> Resume:
    """Backwards-compatible wrapper that loads domain-specific resume JSON files.

    The master_path argument is kept for CLI compatibility but is not used;
    resumes are loaded from the domain_resumes/ directory.
    """
    resumes = ingest_domain_resumes(session, domain_dir="domain_resumes")
    if not resumes:
        raise RuntimeError("No domain resumes found in domain_resumes/")
    return resumes[0]


# ---------------------------------------------------------------------------
# SMOKE TEST
# ---------------------------------------------------------------------------

def run_smoke(session: Session) -> None:
    """Run the full pipeline against a synthetic APPROVED job using MOCK_LLM."""
    agents = _all(session.exec(select(Agent).where(Agent.is_active == True)))  # noqa: E712
    if not agents:
        print("no agents seeded — run: python orchestrator.py seed --agents-dir ./agents")
        return

    resume = _first(session.exec(select(Resume)))
    if resume is None:
        resume = Resume(name="smoke-placeholder", raw_text="", parsed_json={
            "name": "Smoke Test",
            "email": "smoke@example.com",
            "phone": "(000) 000-0000",
            "linkedin": "",
            "github": "",
            "contact_info": "",
            "summary": "Backend engineer with Python and AWS experience.",
            "skills": ["Python", "AWS", "PostgreSQL", "Docker", "Communication"],
            "experience": [
                {
                    "company": "Example Corp",
                    "role": "Backend Engineer",
                    "dates": "2020-2024",
                    "location": "Remote",
                    "bullets": [
                        "Built Python APIs on AWS serving 1M+ daily requests.",
                        "Managed PostgreSQL and Docker CI/CD pipelines.",
                    ],
                }
            ],
            "projects": [
                {
                    "name": "Peacock",
                    "role": "Lead Architect",
                    "description": "Multi-agent AI ecosystem",
                    "bullets": ["Built Python orchestration layer."],
                }
            ],
            "education": [{"degree": "B.S. Computer Science", "institution": "Example University", "location": "Remote", "date": "2018"}],
            "certifications": ["AWS Solutions Architect"],
        })
        session.add(resume)
        session.commit()
        session.refresh(resume)

    job = Job(
        resume_id=resume.id,
        raw_jd_text=(
            "Senior Backend Engineer. Must have: Python, AWS, strong communication. "
            "Nice to have: Kubernetes, AWS Solutions Architect certification. "
            "5+ years building SaaS platforms."
        ),
        status="APPROVED",
    )
    session.add(job)
    session.commit()
    session.refresh(job)

    print(f"[SMOKE] job {job.id} approved — running with MOCK_LLM=1")
    run_job(session, job)
    cmd_status(session)


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def seed(session: Session, agents_dir: str) -> None:
    import os
    for fname in sorted(os.listdir(agents_dir)):
        if not fname.endswith(".json") or not fname.startswith("tb-"):
            continue
        with open(os.path.join(agents_dir, fname)) as f:
            spec = json.load(f)
        existing = _first(
            session.exec(select(Agent).where(Agent.agent_id == spec["agent_id"]))
        )
        row = existing or Agent(agent_id=spec["agent_id"])
        for key in ("name", "version", "classification", "identity", "processing_protocol",
                    "input_contract", "output_contract", "hard_gates", "error_states",
                    "validation", "type_map", "canonical_map", "exemplar", "input_payload"):
            if key in spec:
                setattr(row, key, spec[key])
        row.is_active = True
        session.add(row)
        print(f"seeded {row.agent_id} ({fname})")
    session.commit()


def cmd_status(session: Session) -> None:
    jobs = _all(session.exec(select(Job).order_by(Job.id)))
    for job in jobs:
        print(f"job {job.id} [{job.status}] resume={job.resume_id} err={job.error or '-'}")
        runs = _all(
            session.exec(
                select(AgentRun).where(AgentRun.job_id == job.id).order_by(AgentRun.seq)
            )
        )
        for r in runs:
            print(
                f"  strike {r.seq} {r.agent_id:<7} [{r.status:<9}] {r.latency_ms}ms"
                + (f" err={r.error}" if r.error else "")
            )


def _add_db_arg(subparser):
    subparser.add_argument("--db", default=None, help="SQLite DB path (can also be global --db)")


def main() -> None:
    p = argparse.ArgumentParser(description="Resume Strike Team orchestrator")
    p.add_argument("--db", default="resume.db")
    sub = p.add_subparsers(dest="cmd", required=True)

    for cmd_name in ("init-db", "seed", "ingest-master", "add-job", "run-approved", "status", "smoke"):
        subp = sub.add_parser(cmd_name)
        _add_db_arg(subp)
        if cmd_name == "seed":
            subp.add_argument("--agents-dir", default="agents")
        elif cmd_name == "ingest-master":
            subp.add_argument("--master-file", default="master.txt")
            subp.add_argument("--resume-name", default="master")
        elif cmd_name == "add-job":
            subp.add_argument("--resume-id", type=int, default=None)
            subp.add_argument("--domain", default=None, choices=DEFAULT_DOMAINS,
                               help="Pick a domain resume by name")
            subp.add_argument("--jd-file", required=True)
            subp.add_argument("--title", default="", help="Optional job title for output naming")
            subp.add_argument("--no-inferred", action="store_true", help="Disable TB-100 implied-skills inference for this job")

    # Accept --db either before or after the subcommand.
    global_db = None
    if "--db" in sys.argv:
        try:
            idx = sys.argv.index("--db")
            global_db = sys.argv[idx + 1]
        except (ValueError, IndexError):
            pass

    args = p.parse_args()
    db_path = args.db or global_db or "resume.db"

    engine = create_engine(f"sqlite:///{db_path}")
    SQLModel.metadata.create_all(engine)
    with Session(engine) as session:
        if args.cmd == "init-db":
            print(f"schema created in {db_path}")
        elif args.cmd == "seed":
            seed(session, args.agents_dir)
        elif args.cmd == "ingest-master":
            resume = ingest_master(session, args.master_file, args.resume_name)
            print(f"ingested resume {resume.id} from {args.master_file}")
        elif args.cmd == "add-job":
            with open(args.jd_file) as f:
                jd = f.read()
            resume_id = args.resume_id
            if resume_id is None:
                if args.domain:
                    name = args.domain
                else:
                    # Default to general if no domain or resume-id provided
                    name = "general"
                resume = _first(session.exec(select(Resume).where(Resume.name == name)))
                if resume is None:
                    raise RuntimeError(f"domain resume '{name}' not found — run ingest-master first")
                resume_id = resume.id
            job = Job(
                resume_id=resume_id,
                raw_jd_text=jd,
                status="APPROVED",
                target_domains=[args.domain or "general"],
                allow_inferred=not args.no_inferred,
            )
            session.add(job)
            session.commit()
            print(f"job {job.id} APPROVED — resume={resume_id} domain={args.domain or 'general'} inferred={job.allow_inferred} — trigger with run-approved")
        elif args.cmd == "run-approved":
            run_approved(session)
        elif args.cmd == "status":
            cmd_status(session)
        elif args.cmd == "smoke":
            run_smoke(session)


if __name__ == "__main__":
    main()
