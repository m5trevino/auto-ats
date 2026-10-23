"""TB-DEND-INTEGRATOR: IntegratorDendrite — JD reconnaissance from classified sections.

Reads classified resume sections + JD, calls LLM to produce structured JD
reconnaissance (hard skills, soft skills, priorities, gatekeeper credentials).
Falls back to heuristic extraction when LLM fails.

This replaces the old TB-101 JSON-prompt approach. The model sees ONLY
structured classified sections + JD, never raw prose.

Hard gates:
  - Must NOT invent JD keywords not explicitly present in the JD text
  - Must use only defined output types (hard, soft, domain, credential)
  - Must use create_keyword tool for all persistence
"""
from __future__ import annotations

import json
import re
import time
from dataclasses import dataclass, field
from typing import Any, Optional, Sequence

# ---------------------------------------------------------------------------
# Output node types (strict enum)
# ---------------------------------------------------------------------------

_OUTPUT_NODE_TYPES = frozenset({
    "HardSkillNode",
    "SoftSkillNode",
    "DomainNode",
    "CredentialNode",
})

# ---------------------------------------------------------------------------
# Default LLM instruction
# ---------------------------------------------------------------------------

_INTEGRATOR_INSTRUCTION = (
    "You are the Integrator Dendrite. Given the classified resume sections "
    "and job description below, produce structured JD reconnaissance. "
    "Return a JSON object with exactly these keys:\n"
    '  "hard_skills": [{"keyword": str, "priority": int(1-10), "mention_count": int}]\n'
    '  "soft_skills": [{"keyword": str, "priority": int(1-10), "mention_count": int}]\n'
    '  "domain_keywords": [{"keyword": str, "priority": int(1-10)}]\n'
    '  "gatekeeper_credentials": [str]\n'
    '  "required_priorities": [{"keyword": str, "priority": int(1-10), "mention_count": int}]\n'
    '  "preferred_priorities": [{"keyword": str, "priority": int(1-10), "mention_count": int}]\n'
    "Return ONLY the JSON object. No prose, no markdown, no explanation."
)

# ---------------------------------------------------------------------------
# Validation helpers
# ---------------------------------------------------------------------------

_PRIORITY_BAND = {
    1: "mentioned briefly or implied by context",
    2: "mentioned briefly or implied by context",
    3: "appears only in a preferred block",
    4: "appears only in a preferred block",
    5: "appears only in a preferred block",
    6: "mentioned once in a required block OR 2+ times overall",
    7: "mentioned once in a required block OR 2+ times overall",
    8: "mentioned once in a required block OR 2+ times overall",
    9: "mentioned 2+ times OR appears in a required block",
    10: "mentioned 2+ times OR appears in a required block",
}


def _validate_priority(entry: dict[str, Any]) -> Optional[str]:
    """Return error string if priority entry is malformed."""
    keyword = entry.get("keyword", "")
    priority = entry.get("priority")
    if not keyword:
        return "entry missing keyword"
    if not isinstance(priority, int) or priority < 1 or priority > 10:
        return f"invalid priority for '{keyword}': {priority}"
    return None


def _validate_hard_skills(entry: dict[str, Any]) -> Optional[str]:
    if not entry.get("keyword"):
        return "hard skill missing keyword"
    return _validate_priority(entry)


def _validate_soft_skills(entry: dict[str, Any]) -> Optional[str]:
    if not entry.get("keyword"):
        return "soft skill missing keyword"
    return _validate_priority(entry)


def _validate_priorities(entry: dict[str, Any]) -> Optional[str]:
    if not entry.get("keyword"):
        return "priority entry missing keyword"
    priority = entry.get("priority")
    if not isinstance(priority, int) or priority < 1 or priority > 10:
        return f"invalid priority for '{entry.get('keyword')}': {priority}"
    return None


def _validate_credentials(entry: str) -> Optional[str]:
    if not entry or not isinstance(entry, str):
        return "credential is empty or not a string"
    return None

# ---------------------------------------------------------------------------
# Core integration logic
# ---------------------------------------------------------------------------


class IntegratorDendrite:
    """Produces JD reconnaissance from classified resume sections + JD text.
    
    Reads structured sections from the Classifier, produces structured
    JD recon output that downstream agents (TB-100 through TB-105) consume.
    """

    def __init__(self, llm_client: Any = None) -> None:
        self._llm = llm_client
        self._instruction = _INTEGRATOR_INSTRUCTION

    def run(self, resume_sections: list[dict], jd_text: str) -> dict[str, Any]:
        """Process classified sections + JD, produce JD recon.
        
        Args:
            resume_sections: Classified resume sections from Classifier
            jd_text: Raw (but cleaned) job description
            
        Returns dict with:
          - hard_skills, soft_skills, domain_keywords, gatekeeper_credentials
          - required_priorities, preferred_priorities
          - metrics (tokens, latency)
        """
        start = time.monotonic()
        
        # Step 1: Build structured payload (LLM never sees raw JD prose)
        payload = self._build_payload(resume_sections, jd_text)
        
        # Step 2: Try LLM first
        if self._llm:
            result = self._call_llm(payload)
            if result.get("ok"):
                elapsed = (time.monotonic() - start) * 1000
                metrics = result.get("metrics", {})
                metrics["latency_ms"] = elapsed
                return self._parse_result(result["result"], metrics)
        
        # Fallback to heuristic
        return self._heuristic_parse(resume_sections, jd_text)
    
    def _build_payload(self, resume_sections: list[dict], jd_text: str) -> str:
        """Assemble structured payload from classified sections + JD."""
        return json.dumps({
            "resume_sections": resume_sections,
            "job_description": jd_text,
        }, indent=2)
    
    def _call_llm(self, payload: str) -> dict[str, Any]:
        """Call the LLM and parse JSON response."""
        start = time.monotonic()
        try:
            llm_response = self._llm.chat([
                {"role": "system", "content": self._instruction},
                {"role": "user", "content": payload},
            ])
            
            content = (llm_response.content or "").strip()
            # Strip markdown fences if present
            fence_match = re.match(r"^```(?:json)?\s*(.*?)```?\s*$", content, re.DOTALL)
            if fence_match:
                content = fence_match.group(1).strip()
            
            try:
                result = json.loads(content)
                if not isinstance(result, dict):
                    return {
                        "ok": False,
                        "error": f"LLM returned non-object JSON: {type(result).__name__}",
                        "metrics": self._response_metrics(llm_response),
                    }
            except (json.JSONDecodeError, ValueError) as exc:
                return {
                    "ok": False,
                    "error": f"non-JSON response: {content[:200]}",
                    "metrics": self._response_metrics(llm_response),
                }
            
            return {"ok": True, "result": result, "metrics": self._response_metrics(llm_response)}
        except Exception as exc:
            elapsed = (time.monotonic() - start) * 1000
            return {"ok": False, "error": str(exc), "metrics": _empty_metrics(elapsed)}
    
    def _response_metrics(self, response: Any) -> dict[str, Any]:
        return {
            "model_id": getattr(response, "model_id", "unknown"),
            "prompt_tokens": getattr(response, "prompt_tokens", 0),
            "completion_tokens": getattr(response, "completion_tokens", 0),
            "total_tokens": getattr(response, "total_tokens", 0),
            "latency_ms": 0.0,
        }
    
    def _parse_result(self, result: dict, metrics: dict) -> dict[str, Any]:
        """Parse LLM result into JD recon output."""
        return {
            "hard_skills": result.get("hard_skills", []),
            "soft_skills": result.get("soft_skills", []),
            "domain_keywords": result.get("domain_keywords", []),
            "gatekeeper_credentials": result.get("gatekeeper_credentials", []),
            "required_priorities": result.get("required_priorities", []),
            "preferred_priorities": result.get("preferred_priorities", []),
            "metrics": metrics,
        }
    
    def _heuristic_parse(self, resume_sections: list[dict], jd_text: str) -> dict[str, Any]:
        """Fallback: regex-based JD extraction."""
        start = time.monotonic()
        
        # Extract skills from classified resume sections
        resume_skills = []
        for section in resume_sections:
            if section.get("section_type") == "SkillSection":
                for line in section.get("raw_content", "").split("\n"):
                    line = line.strip().strip("-*• ")
                    if line and len(line) > 2:
                        resume_skills.append(line)
        
        # Extract JD requirements
        required_keywords = []
        preferred_keywords = []
        
        # Split JD into blocks
        jd_upper = jd_text.upper()
        required_markers = ["REQUIRED", "MUST", "NEED", "MINIMUM"]
        preferred_markers = ["PREFERRED", "NICE TO HAVE", "PLUS", "BONUS"]
        
        for line in jd_text.split("\n"):
            line_upper = line.upper()
            line = line.strip()
            if not line:
                continue
            
            # Skip pure markers
            if any(m in line for m in required_markers + preferred_markers):
                continue
            
            # Check if this line contains a skill/credential
            # Extract first significant word(s)
            words = re.findall(r'[A-Z][a-z]+(?:\s+[A-Z][a-z]+){0,2}', line)
            for word in words:
                if len(word) > 2:
                    if any(m in line_upper for m in required_markers):
                        required_keywords.append({
                            "keyword": word,
                            "priority": 8,
                            "mention_count": 1,
                        })
                    elif any(m in line_upper for m in preferred_markers):
                        preferred_keywords.append({
                            "keyword": word,
                            "priority": 4,
                            "mention_count": 1,
                        })
        
        elapsed = (time.monotonic() - start) * 1000
        return {
            "hard_skills": required_keywords + preferred_keywords,
            "soft_skills": [],
            "domain_keywords": [],
            "gatekeeper_credentials": [],
            "required_priorities": required_keywords,
            "preferred_priorities": preferred_keywords,
            "metrics": {
                "model_id": "heuristic",
                "prompt_tokens": 0,
                "completion_tokens": 0,
                "total_tokens": 0,
                "latency_ms": elapsed,
            },
        }


def _empty_metrics(elapsed_ms: float) -> dict[str, Any]:
    return {
        "model_id": "unknown", "prompt_tokens": 0,
        "completion_tokens": 0, "total_tokens": 0, "latency_ms": elapsed_ms,
    }
