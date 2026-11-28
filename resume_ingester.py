"""Domain-tagged resume ingestion from master.txt.

Parses master.txt into ResumeSection rows, auto-tags each piece of content
using the locked domain map, and supports interactive review.
"""

import json
import os
import re
from typing import Dict, List, Optional

# Locked domain tag map from user questionnaire.
# Each key is normalized text; value is a list of domain tags.
LOCKED_DOMAIN_MAP: Dict[str, List[str]] = {
    # Generated from the user-locked domain tag map. Keys are normalized.
    "professionalmanifesto": ["general"],
    "pythonflasktkinterselenium": ["technology"],
    "apiarchitecturerestjwt": ["technology"],
    "ragvectordbschromadb": ["technology"],
    "cicddocker": ["technology"],
    "multiagentaimcp": ["technology"],
    "unixlinuxadminbashzsh": ["technology"],
    "windowsserverdesktopxp11": ["technology"],
    "voiparchitectureepygi": ["technology"],
    "pointofsaleposdesign": ["technology", "operations", "general"],
    "hardwarediagnosticsrepair": ["technology", "operations"],
    "vulnerabilityassessmentopenvas": ["technology"],
    "networkanalysisnmapburp": ["technology"],
    "fraudscoringapissubuno": ["technology"],
    "datascrapingetl": ["technology"],
    "kycamlprotocols": ["technology"],
    "transportationmanagementtms": ["transportation", "operations"],
    "supplychainoptimization": ["transportation", "operations"],
    "inventorywarehouselogic": ["transportation", "operations"],
    "plbudgetoversight": ["transportation", "operations"],
    "foodsafetyservsafe": ["food-service"],
    "peacock": ["technology"],
    "sasha": ["technology"],
    "multiclipapachegenie": ["technology"],
    "transfercli": ["technology"],
    "m5digitalinc": ["technology"],
    "itspecialistautomationarchitect": ["technology"],
    "logisticsdeliverycontractor": ["transportation"],
    "independentlogisticsspecialist": ["transportation"],
    "thecastrorestauranthotelplacercounty": ["food-service"],
    "kitchenoperationsleadcook": ["food-service"],
    "ontracfinalmile": ["transportation", "general"],
    "warehouseassociatepackagehandler": ["transportation", "general"],
    "vangroningensonsinc": ["transportation", "operations", "technology"],
    "transportationcoordinatortransportationdirector": ["transportation", "operations", "technology"],
    "goldenvalleytruckingcorpbrokerageinc": ["transportation", "operations"],
    "brokeroperationsmanager": ["transportation", "operations"],
    "echogloballogistics": ["transportation"],
    "salesrepresentative": ["transportation"],
    "t3directmarketing": ["sales", "general"],
    "supervisingteamlead": ["sales", "general"],
    "emptytruckstrevinotruckingllc": ["transportation", "operations"],
    "businessoperationsmanager": ["transportation", "operations"],
    "popsbargainoutlet": ["technology", "operations"],
    "itsystemsimplementationleadwarehouse": ["technology", "operations"],
    "directlinetechnologies": ["sales", "general"],
    "professionalfundraiser": ["sales", "general"],
    "hilmardairy": ["operations"],
    "dairyoperationstechnician": ["operations"],
    "collectechsystems": ["sales", "general"],
    "financialsystemsanalysttopcollector": ["sales", "general"],
    "patriotimagingkeydatasystems": ["sales", "general"],
    "leadgenerationspecialistapprentice": ["sales", "general"],
    "gcservices": ["general", "customer-service"],
    "ttycommunicationsspecialistgovcontractor": ["general", "customer-service"],
    "rentacenterpizzahut": ["transportation", "food-service"],
    "logisticsdeliveryspecialist": ["transportation", "food-service"],
    "primeshinecarwash": ["operations"],
    "operationstechnician": ["operations"],
    "fintechmerchantoperationspaxfulplatform": ["technology"],
    "aolwarezgrouplogicxvidsspamengine": ["technology"],
    "pathosincprotocloud": ["technology"],
    "independentitconsultant": ["technology", "general"],
    "associateofscienceincomputerscienceinprogress": ["all"],
    "modestojuniorcollegemodestoca": ["all"],
    "cpstcertifiedprofessionalseleniumtester": ["technology"],
    "ascpapisecuritycertifiedprofessional": ["technology"],
    "cyberproudsecurityapprentice": ["technology"],
    "servsafefoodhandlercertified": ["food-service"],
    "gedacquiredatage17acceleratedcompletion": ["all"],
}


DOMAIN_OPTIONS = ["technology", "transportation", "food-service", "operations", "sales", "customer-service", "general", "all"]


def _normalize_key(text: str) -> str:
    return re.sub(r"[^a-z0-9]", "", text.lower()).strip()


def suggest_domains(text: str, section_type: str = "") -> List[str]:
    """Suggest domain tags for a piece of resume content using the locked map."""
    if section_type == "education":
        return ["all"]
    if section_type == "contact":
        return ["all"]
    if section_type == "summary":
        # Summary was locked to a single domain tag.
        return list(LOCKED_DOMAIN_MAP.get("professionalmanifesto", ["general"]))

    # Try exact match first
    key = _normalize_key(text)
    if key in LOCKED_DOMAIN_MAP:
        return list(LOCKED_DOMAIN_MAP[key])

    # Partial substring match against locked keys
    for locked_text, domains in LOCKED_DOMAIN_MAP.items():
        if key in locked_text or locked_text in key:
            return list(domains)

    # Fallback: keyword spotting
    text_lower = text.lower()
    tags: set = set()
    if any(k in text_lower for k in ["python", "selenium", "api", "docker", "ci/cd", "chromadb", "mcp", "nmap", "openvas", "subuno", "jwt", "rag", "etl", "kyc"]):
        tags.add("technology")
    if any(k in text_lower for k in ["truck", "dispatch", "carrier", "freight", "logistics", "transportation", "tms", "load", "driver", "route", "shipment"]):
        tags.add("transportation")
    if any(k in text_lower for k in ["kitchen", "cook", "food", "servsafe", "meal", "restaurant", "hospitality"]):
        tags.add("food-service")
    if any(k in text_lower for k in ["operations", "warehouse", "inventory", "p\u0026l", "budget", "efficiency", "process"]):
        tags.add("operations")
    if any(k in text_lower for k in ["sales", "b2b", "lead generation", "fundraising", "appointment", "collector"]):
        tags.add("sales")
    if any(k in text_lower for k in ["customer", "communication", "inquiry", "service"]):
        tags.add("customer-service")

    if not tags:
        tags.add("general")

    return sorted(tags)


def parse_master_txt(path: str) -> List[Dict]:
    """Parse master.txt into a list of candidate ResumeSection dicts."""
    with open(path, "r", encoding="utf-8") as f:
        raw = f.read()
    lines = raw.splitlines()

    sections: List[Dict] = []

    # Header
    name = "Matthew Trevino"
    title = ""
    location = "Turlock, CA 95380"
    email = "mtrevino1983@gmail.com"
    phone = "(209) 417-1983"
    linkedin = "linkedin.com/in/matthewtrevino1983"
    github = "github.com/m5trevino"

    for i, line in enumerate(lines[:10]):
        if i == 0 and "TREVINO DOCTRINE" not in line:
            name = line.strip().lstrip("# ").strip() or name
        if "Location:" in line:
            location = line.split("Location:", 1)[1].strip()
        if "Contact:" in line:
            extracted = _extract_contact(line)
            email = email or extracted.get("email", "")
            phone = phone or extracted.get("phone", "")
        if "Digital:" in line:
            extracted = _extract_contact(line)
            linkedin = linkedin or extracted.get("linkedin", "")
            github = github or extracted.get("github", "")
        if i == 1:
            title = line.strip()

    sections.append({
        "section_type": "contact",
        "title": name,
        "subtitle": title,
        "location": location,
        "body_text": "",
        "bullets": [],
        "metadata": {"email": email, "phone": phone, "linkedin": linkedin, "github": github},
    })

    # Parse remaining sections by emoji/keyword headers
    current_section: Optional[str] = None
    section_buffer: List[str] = []

    def flush_section(section: Optional[str], buf: List[str]) -> None:
        if not section or not buf:
            return
        text = "\n".join(buf).strip()
        if section == "summary":
            sections.append({
                "section_type": "summary",
                "title": "Professional Summary",
                "body_text": text,
                "bullets": [],
                "metadata": {},
            })
        elif section == "skills":
            _parse_skills(text, sections)
        elif section == "projects":
            _parse_projects(text, sections)
        elif section in ("experience", "ventures", "consulting"):
            _parse_experience(text, sections, section)
        elif section == "education":
            _parse_education(text, sections)
        elif section == "footer":
            pass

    for line in lines[1:]:
        sec = _section_header(line)
        if sec:
            flush_section(current_section, section_buffer)
            current_section = sec
            section_buffer = []
        else:
            section_buffer.append(line)
    flush_section(current_section, section_buffer)

    return sections


def _extract_contact(line: str) -> Dict[str, str]:
    out: Dict[str, str] = {}
    emails = re.findall(r"[\w.-]+@[\w.-]+\.\w+", line)
    if emails:
        out["email"] = emails[0]
    phones = re.findall(r"\(?\d{3}\)?[-.\s]?\d{3}[-.\s]?\d{4}", line)
    if phones:
        out["phone"] = phones[0]
    linkedins = re.findall(r"linkedin\.com/[^\s|]+", line)
    if linkedins:
        out["linkedin"] = linkedins[0]
    githubs = re.findall(r"github\.com/[^\s|]+", line)
    if githubs:
        out["github"] = githubs[0]
    return out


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


def _parse_skills(text: str, sections: List[Dict]) -> None:
    """Parse the tabular skills block."""
    rows = [ln for ln in text.splitlines() if ln.strip() and not ln.strip().startswith("-")]
    if not rows:
        return
    categories = [c.strip().rstrip(":") for c in rows[0].split("\t")]
    for row in rows[1:]:
        cells = row.split("\t")
        for idx, cell in enumerate(cells):
            cell = cell.strip()
            if not cell:
                continue
            cat = categories[idx] if idx < len(categories) else ""
            sections.append({
                "section_type": "skill",
                "title": cell,
                "subtitle": cat,
                "body_text": "",
                "bullets": [],
                "metadata": {},
            })


def _parse_projects(text: str, sections: List[Dict]) -> None:
    """Parse project blocks."""
    lines = text.splitlines()
    i = 0
    while i < len(lines):
        line = lines[i].strip()
        if not line:
            i += 1
            continue

        name = ""
        role = ""
        description = ""
        bullets: List[str] = []

        if any(sep in line for sep in ["–", "—", "|"]) or " - " in line:
            for sep in ["–", "—", "|"]:
                if sep in line:
                    parts = [p.strip() for p in line.split(sep, 1)]
                    name = parts[0]
                    rest = parts[1] if len(parts) > 1 else ""
                    if "|" in rest:
                        role, _, desc = rest.partition("|")
                        role = role.strip()
                        description = desc.strip()
                    else:
                        role = rest
                    break
        else:
            name = line

        i += 1
        while i < len(lines) and not lines[i].strip():
            i += 1

        desc_lines: List[str] = []
        while i < len(lines):
            bl = lines[i].strip()
            if not bl:
                i += 1
                continue
            if bl.startswith("-") or bl.startswith("•"):
                break
            if any(sep in bl for sep in ["–", "—", "|"]) and ("Lead" in bl or "Developer" in bl or "Architect" in bl or "Manager" in bl):
                break
            desc_lines.append(bl)
            i += 1
        description = (description + " " + " ".join(desc_lines)).strip()

        while i < len(lines):
            bl = lines[i].strip()
            if not bl:
                i += 1
                continue
            if bl.startswith("-") or bl.startswith("•"):
                bullets.append(bl.lstrip("-• ").strip())
                i += 1
            else:
                break

        if name:
            sections.append({
                "section_type": "project",
                "title": name,
                "subtitle": role,
                "body_text": description,
                "bullets": bullets,
                "metadata": {},
            })


def _is_date(text: str) -> bool:
    return bool(re.search(r"\b(19|20)\d{2}\b|Present|Seasonal|Month\s+\d+|\d{1,2}/\d{1,2}/\d{2,4}", text, flags=re.I))


def _parse_experience(text: str, sections: List[Dict], source: str) -> None:
    """Parse experience blocks including professional experience, ventures, and consulting."""
    lines = text.splitlines()
    i = 0
    pending_venture: Optional[Dict] = None

    while i < len(lines):
        line = lines[i].strip()
        if not line:
            i += 1
            continue

        # Ventures/Consulting format: Name | Role | Year
        if source in ("ventures", "consulting") and (" | " in line or " – " in line or " — " in line):
            if pending_venture:
                sections.append(pending_venture)
                pending_venture = None
            for sep in [" | ", " – ", " — "]:
                if sep in line:
                    parts = [p.strip() for p in line.split(sep)]
                    break
            else:
                parts = [line]

            name = parts[0]
            role = parts[1] if len(parts) > 1 else ""
            dates = parts[2] if len(parts) > 2 else ""

            # Collect description/bullets until next venture header.
            body: List[str] = []
            i += 1
            while i < len(lines):
                bl = lines[i].strip()
                if not bl:
                    i += 1
                    continue
                if _section_header(bl) is not None:
                    break
                if (" | " in bl or " – " in bl or " — " in bl) and (_is_date(bl) or any(t in bl for t in ["Architect", "Lead", "Developer", "Founder", "Manager", "Specialist", "Consultant"])):
                    break
                body.append(bl)
                i += 1

            sections.append({
                "section_type": "experience",
                "title": role,
                "subtitle": name,
                "location": "",
                "dates": dates,
                "body_text": "",
                "bullets": [b.lstrip("-• ").strip() for b in body],
                "metadata": {"source": source},
            })
            continue

        # Professional experience format:
        #   M5 Digital, Inc. • Turlock, CA
        #   IT Specialist & Automation Architect | 01/2020 – Present
        if "•" in line and not line.startswith("-") and not line.startswith("•"):
            parts = [p.strip() for p in line.split("•", 1)]
            company = parts[0]
            location = parts[1] if len(parts) > 1 else ""
            i += 1
            role = ""
            dates = ""
            if i < len(lines):
                nxt = lines[i].strip()
                if nxt and (" | " in nxt or " - " in nxt or "–" in nxt or "—" in nxt or " - " in nxt or re.search(r"\b(19|20)\d{2}\b|Present|Seasonal", nxt, flags=re.I)):
                    for sep in [" | ", " - ", " – ", " — ", " - "]:
                        if sep in nxt:
                            rp = [p.strip() for p in nxt.split(sep)]
                            role, dates = rp[0], rp[1] if len(rp) > 1 else ""
                            break
                    else:
                        # Date on the same line with no separator, treat whole line as role/dates
                        role = nxt
                    i += 1
            body: List[str] = []
            while i < len(lines):
                bl = lines[i].strip()
                if not bl:
                    i += 1
                    continue
                if _section_header(bl) is not None:
                    break
                # Next company header contains a bullet separator but is not itself a bullet item.
                if "•" in bl and not bl.startswith("•") and not bl.startswith("-"):
                    break
                # Role/date header for next entry (no bullet) - but only if next line after that is a body bullet
                if i + 1 < len(lines) and (" | " in bl or " – " in bl or " — " in bl or " - " in bl) and _is_date(bl):
                    nxt2 = lines[i + 1].strip()
                    if nxt2 and not nxt2.startswith("-") and not nxt2.startswith("•") and not _section_header(nxt2):
                        break
                body.append(bl)
                i += 1

            if company or role:
                sections.append({
                    "section_type": "experience",
                    "title": role,
                    "subtitle": company,
                    "location": location,
                    "dates": dates,
                    "body_text": "",
                    "bullets": [b.lstrip("-• ").strip() for b in body],
                    "metadata": {"source": source},
                })
            continue

        i += 1


def _parse_education(text: str, sections: List[Dict]) -> None:
    """Parse education block."""
    lines = text.splitlines()
    in_certs = False
    for line in lines:
        line = line.strip()
        if not line:
            continue
        if "Certifications:" in line or line.lower().startswith("certifications"):
            in_certs = True
            continue
        if in_certs:
            cert = line.lstrip("-• ").strip()
            if cert and cert not in ("Coursework:",):
                sections.append({
                    "section_type": "certification",
                    "title": cert,
                    "body_text": "",
                    "bullets": [],
                    "metadata": {},
                })
            continue
        if "Coursework:" in line:
            continue
        if "Associate" in line or "Bachelor" in line or "GED" in line or "College" in line or "University" in line:
            degree = line
            institution = ""
            if ("College" in line or "University" in line) and "," in line:
                institution = line
                degree = ""
            sections.append({
                "section_type": "education",
                "title": degree,
                "subtitle": institution,
                "body_text": "",
                "bullets": [],
                "metadata": {},
            })


def auto_tag_sections(sections: List[Dict]) -> List[Dict]:
    """Add suggested domain tags to each section using the locked map."""
    for s in sections:
        if s["section_type"] == "contact":
            s["domains"] = ["all"]
        elif s["section_type"] == "education":
            s["domains"] = ["all"]
        else:
            text = s.get("title", "")
            if s.get("subtitle"):
                text += " " + s["subtitle"]
            if s.get("body_text"):
                text += " " + s["body_text"]
            s["domains"] = suggest_domains(text, s["section_type"])
    return sections


if __name__ == "__main__":
    import sys
    path = sys.argv[1] if len(sys.argv) > 1 else "master.txt"
    sections = parse_master_txt(path)
    sections = auto_tag_sections(sections)
    print(json.dumps(sections, indent=2))
