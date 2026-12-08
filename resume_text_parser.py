"""Deterministic master-resume text parser for the Auto-ATS EXPERIENCE_DB step.

Handles both of Matthew's master formats:
  master.txt         company "•" location / role "|" dates, bullets as plain paragraphs,
                     4-column tab-separated skills table, ventures, consulting section
  master-resume.txt  markdown "## SECTION", company / role / dates / location on separate
                     lines, bullets as plain lines (some indented)
No model calls.
"""
from __future__ import annotations

import json
import re

DASH = r"[-–—]"
MONTH_YEAR = r"\d{1,2}/\d{4}"
YEAR = r"(?:19|20)\d{2}"
END = rf"(?:{MONTH_YEAR}|{YEAR}|Present|Current|Now)"
DATE_RANGE_RE = re.compile(rf"(?:{MONTH_YEAR}|{YEAR})\s*{DASH}\s*{END}", re.I)
SINGLE_YEAR_RE = re.compile(rf"^{YEAR}$")
SEASONAL_RE = re.compile(r"^(Seasonal|Temporary|Contract|Internship)$", re.I)
BULLET_RE = re.compile(r"^\s*(?:[-*•●▪‣]|\d+[.)])\s+")
LOCATION_RE = re.compile(
    r"^(?:[A-Z][A-Za-z.'\- ]*(?:/[A-Z][A-Za-z.'\- ]*)*,\s*[A-Z]{2}(?:\s*\d{5})?"
    r"(?:\s*/\s*(?:Remote|[A-Z][A-Za-z ]+))?|[A-Z][A-Za-z]*\s+CA|Online|Remote)$")

SECTION_PATTERNS = [
    ("ignore", r"ONBOARDING DEBRIEF"),
    ("summary", r"PROFESSIONAL MANIFESTO|PROFESSIONAL SUMMARY|^SUMMARY$|^PROFILE$|^OBJECTIVE$"),
    ("skills", r"CORE COMPETENCIES|TECHNICAL SKILLS|CORE SKILLS|^SKILLS$|SKILLS INVENTORY"),
    ("projects", r"TECHNICAL PROJECTS|^PROJECTS$|PERSONAL PROJECTS"),
    ("ventures", r"FOUNDATIONAL VENTURES|^VENTURES$"),
    ("education", r"^EDUCATION\b"),
    ("certifications", r"^CERTIFICATIONS?\b|^LICENSES"),
    ("experience", r"EXPERIENCE|EMPLOYMENT|WORK HISTORY"),
]


def _strip_decor(line: str) -> str:
    s = line.strip()
    s = re.sub(r"^#+\s*", "", s)
    s = re.sub(r"^[^\w(]+", "", s)  # leading emoji / symbols
    return s.strip()


def header_kind(line: str):
    s = _strip_decor(line)
    if not s or len(s) > 80:
        return None
    letters = [c for c in s if c.isalpha()]
    if not letters or sum(c.isupper() for c in letters) / len(letters) < 0.8:
        return None
    core = re.sub(r"\s*\(.*\)\s*$", "", s).strip().rstrip(":").upper()
    for kind, pat in SECTION_PATTERNS:
        if re.search(pat, core):
            return kind
    return None


def split_sections(text: str) -> tuple[list[str], dict]:
    preamble: list[str] = []
    sections: dict[str, list[str]] = {}
    current = None
    for line in text.splitlines():
        kind = header_kind(line)
        if kind:
            current = kind
            sections.setdefault(kind, [])
            continue
        if current is None:
            preamble.append(line)
        elif current != "ignore":
            sections[current].append(line)
    return preamble, sections


def _clean(line: str) -> str:
    return BULLET_RE.sub("", line.strip()).strip()


def _is_date_only(s: str) -> bool:
    return bool(DATE_RANGE_RE.fullmatch(s) or SINGLE_YEAR_RE.fullmatch(s) or SEASONAL_RE.fullmatch(s))


def _is_location(s: str) -> bool:
    return bool(s) and len(s) < 60 and bool(LOCATION_RE.match(s))


def _split_pipes(s: str) -> list[str]:
    return [p.strip() for p in s.split("|")]


# ------------------------------------------------------------------ contact
def parse_contact(lines: list[str]) -> dict:
    raw = "\n".join(lines)
    out = {"name": "", "email": "", "phone": "", "linkedin": "", "github": "", "location": ""}
    m = re.search(r"[\w.+-]+@[\w-]+\.[\w.]+", raw)
    if m:
        out["email"] = m.group(0)
    m = re.search(r"\(?\d{3}\)?[-.\s]?\d{3}[-.\s]?\d{4}", raw)
    if m:
        out["phone"] = m.group(0)
    m = re.search(r"linkedin\.com/[^\s|•]+", raw)
    if m:
        out["linkedin"] = m.group(0)
    m = re.search(r"github\.com/[^\s|•]+", raw)
    if m:
        out["github"] = m.group(0)
    for line in lines:
        s = _strip_decor(line)
        m = re.match(r"^Location:\s*(.+)$", s, re.I)
        if m:
            out["location"] = m.group(1).strip()
    for line in lines:
        s = _strip_decor(line)
        if not s or "@" in s or re.search(r"\d{3}", s) or "linkedin" in s or "github" in s:
            continue
        if s.lower().startswith(("location:", "contact:", "digital:")):
            continue
        if "DOCTRINE" in s.upper() or "|" in s or "MANIFEST" in s.upper():
            continue
        if len(s) < 60:
            out["name"] = s.title() if s.isupper() else s
            break
    return out


# ------------------------------------------------------------------ skills
def parse_skills(lines: list[str]) -> list[str]:
    skills: list[str] = []
    tab_rows = [l for l in lines if "\t" in l and l.strip()]
    header_row = None
    if len(tab_rows) >= 3 and "(" not in tab_rows[0] and any("(" in r for r in tab_rows[1:]):
        header_row = tab_rows[0]
    for line in lines:
        if header_row is not None and line is header_row:
            continue
        if not line.strip():
            continue
        cells = [c.strip() for c in line.split("\t")] if "\t" in line else [_clean(line)]
        for c in cells:
            if c and c not in skills:
                skills.append(c)
    return skills


# ------------------------------------------------------------------ blocks
def _blocks(lines: list[str]) -> list[list[str]]:
    blocks, cur = [], []
    for raw in lines:
        if raw.strip():
            cur.append(raw)
        elif cur:
            blocks.append(cur)
            cur = []
    if cur:
        blocks.append(cur)
    return blocks


def _block_has_date(block: list[str]) -> bool:
    for raw in block:
        s = _clean(raw)
        if DATE_RANGE_RE.search(s) or SINGLE_YEAR_RE.fullmatch(s) or SEASONAL_RE.fullmatch(s):
            return True
        if "|" in s and SEASONAL_RE.fullmatch(_split_pipes(s)[-1]):
            return True
    return False


def _block_has_company_loc(block: list[str]) -> bool:
    return any("•" in _clean(r) and "@" not in r for r in block)


# ------------------------------------------------------------------ experience
def _parse_entry_header(block: list[str]) -> dict:
    e = {"company": "", "role": "", "dates": "", "location": "", "bullets": []}
    plain = []
    for raw in block:
        s = _clean(raw)
        if not s:
            continue
        if "•" in s and not DATE_RANGE_RE.search(s):
            comp, _, loc = s.partition("•")
            e["company"] = comp.strip()
            e["location"] = loc.strip()
            continue
        if "|" in s:
            parts = _split_pipes(s)
            last = parts[-1]
            if DATE_RANGE_RE.fullmatch(last) or SINGLE_YEAR_RE.fullmatch(last) or SEASONAL_RE.fullmatch(last):
                e["dates"] = last
                left = parts[:-1]
                if len(left) >= 2 and not e["company"]:
                    e["company"] = left[0]
                    e["role"] = " | ".join(left[1:])
                elif left:
                    e["role"] = " | ".join(left)
                continue
        if _is_date_only(s):
            e["dates"] = s
            continue
        if _is_location(s) and (e["company"] or plain):
            e["location"] = s
            continue
        plain.append(s)
    for s in plain:
        if not e["company"]:
            e["company"] = s
        elif not e["role"]:
            e["role"] = s
    return e


def parse_experience(lines: list[str]) -> list[dict]:
    entries: list[dict] = []
    blocks = _blocks(lines)
    for idx, block in enumerate(blocks):
        if _block_has_date(block) or _block_has_company_loc(block):
            entries.append(_parse_entry_header(block))
            continue
        cleaned = [_clean(r) for r in block if _clean(r)]
        if len(cleaned) == 1 and len(cleaned[0]) < 60 and not cleaned[0].endswith(".") \
                and idx + 1 < len(blocks) and not _block_has_date(blocks[idx + 1]) \
                and len(blocks[idx + 1]) == 1 and len(_clean(blocks[idx + 1][0])) > 60:
            entries.append({"company": cleaned[0], "role": "", "dates": "", "location": "", "bullets": []})
            undated_title = True
            continue
        if entries:
            entries[-1]["bullets"].extend(cleaned)
        elif len(cleaned) >= 2 and len(cleaned[0]) < 60:
            # undated entry: title line then description lines (e.g. consulting)
            entries.append({"company": cleaned[0], "role": "", "dates": "", "location": "",
                            "bullets": cleaned[1:]})
        elif cleaned:
            entries.append({"company": "", "role": "", "dates": "", "location": "", "bullets": cleaned})
    return [e for e in entries if e["company"] or e["role"] or e["bullets"]]


# ------------------------------------------------------------------ projects / ventures
def _project_from_header(block: list[str]) -> dict:
    p = {"name": "", "role": "", "dates": "", "description": "", "bullets": []}
    first = _clean(block[0])
    if "|" in first:
        parts = _split_pipes(first)
        p["name"] = parts[0]
        for x in parts[1:]:
            if _is_date_only(x):
                p["dates"] = x
            elif not p["role"]:
                p["role"] = x
    elif re.search(r"\s[-–—]\s", first):
        a, b = re.split(r"\s[-–—]\s", first, maxsplit=1)
        p["name"], p["role"] = a.strip(), b.strip()
    else:
        p["name"] = first
    for raw in block[1:]:
        s = _clean(raw)
        if not s:
            continue
        if _is_date_only(s):
            p["dates"] = s
        elif not p["role"]:
            p["role"] = s
        else:
            p["description"] = s
    return p


def parse_projects(lines: list[str]) -> list[dict]:
    projects: list[dict] = []
    blocks = _blocks(lines)
    for block in blocks:
        cleaned = [_clean(r) for r in block if _clean(r)]
        if not cleaned:
            continue
        first = cleaned[0]
        sep_header = ("|" in first or re.search(r"\s[-–—]\s", first)) and len(first) < 140 \
            and not first.endswith(".")
        short_pair = (len(cleaned) == 2 and all(len(c) < 50 and not c.endswith(".") for c in cleaned)
                      and not first.lower().startswith("stack:"))
        title_desc = (len(cleaned) == 2 and len(first) < 40 and not first.endswith(".")
                      and not cleaned[1].lower().startswith("stack:"))
        single_title = title_desc or (len(cleaned) == 1 and len(first) < 40 and not first.endswith(".")
                        and not first.lower().startswith("stack:"))
        if sep_header or short_pair or single_title:
            projects.append(_project_from_header(block))
            continue
        if not projects:
            projects.append({"name": "", "role": "", "dates": "", "description": "", "bullets": []})
        projects[-1]["bullets"].extend(cleaned)
    return [p for p in projects if p["name"] or p["bullets"]]


# ------------------------------------------------------------------ education / certs
def parse_education(lines: list[str]) -> tuple[list[dict], list[str]]:
    edu: list[dict] = []
    certs: list[str] = []
    in_certs = False
    cur = None
    for raw in lines:
        s = _clean(raw)
        if not s:
            continue
        if re.match(r"^certifications?\s*:?\s*$", s, re.I):
            in_certs = True
            cur = None
            continue
        if in_certs:
            certs.append(s)
            continue
        if s.lower().startswith("coursework"):
            if cur is not None:
                cur["coursework"] = s.split(":", 1)[1].strip() if ":" in s else s
            continue
        if cur is None or cur.get("_closed"):
            cur = {"degree": s, "institution": "", "location": "", "date": ""}
            edu.append(cur)
            continue
        if not cur["institution"]:
            inst, _, loc = s.partition(",")
            cur["institution"] = inst.strip()
            cur["location"] = loc.strip()
            cur["_closed"] = True
            continue
    for e in edu:
        e.pop("_closed", None)
    return edu, certs


def parse_certifications(lines: list[str]) -> list[str]:
    return [_clean(l) for l in lines if _clean(l)]


def parse_resume_text(text: str) -> dict:
    preamble, sections = split_sections(text)
    resume = {"name": "", "email": "", "phone": "", "linkedin": "", "github": "", "contact_info": "",
              "location": "", "summary": "", "skills": [], "experience": [], "projects": [],
              "education": [], "certifications": []}
    resume.update(parse_contact(preamble))
    if "summary" in sections:
        resume["summary"] = "\n".join(l.strip() for l in sections["summary"] if l.strip()).strip()
    resume["skills"] = parse_skills(sections.get("skills", []))
    resume["experience"] = parse_experience(sections.get("experience", []))
    projects = parse_projects(sections.get("projects", []))
    projects += parse_projects(sections.get("ventures", []))
    resume["projects"] = projects
    edu, certs_in_edu = parse_education(sections.get("education", []))
    resume["education"] = edu
    certs = certs_in_edu + parse_certifications(sections.get("certifications", []))
    seen = set()
    resume["certifications"] = [c for c in certs if not (c in seen or seen.add(c))]
    if not resume["name"]:
        slug = ""
        m = re.search(r"linkedin\.com/in/([^\s|•/]+)", "\n".join(preamble))
        if m:
            slug = m.group(1)
        elif resume["email"]:
            slug = resume["email"].split("@")[0]
        slug = re.sub(r"\d+$", "", slug).lower()
        for cn in ("matthew", "matt"):
            if slug.startswith(cn) and len(slug) > len(cn):
                resume["name"] = f"{cn.title()} {slug[len(cn):].title()}"
                break
    if resume["location"]:
        resume["contact_info"] = resume["location"]
    return resume


if __name__ == "__main__":
    import sys
    for f in sys.argv[1:]:
        r = parse_resume_text(open(f, encoding="utf-8").read())
        print("=====", f)
        print(json.dumps(r, indent=1, ensure_ascii=False))
