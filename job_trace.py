"""Live progress + raw call trace for Auto-ATS jobs (logging only).

Writes, per job, under jobs/<job_id>/:
  progress.jsonl  one line per event: queued, plan, stage_start, call_sent, call_done,
                  stage_done, error, finished
  calls.jsonl     one line per model call: the input sent and the raw engine response
                  (redacted), plus timing / validation result
Nothing here changes how model calls are made.
"""
from __future__ import annotations

import json
import re
import threading
import time
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent
_lock = threading.Lock()
_job_id: str | None = None

DEFAULT_STAGES = ["EXPERIENCE_DB", "ATS_SCORER:baseline", "TB-101", "TB-100", "TB-102",
                  "TB-103", "TB-104", "TB-105", "ATS_SCORER:final", "FINALIZER"]

_SECRET_KEY_RE = re.compile(r"(api[_-]?key|authorization|auth[_-]?token|access[_-]?token|engine[_-]?key|"
                            r"secret|password|bearer|x-api-key|cookie)", re.I)
_SECRET_VALUE_RES = [
    re.compile(r"\bsk-[A-Za-z0-9_\-]{8,}"),
    re.compile(r"\bBearer\s+[A-Za-z0-9._\-]{8,}", re.I),
    re.compile(r"\beyJ[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]{5,}"),
    re.compile(r"\b(sk-or-v1-|ghp_|xai-)[A-Za-z0-9_\-]{8,}"),
]


def safe_job_id(job_id) -> str | None:
    s = str(job_id or "").strip()
    if not s or not re.fullmatch(r"[A-Za-z0-9_\-]{1,80}", s):
        return None
    return s


def job_dir(job_id: str) -> Path:
    return ROOT / "jobs" / job_id


def set_job(job_id: str) -> None:
    global _job_id
    _job_id = safe_job_id(job_id)


def redact(obj, _depth: int = 0):
    if _depth > 30:
        return obj
    if isinstance(obj, dict):
        out = {}
        for k, v in obj.items():
            if isinstance(k, str) and k.lower() != "key_label" and _SECRET_KEY_RE.search(k):
                out[k] = "[REDACTED]"
            else:
                out[k] = redact(v, _depth + 1)
        return out
    if isinstance(obj, list):
        return [redact(v, _depth + 1) for v in obj]
    if isinstance(obj, str):
        s = obj
        for rx in _SECRET_VALUE_RES:
            s = rx.sub("[REDACTED]", s)
        return s
    return obj


def _append(name: str, rec: dict, job_id: str | None = None) -> None:
    jid = job_id or _job_id
    if not jid:
        return
    try:
        d = job_dir(jid)
        d.mkdir(parents=True, exist_ok=True)
        line = json.dumps(redact(rec), ensure_ascii=False, default=str)
        with _lock:
            with open(d / name, "a", encoding="utf-8") as f:
                f.write(line + "\n")
    except Exception:
        pass


def event(kind: str, **fields) -> None:
    now = time.time()
    rec = {"t": round(now, 3), "ts": datetime.fromtimestamp(now).isoformat(timespec="milliseconds"),
           "event": kind}
    rec.update(fields)
    _append("progress.jsonl", rec)


def call_record(rec: dict) -> None:
    _append("calls.jsonl", rec)


def reset(job_id: str) -> None:
    """Start a fresh trace for a new run (called by the server before launching the runner)."""
    jid = safe_job_id(job_id)
    if not jid:
        return
    d = job_dir(jid)
    d.mkdir(parents=True, exist_ok=True)
    for name in ("progress.jsonl", "calls.jsonl"):
        try:
            (d / name).write_text("", encoding="utf-8")
        except Exception:
            pass
    _append("progress.jsonl", {"t": round(time.time(), 3),
                               "ts": datetime.now().isoformat(timespec="milliseconds"),
                               "event": "queued"}, jid)


def read_jsonl(path: Path) -> list[dict]:
    out = []
    try:
        with open(path, encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    obj = json.loads(line)
                    if isinstance(obj, dict):
                        out.append(obj)
                except Exception:
                    pass
    except FileNotFoundError:
        pass
    return out


# ------------------------------------------------------------------ response parsing
def _coerce(a):
    if isinstance(a, str):
        s = a.strip()
        if s.startswith("```"):
            s = re.sub(r"^```(?:json)?\s*", "", s)
            s = re.sub(r"\s*```$", "", s)
        try:
            a = json.loads(s)
            if isinstance(a, str):
                a = json.loads(a)
        except Exception:
            return None
    return a


def extract_tool_call(raw) -> tuple[dict | None, str | None, str]:
    """Return (arguments dict|None, tool name|None, where found). Reads only; never alters the response."""
    if not isinstance(raw, dict):
        return None, None, ""
    choices = raw.get("choices") or []
    msg = (choices[0].get("message") or {}) if choices and isinstance(choices[0], dict) else {}
    candidates = []
    for tc in (msg.get("tool_calls") or []):
        if isinstance(tc, dict):
            fn = tc.get("function") or {}
            candidates.append((fn.get("arguments"), fn.get("name"), "tool_calls"))
    fc = msg.get("function_call")
    if isinstance(fc, dict):
        candidates.append((fc.get("arguments"), fc.get("name"), "function_call"))
    for content in (msg.get("content"), raw.get("output_text")):
        if isinstance(content, list):
            for part in content:
                if isinstance(part, dict) and part.get("type") in ("tool_use", "function_call"):
                    candidates.append((part.get("input", part.get("arguments")), part.get("name"), "content"))
                elif isinstance(part, dict) and isinstance(part.get("text"), str):
                    candidates.append((part.get("text"), None, "content_text"))
        elif isinstance(content, str) and content.strip():
            candidates.append((content, None, "content"))
    for a, name, where in candidates:
        a = _coerce(a)
        if isinstance(a, dict):
            return a, name, where
    return None, None, ""


def extract_reasoning(raw) -> str:
    if not isinstance(raw, dict):
        return ""
    choices = raw.get("choices") or []
    msg = (choices[0].get("message") or {}) if choices and isinstance(choices[0], dict) else {}
    for k in ("reasoning", "reasoning_content"):
        v = msg.get(k)
        if isinstance(v, str) and v.strip():
            return v
    details = msg.get("reasoning_details")
    if isinstance(details, list):
        parts = [d.get("text") or d.get("summary") or "" for d in details if isinstance(d, dict)]
        txt = "\n".join(p for p in parts if p)
        if txt.strip():
            return txt
    return ""


def extract_key_label(raw) -> str | None:
    if not isinstance(raw, dict):
        return None
    for holder in (raw, raw.get("usage") or {}, raw.get("meta") or {}, raw.get("engine") or {}):
        if isinstance(holder, dict) and holder.get("key_label"):
            return str(holder.get("key_label"))
    return None


# ------------------------------------------------------------------ jd_recon normalisation
_RECON_LISTS = ("hard_skills", "soft_skills", "domain_keywords", "gatekeeper_credentials",
                "required_priorities", "preferred_priorities", "weighted",
                "required_keywords", "preferred_keywords")


def _richness(o) -> int:
    if not isinstance(o, dict):
        return -1
    return sum(len(o.get(k) or []) for k in _RECON_LISTS if isinstance(o.get(k), list))


def _kw(item):
    return item.get("keyword") or item.get("skill") or "" if isinstance(item, dict) else str(item)


def normalize_jd_recon(args) -> dict:
    """TB-101 tool-call arguments -> jd_recon object downstream stages read.

    - unwraps {"jd_recon": {...}} but keeps the richer of the inner / outer objects
      (an empty inner template never replaces real outer data)
    - adds `weighted` (keyword, priority, status REQUIRED/PREFERRED) built from
      required_priorities / preferred_priorities when TB-101 did not emit it
    """
    if not isinstance(args, dict):
        return {}
    inner = args.get("jd_recon")
    outer = {k: v for k, v in args.items() if k != "jd_recon"}
    if isinstance(inner, dict) and _richness(inner) >= _richness(outer) and _richness(inner) > 0:
        recon = dict(inner)
        for k, v in outer.items():
            if k in _RECON_LISTS and isinstance(v, list) and v and not recon.get(k):
                recon[k] = v
    else:
        recon = dict(outer)
        if isinstance(inner, dict):
            for k, v in inner.items():
                if k not in recon or (not recon.get(k) and v):
                    recon[k] = v
    if not recon.get("weighted"):
        weighted = []
        for status, key in (("REQUIRED", "required_priorities"), ("PREFERRED", "preferred_priorities")):
            for item in recon.get(key) or []:
                kw = _kw(item)
                if not kw:
                    continue
                w = {"keyword": kw, "status": status}
                if isinstance(item, dict):
                    if item.get("priority") is not None:
                        w["priority"] = item.get("priority")
                    if item.get("mention_count") is not None:
                        w["mention_count"] = item.get("mention_count")
                weighted.append(w)
        for status, key in (("REQUIRED", "required_keywords"), ("PREFERRED", "preferred_keywords")):
            for item in recon.get(key) or []:
                kw = _kw(item)
                if kw and not any(w["keyword"].lower() == kw.lower() for w in weighted):
                    weighted.append({"keyword": kw, "status": status})
        if weighted:
            recon["weighted"] = weighted
    return recon


def render_weighted_block(recon: dict) -> str:
    """Same format as orchestrator.render_weighted_block (TB-105 input)."""
    recon = recon or {}
    all_items = list(recon.get("required_priorities") or []) + list(recon.get("preferred_priorities") or [])
    if not all_items and recon.get("weighted"):
        all_items = list(recon["weighted"])

    def prio(i):
        try:
            return int(i.get("priority", 5)) if isinstance(i, dict) else 5
        except Exception:
            return 5

    def tier(lo, hi):
        return [_kw(i) for i in all_items if lo <= prio(i) <= hi]

    top5 = [_kw(i) for i in sorted(all_items, key=prio, reverse=True)[:5]]
    return "\n".join([
        "REQUIRED (Priority 8-10): " + ", ".join(tier(8, 10)),
        "HIGH PRIORITY (Priority 5-7): " + ", ".join(tier(5, 7)),
        "PREFERRED (Priority 1-4): " + ", ".join(tier(1, 4)),
        "TOP 5 MUST-HAVES: " + ", ".join(top5),
    ])
