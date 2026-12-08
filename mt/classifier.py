"""TB-DEND-CLASSIFIER: ClassifierDendrite — LLM-driven resume section extraction.

Converts cleaned resume/JD prose from Receptor into structured sections.
Uses LLM tool-calling with strict schema validation. Fallback to heuristic
parsing when LLM fails.

Hard gates:
  - Must use only defined section types (enum enforcement)
  - Must use create_section tool for all persistence
  - Must use create_edge tool for parent-child links
"""
from __future__ import annotations

import json
import re
import time
import uuid
from dataclasses import dataclass, field
from typing import Any, Optional, Sequence

# ---------------------------------------------------------------------------
# 8 Disposition Lanes (strict enum)
# ---------------------------------------------------------------------------

SECTION_LANES: frozenset[str] = frozenset({
    "ContactSection",
    "SummarySection",
    "SkillSection",
    "ExperienceSection",
    "ProjectSection",
    "EducationSection",
    "CertificationSection",
    "VentureSection",
})

# ---------------------------------------------------------------------------
# Data shapes
# ---------------------------------------------------------------------------

@dataclass
class ClassifiedSection:
    """A classified section from cleaned resume/JD text."""
    section_type: str           # one of the 8 section lanes
    confidence: float           # 0.0 .. 1.0
    source_text: str
    raw_content: str            # raw text content of this section
    node_id: str = ""           # populated after persistence

# ---------------------------------------------------------------------------
# Heuristic classifier (regex-based fallback — no LLM dependency)
# ---------------------------------------------------------------------------

_SECTION_TO_LANE: dict[str, str] = {
    "summary": "SummarySection",
    "skills": "SkillSection",
    "experience": "ExperienceSection",
    "projects": "ProjectSection",
    "education": "EducationSection",
    "certifications": "CertificationSection",
    "ventures": "VentureSection",
    "contact": "ContactSection",
}

_HEADER_PATTERNS = {
    "summary": r"(PROFESSIONAL MANIFESTO|PROFESSIONAL SUMMARY|SUMMARY)",
    "skills": r"(CORE COMPETENCIES|CORE SKILLS|SKILLS|SKILL|TECHNICAL SKILLS)",
    "experience": r"(PROFESSIONAL EXPERIENCE|EXPERIENCE|WORK EXPERIENCE|EMPLOYMENT|PROFESSIONAL HISTORY)",
    "projects": r"(TECHNICAL PROJECTS|PROJECTS|PROJECT|PERSONAL PROJECTS)",
    "education": r"(EDUCATION|DEGREES|ACADEMIC|EDUCATIONAL BACKGROUND)",
    "certifications": r"(CERTIFICATIONS|CERTIFICATES|LICENSES|CREDENTIALS)",
    "ventures": r"(FOUNDATIONAL VENTURES|VENTURES|EMPIRE)",
    "contact": r"^(TREVINO\s+DOCTRINE|CONTACT\s*:?)\s*$",
}


def heuristic_classify(resume_text: str) -> list[dict[str, Any]]:
    """Heuristic section extraction from cleaned resume text.
    
    Splits on section headers and classifies each block.
    Returns structured section dicts suitable for downstream agents.
    
    Contact info is extracted from pre-header content (lines before the first
    section header) rather than being classified as a section.
    """
    if not resume_text or not resume_text.strip():
        return []
    
    lines = resume_text.split("\n")
    sections: list[dict[str, Any]] = []
    
    # ── Extract contact from pre-header lines ──
    # Contact info typically appears before the first section header
    contact_lines: list[str] = []
    start_idx = 0
    for i, line in enumerate(lines):
        stripped = line.strip()
        for pattern in _HEADER_PATTERNS.values():
            if re.search(pattern, stripped, re.IGNORECASE):
                # Found first header — everything before is contact block
                if i > 0:
                    contact_lines = [l.strip() for l in lines[:i] if l.strip()]
                    start_idx = i
                break
        else:
            continue
        break
    
    # Extract contact info from pre-header block
    contact_info: dict[str, str] = {}
    if contact_lines:
        for line in contact_lines:
            email = re.search(r"[\w.-]+@[\w.-]+\.\w+", line)
            phone = re.search(r"\(?\d{3}\)?[-.\s]?\d{3}[-.\s]?\d{4}", line)
            linkedin = re.search(r"linkedin\.com/[^\s|]+", line)
            github = re.search(r"github\.com/[^\s|]+", line)
            if email:
                contact_info["email"] = email.group(0)
            if phone:
                contact_info["phone"] = phone.group(0)
            if linkedin:
                contact_info["linkedin"] = linkedin.group(0)
            if github:
                contact_info["github"] = github.group(0)
        
        # Name: extract from contact data first, then fallback to title lines
        if not contact_info.get("name"):
            # Try LinkedIn URL first (e.g. linkedin.com/in/matthewtrevino1983)
            linkedin_url = contact_info.get("linkedin", "")
            if linkedin_url:
                # Strip URL prefix — order matters: try /in/ first
                parts = linkedin_url
                for prefix in ["linkedin.com/in/", "linkedin.com/"]:
                    parts = parts.replace(prefix, "")
                parts = parts.strip(" /|").strip()
                raw_name = re.sub(r"\d+$", "", parts)
                if raw_name:
                    # Try camelCase split first
                    camel_name = " ".join(re.findall(r"[A-Z][a-z]*|[A-Z]+(?=[A-Z]|$)", raw_name)).strip()
                    if len(camel_name) > 1:
                        contact_info["name"] = camel_name.title()
                    # Fallback: lowercase concatenated names (matthewtrevino -> Matthew Trevino)
                    elif len(raw_name) > 4:
                        # Try splitting at common name boundaries
                        common_names = ["matthew", "matt", "john", "jane", "william", "james", "david",
                                       "robert", "michael", "jennifer", "linda", "paul", "steven",
                                       "andrew", "joshua", "kenneth", "anthony", "daniel", "peter"]
                        lower = raw_name.lower()
                        for cn in common_names:
                            if lower.startswith(cn) and len(cn) < len(lower) - 2:
                                remainder = lower[len(cn):]
                                parts2 = " ".join(re.findall(r"[A-Z][a-z]*|[A-Z]+(?=[A-Z]|$)", remainder))
                                if parts2:
                                    contact_info["name"] = cn.title() + " " + parts2.title()
                                else:
                                    contact_info["name"] = cn.title() + " " + remainder.title()
                                break
                        else:
                            contact_info["name"] = raw_name.title()
            
            # Try email address (e.g. mtrevino1983@gmail.com -> "Mtrevino1983")
            email_addr = contact_info.get("email", "")
            if not contact_info.get("name") and "@" in email_addr:
                contact_info["name"] = email_addr.split("@")[0].title()
            
            # Fall back to first line that looks like a name (not a title block)
            if not contact_info.get("name"):
                for line in contact_lines:
                    if not line:
                        continue
                    if re.search(r"[\w.-]+@[\w.-]+\.\w+", line):
                        continue
                    if re.search(r"\(?\d{3}\)?[-.\s]?\d{3}[-.\s]?\d{4}", line):
                        continue
                    if re.search(r"turlock|ca|95380|flintx|address|location\s*:", line, re.IGNORECASE):
                        continue
                    if re.search(r"DOCTRINE|MANIFEST|V[0-9]", line, re.IGNORECASE):
                        continue
                    # Skip title blocks with | separators
                    if "|" in line:
                        continue
                    # A name line: short, not all one word, has spaces
                    if len(line) < 100 and len(line.split()) >= 2 and not line.islower():
                        contact_info["name"] = line
                        break

    # Also try the first non-header, non-blank line from the beginning
    if not contact_info:
        for i, line in enumerate(lines[:5]):
            stripped = line.strip()
            if not stripped:
                continue
            if any(re.search(p, stripped, re.IGNORECASE) for p in _HEADER_PATTERNS.values()):
                continue
            # Looks like a name/title line
            if len(stripped) < 100 and not stripped.islower():
                contact_info["name"] = stripped
                break
    
    # Build the contact section as JSON string (so _parse_contact can decode it)
    if contact_info:
        contact_raw = json.dumps(contact_info)
    else:
        contact_raw = ""
    
    # ── Classify sectioned content ──
    remaining = "\n".join(lines[start_idx:])
    section_lines = remaining.split("\n")
    sections: list[dict[str, Any]] = []
    current_section: Optional[str] = None
    current_lines: list[str] = []
    
    for line in section_lines:
        stripped = line.strip()
        
        # Check if this line is a section header
        found_header = False
        for section_type, pattern in _HEADER_PATTERNS.items():
            if re.search(pattern, stripped, re.IGNORECASE):
                # Flush previous section
                if current_section and current_lines:
                    sections.append({
                        "section_type": _SECTION_TO_LANE.get(current_section, current_section.title() + "Section"),
                        "raw_content": "\n".join(current_lines).strip(),
                        "confidence": 0.95,
                    })
                
                # Start new section
                current_section = section_type
                current_lines = []
                found_header = True
                break
        
        if not found_header and current_section:
            current_lines.append(line)
    
    # Flush last section
    if current_section and current_lines:
        sections.append({
            "section_type": _SECTION_TO_LANE.get(current_section, current_section.title() + "Section"),
            "raw_content": "\n".join(current_lines).strip(),
            "confidence": 0.95,
        })
    
    # Prepend contact section if we found contact info
    if contact_raw:
        sections.insert(0, {
            "section_type": "ContactSection",
            "raw_content": contact_raw,
            "confidence": 0.90,
        })
    
    # If no sections found, treat whole text as contact + summary
    if not sections and resume_text.strip():
        # Extract contact info
        email = re.search(r"[\w.-]+@[\w.-]+\.\w+", resume_text)
        phone = re.search(r"\(?\d{3}\)?[-.\s]?\d{3}[-.\s]?\d{4}", resume_text)
        linkedin = re.search(r"linkedin\.com/[^\s|]+", resume_text)
        github = re.search(r"github\.com/[^\s|]+", resume_text)
        
        # Extract name (first non-empty line)
        name = ""
        title = ""
        for line in lines[:3]:
            if line.strip() and line.strip() != "TREVINO DOCTRINE":
                name = line.strip()
                break
        
        contact_info = {
            "name": name,
            "title": title,
            "email": email.group(0) if email else "",
            "phone": phone.group(0) if phone else "",
            "linkedin": linkedin.group(0) if linkedin else "",
            "github": github.group(0) if github else "",
        }
        
        return [
            {
                "section_type": "ContactSection",
                "raw_content": json.dumps(contact_info),
                "confidence": 0.90,
            },
            {
                "section_type": "SummarySection",
                "raw_content": resume_text.strip(),
                "confidence": 0.80,
            }
        ]
    
    return sections


# ---------------------------------------------------------------------------
# Default classifier instruction template
# ---------------------------------------------------------------------------

_DEFAULT_CLASSIFIER_INSTRUCTION = (
    "You are the Resume Classifier Dendrite. Analyse the cleaned resume text "
    "below and return a JSON array of section objects. Each object must have "
    "exactly these keys:\n"
    '  "section_type": one of ContactSection, SummarySection, SkillSection, '
    'ExperienceSection, ProjectSection, EducationSection, '
    'CertificationSection, VentureSection\n'
    '  "confidence": float 0.0..1.0\n'
    '  "source_text": the original text span\n'
    '  "raw_content": the full content of this section\n'
    "Return ONLY the JSON array. No prose, no markdown, no explanation."
)

# ---------------------------------------------------------------------------
# Complete Stage (LLM call + JSON parse)
# ---------------------------------------------------------------------------

_JSON_FENCE = re.compile(r"^```(?:json)?\s*(.*?)```?\s*$", re.DOTALL)


def complete_stage(
    llm_client: Any,
    stage: str,
    instruction_body: str,
    payload: str,
) -> dict[str, Any]:
    """Call the LLM and parse JSON result."""
    start = time.monotonic()

    try:
        response = llm_client.call(stage, [
            {"role": "system", "content": instruction_body},
            {"role": "user", "content": payload},
        ])
    except Exception as exc:
        elapsed = (time.monotonic() - start) * 1000
        return {"ok": False, "error": str(exc), "metrics": _empty_metrics(elapsed)}

    content = (getattr(response, "content", "") or "").strip()
    cleaned = _JSON_FENCE.sub(r"\1", content).strip()

    try:
        result = json.loads(cleaned)
    except (json.JSONDecodeError, ValueError):
        elapsed = (time.monotonic() - start) * 1000
        return {"ok": False, "error": f"non-JSON response: {cleaned[:200]}",
                "metrics": _empty_metrics(elapsed)}

    elapsed = (time.monotonic() - start) * 1000
    metrics = {
        "model_id": getattr(response, "model_id", "unknown"),
        "prompt_tokens": getattr(response, "prompt_tokens", 0),
        "completion_tokens": getattr(response, "completion_tokens", 0),
        "total_tokens": getattr(response, "total_tokens", 0),
        "latency_ms": elapsed,
    }
    return {"ok": True, "result": result, "metrics": metrics}


def _empty_metrics(elapsed_ms: float) -> dict[str, Any]:
    return {
        "model_id": "unknown", "prompt_tokens": 0,
        "completion_tokens": 0, "total_tokens": 0, "latency_ms": elapsed_ms,
    }

# ---------------------------------------------------------------------------
# Schema validation
# ---------------------------------------------------------------------------

_REQUIRED_SECTION_KEYS = frozenset({"section_type", "confidence", "raw_content"})


def validate_section(section: dict[str, Any]) -> Optional[str]:
    """Return an error string if the section dict is malformed, else None."""
    for key in _REQUIRED_SECTION_KEYS:
        if key not in section:
            return f"missing key: {key}"
    stype = section["section_type"]
    if stype not in SECTION_LANES:
        return f"invalid section_type: {stype!r} (must be one of {SECTION_LANES})"
    conf = section.get("confidence")
    if not isinstance(conf, (int, float)) or not (0.0 <= conf <= 1.0):
        return f"confidence out of range: {conf}"
    return None

# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------


class ClassifierDendrite:
    """Converts cleaned resume/JD prose into structured sections via LLM.
    
    Falls back to heuristic regex parsing when LLM call fails.
    Returns structured section data that downstream agents consume.
    """

    def __init__(self, llm_client: Any = None) -> None:
        self._llm = llm_client

    def run(self, resume_text: str, jd_text: str = "") -> dict[str, Any]:
        """Classify cleaned resume text into structured sections.
        
        Args:
            resume_text: Cleaned resume text from Receptor
            jd_text: Optional cleaned job description
            
        Returns dict with:
          - resume_sections: list of classified resume sections
          - jd_sections: classified JD sections (if jd_text provided)
          - metrics (tokens, latency)
        """
        start = time.monotonic()
        
        # Step 1: Classify resume
        resume_sections = self._classify(resume_text, "resume")
        
        # Step 2: Classify JD if provided
        jd_sections = []
        if jd_text and jd_text.strip():
            jd_sections = self._classify(jd_text, "jd")
        
        elapsed = (time.monotonic() - start) * 1000
        return {
            "resume_sections": resume_sections,
            "jd_sections": jd_sections,
            "metrics": {
                "model_id": "unknown",
                "prompt_tokens": 0,
                "completion_tokens": 0,
                "total_tokens": 0,
                "latency_ms": elapsed,
            },
        }
    
    def _classify(self, text: str, context: str = "resume") -> list[dict[str, Any]]:
        """Run LLM classification with heuristic fallback.

        Large inputs are split into ~1500-char chunks on paragraph boundaries so
        each LLM call stays small and fast (slow free/cheap models time out on
        the full 10KB resume). Results are merged in order.
        """
        if not text or not text.strip():
            return []

        CHUNK = 1500
        if len(text) <= CHUNK:
            return self._classify_chunk(text, context)

        # Split on paragraph boundaries near the chunk size.
        chunks, start = [], 0
        while start < len(text):
            end = min(start + CHUNK, len(text))
            if end < len(text):
                brk = text.rfind("\n\n", start, end)
                if brk > start + CHUNK // 2:
                    end = brk
            chunks.append(text[start:end].strip())
            start = end

        merged, idx = [], 0
        for ch in chunks:
            if not ch:
                continue
            for sec in self._classify_chunk(ch, context):
                sec["index"] = idx
                idx += 1
                merged.append(sec)
        return merged

    def _classify_chunk(self, text: str, context: str) -> list[dict[str, Any]]:
        """Classify a single chunk via LLM with heuristic fallback."""
        result = self._try_llm(text)
        if result.get("ok"):
            return self._parse_result(result["result"], context)
        return self._heuristic_parse(text, context)
    
    def _try_llm(self, text: str) -> dict[str, Any]:
        """Attempt LLM classification via the injected TurnKey client."""
        if self._llm is None:
            return {"ok": False, "error": "no llm client", "metrics": _empty_metrics(0)}
        try:
            return complete_stage(
                self._llm, "classifier",
                _DEFAULT_CLASSIFIER_INSTRUCTION,
                text,
            )
        except Exception as e:
            return {"ok": False, "error": str(e), "metrics": _empty_metrics(0)}
    
    def _parse_result(self, result: Any, context: str) -> list[dict[str, Any]]:
        """Parse LLM result into section dicts."""
        sections = []
        # The LLM returns {"resume_sections": [...]} / {"jd_sections": [...]};
        # unwrap the dict to the list before validating each section.
        if isinstance(result, dict):
            result = (result.get("resume_sections")
                      or result.get("jd_sections")
                      or result.get("sections")
                      or [])
        if isinstance(result, list):
            for i, sig in enumerate(result):
                if not isinstance(sig, dict):
                    continue
                err = validate_section(sig)
                if err:
                    continue
                sections.append({
                    "section_type": sig["section_type"],
                    "raw_content": sig.get("raw_content", ""),
                    "source_text": sig.get("source_text", ""),
                    "confidence": float(sig["confidence"]),
                    "index": i,
                })
        return sections
    
    def _heuristic_parse(self, text: str, context: str) -> list[dict[str, Any]]:
        """Fallback: regex-based section parsing."""
        return heuristic_classify(text)


# ---------------------------------------------------------------------------
# Structured resume builder (from classified sections)
# ---------------------------------------------------------------------------

def build_resume_from_sections(sections: list[dict[str, Any]]) -> dict[str, Any]:
    """Convert classified resume sections into the standard resume schema.
    
    This is the output that downstream agents (TB-100 through TB-105) consume.
    """
    resume = {
        "name": "",
        "email": "",
        "phone": "",
        "linkedin": "",
        "github": "",
        "contact_info": "",
        "summary": "",
        "skills": [],
        "experience": [],
        "projects": [],
        "education": [],
        "certifications": [],
    }
    
    for section in sections:
        section_type = section.get("section_type", "")
        raw_content = section.get("raw_content", "")
        
        if section_type == "ContactSection":
            resume = _parse_contact(raw_content, resume)
        elif section_type == "SummarySection":
            resume["summary"] = raw_content.strip()
        elif section_type == "SkillSection":
            resume["skills"] = _parse_skills(raw_content)
        elif section_type == "ExperienceSection":
            resume["experience"] = _parse_experience(raw_content)
        elif section_type == "ProjectSection":
            resume["projects"] = _parse_projects(raw_content)
        elif section_type == "EducationSection":
            resume["education"] = _parse_education(raw_content)
        elif section_type == "CertificationSection":
            resume["certifications"] = [s.strip() for s in raw_content.split("\n") if s.strip()]
    
    return resume


def _parse_contact(raw: str, resume: dict) -> dict:
    """Parse contact info from JSON string or raw text."""
    try:
        info = json.loads(raw)
        resume["name"] = info.get("name", resume["name"])
        resume["email"] = info.get("email", resume["email"])
        resume["phone"] = info.get("phone", resume["phone"])
        resume["linkedin"] = info.get("linkedin", resume["linkedin"])
        resume["github"] = info.get("github", resume["github"])
        return resume
    except (json.JSONDecodeError, TypeError):
        pass
    
    # Extract from raw text — only populate what's missing
    email = re.search(r"[\w.-]+@[\w.-]+\.\w+", raw)
    phone = re.search(r"\(?\d{3}\)?[-.\s]?\d{3}[-.\s]?\d{4}", raw)
    linkedin = re.search(r"linkedin\.com/[^\s|]+", raw)
    github = re.search(r"github\.com/[^\s|]+", raw)
    if email and not resume["email"]:
        resume["email"] = email.group(0)
    if phone and not resume["phone"]:
        resume["phone"] = phone.group(0)
    if linkedin and not resume["linkedin"]:
        resume["linkedin"] = linkedin.group(0)
    if github and not resume["github"]:
        resume["github"] = github.group(0)
    
    # Extract name: first line that looks like a name (not title, not address)
    if not resume["name"]:
        for line in raw.split("\n"):
            stripped = line.strip()
            # Skip lines that are clearly not names
            if not stripped:
                continue
            if re.search(r"[\w.-]+@[\w.-]+\.\w+", stripped):
                continue  # skip email lines
            if re.search(r"\(?\d{3}\)?[-.\s]?\d{3}[-.\s]?\d{4}", stripped):
                continue  # skip phone lines
            if re.search(r"linkedin\.com/", stripped):
                continue  # skip linkedin lines
            if re.search(r"github\.com/", stripped):
                continue  # skip github lines
            if re.search(r"turlock|ca|95380|flintx|address", stripped, re.IGNORECASE):
                continue  # skip location lines
            # A name line is typically all caps or title case, short, no punctuation
            if len(stripped) < 80 and not any(ch in stripped for ch in ["(", ")", ".", "-"]) and not stripped.islower():
                resume["name"] = stripped
                break
    
    return resume


def _parse_skills(raw: str) -> list[str]:
    """Parse skills from tabular or list format."""
    skills = []
    for line in raw.split("\n"):
        line = line.strip()
        if not line:
            continue
        # Skip category headers (single word or with colon)
        if ":" in line and len(line) < 40:
            continue
        if line.startswith("-") or line.startswith("*") or line.startswith("•"):
            line = line.lstrip("-*• ").strip()
        if line:
            skills.append(line)
    return list(set(skills))  # dedupe


def _parse_experience(raw: str) -> list[dict[str, Any]]:
    """Parse experience blocks from cleaned text."""
    experiences = []
    lines = raw.split("\n")
    
    current_company = ""
    current_role = ""
    current_dates = ""
    current_bullets = []
    
    for line in lines:
        stripped = line.strip()
        
        # Detect company/role line (starts with company name or has date pattern)
        if re.match(r"^[A-Z][A-Za-z\s&,'.()]+\s*(?:–|—|-)\s*.*$", stripped):
            if current_company and (current_bullets or True):
                experiences.append({
                    "company": current_company,
                    "role": current_role,
                    "dates": current_dates,
                    "bullets": current_bullets,
                })
            
            # New entry
            parts = re.split(r"\s*(?:–|—|-)\s*", stripped, maxsplit=1)
            current_company = parts[0].strip()
            current_role = parts[1].strip() if len(parts) > 1 else ""
            current_dates = ""
            current_bullets = []
        elif re.search(r"\d{2}/\d{4}", stripped):
            current_dates = stripped
        elif stripped.startswith("-") or stripped.startswith("•"):
            current_bullets.append(stripped.lstrip("-• ").strip())
    
    # Flush last entry
    if current_company:
        experiences.append({
            "company": current_company,
            "role": current_role,
            "dates": current_dates,
            "bullets": current_bullets,
        })
    
    return experiences


def _parse_projects(raw: str) -> list[dict[str, Any]]:
    """Parse project blocks from cleaned text."""
    projects = []
    lines = raw.split("\n")
    
    current_name = ""
    current_role = ""
    current_desc = ""
    current_bullets = []
    
    for line in lines:
        stripped = line.strip()
        
        # Detect project name (has separator or "Lead" keyword)
        if any(sep in stripped for sep in ["–", "—", "|"]) or \
           ("Lead" in stripped or "Developer" in stripped or "Architect" in stripped):
            if current_name and (current_bullets or True):
                projects.append({
                    "name": current_name,
                    "role": current_role,
                    "description": current_desc.strip(),
                    "bullets": current_bullets,
                })
            
            for sep in ["–", "—", "|"]:
                if sep in stripped:
                    parts = [p.strip() for p in stripped.split(sep, 1)]
                    current_name = parts[0]
                    rest = parts[1] if len(parts) > 1 else ""
                    if "|" in rest:
                        role, _, desc = rest.partition("|")
                        current_role = role.strip()
                        current_desc = desc.strip()
                    else:
                        current_role = rest
                    break
        
        elif stripped.startswith("-") or stripped.startswith("•"):
            current_bullets.append(stripped.lstrip("-• ").strip())
        elif stripped and not current_bullets and not current_desc:
            current_desc = stripped
    
    # Flush last entry
    if current_name:
        projects.append({
            "name": current_name,
            "role": current_role,
            "description": current_desc.strip(),
            "bullets": current_bullets,
        })
    
    return projects


def _parse_education(raw: str) -> list[dict[str, Any]]:
    """Parse education entries from cleaned text."""
    education = []
    lines = raw.split("\n")
    
    current_degree = ""
    current_institution = ""
    current_location = ""
    current_date = ""
    
    for line in lines:
        stripped = line.strip()
        if not stripped:
            continue
        
        # Detect date pattern
        if re.search(r"\d{4}", stripped):
            current_date = stripped
        elif current_degree:
            current_institution = stripped
            education.append({
                "degree": current_degree,
                "institution": current_institution,
                "location": current_location,
                "date": current_date,
            })
            current_degree = ""
            current_institution = ""
            current_location = ""
            current_date = ""
        else:
            current_degree = stripped
    
    # Flush last entry
    if current_degree:
        education.append({
            "degree": current_degree,
            "institution": current_institution,
            "location": current_location,
            "date": current_date,
        })
    
    return education
