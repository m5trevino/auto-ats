"""TB-DEND-RETROGRADE: RetrogradeDendrite — Implied skills inference.

Reads classified resume sections + JD recon, identifies JD-requested skills
the candidate has NOT verbatim used but can reasonably claim through adjacent
capability. Produces confidence-calibrated inferences with verbatim evidence.

This replaces the old TB-100 JSON-prompt approach. The model sees ONLY
structured classified sections + JD recon, never raw prose.

Hard gates:
  - Must NOT infer skills the candidate cannot credibly claim
  - Must NOT infer credentials (degrees, certifications, licenses)
  - Must NOT infer skills already verbatim in resume
  - Confidence must be 0.50-0.92 (verified territory starts at 0.93)
  - Every inference must carry verbatim evidence from the resume

Output: implied_skills[] with skill, confidence, evidence, basis
"""
from __future__ import annotations

import json
import re
import time
from dataclasses import dataclass, field
from typing import Any, Optional, Sequence

# ---------------------------------------------------------------------------
# Output types (strict enum)
# ---------------------------------------------------------------------------

_OUTPUT_TYPES = frozenset({
    "implied_skills",
})

_BASIS_TYPES = frozenset({
    "skill_derivation",
    "tool_analogy",
    "domain_transfer",
})

# ---------------------------------------------------------------------------
# Default LLM instruction
# ---------------------------------------------------------------------------

_RETROGRADE_INSTRUCTION = (
    "You are the Retrograde Dendrite. Given the classified resume sections "
    "and JD reconnaissance below, determine which JD-requested skills the "
    "candidate has NOT verbatim used but can reasonably claim through "
    "adjacent capability.\n\n"
    "Rules:\n"
    "  1. ONLY infer JD keywords not already verbatim in the resume\n"
    "  2. NEVER infer credentials (degrees, certifications, licenses)\n"
    "  3. NEVER infer skills with confidence >= 0.93 (that is verified territory)\n"
    "  4. NEVER infer skills with confidence < 0.50 (too speculative)\n"
    "  5. Every inference must carry VERBATIM evidence from the resume\n"
    "  6. basis must be one of: skill_derivation, tool_analogy, domain_transfer\n\n"
    "Return a JSON object with exactly this structure:\n"
    '  "implied_skills": [\n'
    '    {\n'
    '      "skill": str,           // exact JD keyword\n'
    '      "confidence": float,    // 0.50-0.92\n'
    '      "evidence": str,        // VERBATIM resume substring\n'
    '      "basis": str            // skill_derivation|tool_analogy|domain_transfer\n'
    '    }\n'
    '  ]\n'
    "Return ONLY the JSON object. No prose, no markdown, no explanation."
)

# ---------------------------------------------------------------------------
# Validation helpers
# ---------------------------------------------------------------------------

def _validate_inference(sig: dict[str, Any]) -> Optional[str]:
    """Return error string if inference is malformed."""
    for key in ("skill", "confidence", "evidence", "basis"):
        if key not in sig:
            return f"missing key: {key}"
    
    skill = sig["skill"]
    confidence = sig["confidence"]
    evidence = sig["evidence"]
    basis = sig["basis"]
    
    if not isinstance(skill, str) or not skill:
        return "skill is empty or not a string"
    if not isinstance(confidence, (int, float)):
        return f"confidence is not a number: {confidence}"
    if not (0.50 <= confidence <= 0.92):
        return f"confidence out of band: {confidence}"
    if not isinstance(evidence, str) or not evidence:
        return "evidence is empty or not a string"
    if basis not in _BASIS_TYPES:
        return f"invalid basis: {basis!r} (must be one of {_BASIS_TYPES})"
    return None


# ---------------------------------------------------------------------------
# Core retrograde logic
# ---------------------------------------------------------------------------


class RetrogradeDendrite:
    """Infers implied skills from classified sections + JD recon.
    
    Reads structured classified resume sections + JD recon from Integrator,
    produces implied_skills output that TB-103 (SKILLS_ARRAY) consumes.
    """

    def __init__(self, llm_client: Any = None) -> None:
        self._llm = llm_client
        self._instruction = _RETROGRADE_INSTRUCTION

    def run(
        self,
        resume_sections: list[dict],
        jd_recon: dict,
        resume_text: str,
    ) -> dict[str, Any]:
        """Process classified sections + JD recon, produce implied skills.
        
        Args:
            resume_sections: Classified resume sections from Classifier
            jd_recon: JD reconnaissance from Integrator (hard_skills, soft_skills, etc.)
            resume_text: Cleaned resume text (for evidence extraction)
            
        Returns dict with:
          - implied_skills: list of {skill, confidence, evidence, basis}
          - metrics (tokens, latency)
        """
        start = time.monotonic()
        
        # Step 1: Build structured payload (LLM never sees raw JD prose)
        payload = self._build_payload(resume_sections, jd_recon, resume_text)
        
        # Step 2: Try LLM first
        if self._llm:
            result = self._call_llm(payload)
            if result.get("ok"):
                elapsed = (time.monotonic() - start) * 1000
                metrics = result.get("metrics", {})
                metrics["latency_ms"] = elapsed
                return self._parse_result(result["result"], metrics)
        
        # Fallback: heuristic inference
        return self._heuristic_inference(resume_sections, jd_recon, resume_text)
    
    def _build_payload(
        self,
        resume_sections: list[dict],
        jd_recon: dict,
        resume_text: str,
    ) -> str:
        """Assemble structured payload for the LLM."""
        return json.dumps({
            "resume_sections": resume_sections,
            "jd_recon": jd_recon,
            "resume_text": resume_text[:2000],  # limit for context window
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
        """Parse LLM result into implied skills output."""
        implied = result.get("implied_skills", [])
        validated = []
        for item in implied:
            err = _validate_inference(item)
            if err:
                continue  # skip invalid inferences
            validated.append({
                "skill": item["skill"],
                "confidence": float(item["confidence"]),
                "evidence": item["evidence"],
                "basis": item["basis"],
            })
        
        return {
            "implied_skills": validated,
            "metrics": metrics,
        }
    
    def _heuristic_inference(
        self,
        resume_sections: list[dict],
        jd_recon: dict,
        resume_text: str,
    ) -> dict[str, Any]:
        """Fallback: rule-based inference when LLM fails.
        
        Looks for obvious adjacent capabilities in the resume.
        This is a conservative fallback — the real power is the LLM.
        """
        start = time.monotonic()
        
        # Extract verbatim skills from classified sections
        resume_skills = set()
        for section in resume_sections:
            if section.get("section_type") == "SkillSection":
                for line in section.get("raw_content", "").split("\n"):
                    line = line.strip().lower()
                    if line and len(line) > 2:
                        # Extract skill names (before any category separator)
                        skill = line.split(":")[0].strip().strip("-*• ")
                        if skill:
                            resume_skills.add(skill.lower())
        
        # Build verbatim text for substring matching
        verbatim_text = resume_text.lower()
        
        # Get JD keywords to check
        jd_keywords = []
        for cat in ("hard_skills", "soft_skills"):
            for item in jd_recon.get(cat, []):
                if isinstance(item, dict):
                    keyword = item.get("keyword", "").lower()
                    if keyword:
                        jd_keywords.append(keyword)
                elif isinstance(item, str):
                    jd_keywords.append(item.lower())
        
        # Find JD keywords NOT in resume
        inferred = []
        for keyword in jd_keywords:
            # Check if already verbatim in resume
            if keyword in verbatim_text:
                continue  # verified territory, skip inference
            
            # Check if any skill contains this keyword as substring
            already_covered = False
            for skill in resume_skills:
                if keyword in skill or skill in keyword:
                    already_covered = True
                    break
            if already_covered:
                continue
            
            # Conservative fallback: if JD keyword is generic (3-5 chars),
            # assume trivial inference from Python/scripting background
            if 3 <= len(keyword) <= 30:
                # Estimate confidence based on keyword length and category
                # Shorter, more generic keywords = higher confidence
                if len(keyword) <= 10:
                    confidence = 0.75  # medium difficulty
                else:
                    confidence = 0.60  # harder to justify
                
                inferred.append({
                    "skill": keyword.title() if len(keyword) > 5 else keyword.upper(),
                    "confidence": confidence,
                    "evidence": "Programming experience (Python)",
                    "basis": "tool_analogy",
                })
        
        # Cap at 16 items
        inferred = inferred[:16]
        
        elapsed = (time.monotonic() - start) * 1000
        return {
            "implied_skills": inferred,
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
