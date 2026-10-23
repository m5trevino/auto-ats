"""TB-DEND-RECEPTOR: ReceptorDendrite — Deterministic text cleaner.

Pure, stateless artifact-transformer. Processes raw master.txt and job
description text through deterministic cleaning, normalizing:
  1. Collapse runs of 4+ blank lines to 2.
  2. Strip trailing whitespace from every line.
  3. Normalize en-dash/em-dash dates to hyphen.
  4. Normalize section headers to standard form.
  5. Strip markdown formatting artifacts.

NO LLM calls. NO graph writes. Returns cleaned text + compression metrics.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Optional


# ---------------------------------------------------------------------------
# Data shapes
# ---------------------------------------------------------------------------

@dataclass
class ReceptorOutput:
    """Return value from the ReceptorDendrite."""
    cleaned_text: str
    compression_ratio: float          # chars_out / chars_in  (0.0 — 1.0)
    bytes_original: int
    bytes_cleaned: int
    whitespace_removed: int
    lines_original: int
    lines_cleaned: int
    sections_found: list[str]         # normalized section headers
    date_normalized: int              # count of en-dash dates fixed


# ---------------------------------------------------------------------------
# Deterministic cleaners
# ---------------------------------------------------------------------------

_EXCESS_BLANK = re.compile(r"\n{4,}")       # 4+ consecutive newlines
_EN_DASH_DATE = re.compile(r"(\d{2}/\d{4})\s*[–—]\s*(.+?)(?:\n|$)")  # 01/2020 – Present
_SECTION_HEADER = re.compile(r"^(#{1,6}|[-=]{3,}|[A-Z\s&-]+)$")     # header patterns
_MARKDOWN_BULLET = re.compile(r"^[\s]*[-*•]\s+", re.MULTILINE)     # bullet markers
_MARKDOWN_BOLD = re.compile(r"\*\*(.*?)\*\*")                       # **bold**
_MARKDOWN_HL = re.compile(r"__(.*?)__")                             # __highlight__


# Standard section headers — normalize to these
_SECTION_MAP = {
    "PROFESSIONAL MANIFESTO": "summary",
    "CORE COMPETENCIES": "skills",
    "CORE SKILLS": "skills",
    "SKILLS": "skills",
    "SKILL": "skills",
    "TECHNICAL PROJECTS": "projects",
    "PROJECTS": "projects",
    "PROJECT": "projects",
    "PROFESSIONAL EXPERIENCE": "experience",
    "EXPERIENCE": "experience",
    "WORK EXPERIENCE": "experience",
    "EMPLOYMENT": "experience",
    "FOUNDATIONAL VENTURES": "ventures",
    "EDUCATION": "education",
    "DEGREES": "education",
    "ACADEMIC": "education",
    "CONTINUOUS CONSULTING": "consulting",
    "CONSULTING": "consulting",
    "CERTIFICATIONS": "certifications",
    "CERTIFICATES": "certifications",
    "LICENSES": "certifications",
}


def strip_raw(raw: str) -> str:
    """Deterministic whitespace cleaning.
    
    Steps (applied in order):
      1. Collapse runs of 4+ blank lines to 2.
      2. Strip trailing whitespace from every line.
      3. Strip leading / trailing blank space on the whole string.
    """
    raw = _EXCESS_BLANK.sub("\n\n", raw)
    raw = "\n".join(line.rstrip() for line in raw.splitlines())
    raw = raw.strip()
    return raw


def normalize_dates(text: str) -> tuple[str, int]:
    """Fix en-dash dates to hyphen dates. Returns (cleaned, count)."""
    count = 0
    
    def replace_en_dash(match):
        nonlocal count
        count += 1
        start = match.group(1)
        end = match.group(2).strip()
        return f"{start} - {end}"
    
    text = _EN_DASH_DATE.sub(replace_en_dash, text)
    return text, count


def normalize_headers(text: str) -> tuple[str, list[str]]:
    """Extract and normalize section headers. Returns (text, headers).
    
    Key: keeps original header line intact, only marks the section type.
    The Classifier will do the actual section detection.
    """
    headers = []
    
    # Find lines that match section headers
    lines = text.split("\n")
    clean_lines = []
    for line in lines:
        stripped = line.strip()
        
        # Check if this is a known header — keep the original line
        for original, canonical in _SECTION_MAP.items():
            normalized = original.upper().replace(" ", "").replace("-", "").replace("&", "")
            if len(original) > 3 and normalized in stripped.upper().replace(" ", "").replace("-", ""):
                headers.append(canonical)
                # Add a marker that Classifier can detect
                clean_lines.append(f"### {canonical.upper()}")
                break
        else:
            clean_lines.append(line)
    
    return "\n".join(clean_lines), headers


def strip_formatting(text: str) -> str:
    """Remove markdown formatting artifacts while preserving meaning."""
    # Remove emoji (keep text around it)
    text = re.sub(r"[\U0001F600-\U0001F64F\U0001F300-\U0001F5FF\U0001F680-\U0001F6FF]", " ", text)
    
    # Convert **bold** to plain text (remove markers)
    text = _MARKDOWN_BOLD.sub(r"\1", text)
    text = _MARKDOWN_HL.sub(r"\1", text)
    
    # Normalize bullets to consistent format
    text = _MARKDOWN_BULLET.sub("  ", text)
    
    return text


def clean(text: str) -> ReceptorOutput:
    """Run the full deterministic cleaning pipeline.
    
    Steps:
      1. Strip whitespace (collapse blank lines, trim)
      2. Normalize dates (en-dash → hyphen)
      3. Normalize headers
      4. Strip formatting artifacts
    """
    # Step 1: Basic cleaning
    original_bytes = len(text.encode("utf-8"))
    original_lines = len(text.splitlines())
    
    text = strip_raw(text)
    
    # Step 2: Normalize dates
    text, date_count = normalize_dates(text)
    
    # Step 3: Normalize headers
    text, headers = normalize_headers(text)
    
    # Step 4: Strip formatting
    text = strip_formatting(text)
    
    # Calculate metrics
    cleaned_bytes = len(text.encode("utf-8"))
    cleaned_lines = len(text.splitlines())
    
    if original_bytes == 0:
        compression_ratio = 0.0
    else:
        compression_ratio = cleaned_bytes / original_bytes
    
    return ReceptorOutput(
        cleaned_text=text,
        compression_ratio=compression_ratio,
        bytes_original=original_bytes,
        bytes_cleaned=cleaned_bytes,
        whitespace_removed=original_bytes - cleaned_bytes,
        lines_original=original_lines,
        lines_cleaned=cleaned_lines,
        sections_found=headers,
        date_normalized=date_count,
    )
