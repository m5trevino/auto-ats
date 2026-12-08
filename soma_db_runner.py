#!/usr/bin/env python3
"""Per-job Soma DB runner for Auto-ATS generation (tool-call only).

Flow (AGENTS.md "Pipeline"):
  1. Build the per-job DB:  new_job.py --template resume_soma_template.db ... --out jobs/<id>/resume.db
     (template carries machine_talk_contracts, tools = TB-100..TB-105 tool schemas, machine_talk_routing)
  2. Walk machine_talk_routing in edge_id order. Each edge's to_agent runs once:
       EXPERIENCE_DB  deterministic: receptor.clean + classifier.heuristic_classify + build_resume_from_sections
       ATS_SCORER     deterministic: pipeline-scripts/ats_scorer.py (baseline, then final)
       GATE           baseline < 35 is recorded (advisory), the run continues
       TB-101/100/102/103/104/105  ONE model call each:
            tools    = [that stage's tool from the DB `tools` table]
            messages = [ONE user message: pure JSON data]      (no system role, no prompt text)
            via the TurnKey SDK with the selected Turn Key profile
       FINALIZER      writes targets/<job>/resume.json
  3. Every stage writes a node (fixed id "<job>:<stage>") and a pipeline_ledger row (sha256 chain).
  4. Writes <out>/soma_output.json (structured_resume read back from the DB) and <out>/run_meta.json.

Usage:
  python3 soma_db_runner.py --job-id ID --title T --company C --master master.txt --jd jd.txt --out targets/<dir>
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import sqlite3
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

import job_trace

ROOT = Path(__file__).resolve().parent
for p in (str(ROOT), str(ROOT / "pipeline-scripts")):
    if p not in sys.path:
        sys.path.insert(0, p)

LLM_STAGES = {"TB-101", "TB-100", "TB-102", "TB-103", "TB-104", "TB-105"}
TEMPERATURE = {"TB-101": 0.0, "TB-100": 0.0}
GATE_THRESHOLD = float(os.getenv("ATS_GATE_THRESHOLD", "35.0"))
PROSE_RETRIES = 2


def canonical(obj) -> str:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def sha16(obj) -> str:
    return hashlib.sha256(canonical(obj).encode("utf-8")).hexdigest()[:16]


def log(msg: str) -> None:
    print(msg, file=sys.stderr, flush=True)


# ---------------------------------------------------------------- DB helpers
def build_job_db(job_id: str, title: str, company: str, master: Path, jd: Path) -> Path:
    db = ROOT / "jobs" / job_id / "resume.db"
    cmd = [sys.executable, str(ROOT / "new_job.py"),
           "--template", str(ROOT / "resume_soma_template.db"),
           "--job-id", job_id, "--title", title or job_id, "--company", company or "Unknown",
           "--master", str(master), "--jd", str(jd), "--out", str(db), "--force"]
    proc = subprocess.run(cmd, capture_output=True, text=True, cwd=str(ROOT))
    if proc.returncode != 0 or not db.exists():
        raise RuntimeError(f"new_job.py failed: {(proc.stderr or proc.stdout)[-400:]}")
    return db


def put_node(con, node_id: str, node_type: str, props: dict) -> None:
    con.execute("INSERT OR REPLACE INTO nodes (node_id, node_type, properties) VALUES (?, ?, ?)",
                (node_id, node_type, json.dumps(props, ensure_ascii=False)))
    con.commit()


def add_edge(con, source: str, rel: str, target: str) -> None:
    eid = f"{source}|{rel}|{target}"
    if not con.execute("SELECT 1 FROM edges WHERE edge_id=?", (eid,)).fetchone():
        con.execute("INSERT INTO edges (edge_id, source, rel_type, target) VALUES (?, ?, ?, ?)",
                    (eid, source, rel, target))
        con.commit()


def ledger(con, stage: int, from_agent: str, to_agent: str, payload) -> None:
    row = con.execute("SELECT payload_hash FROM pipeline_ledger ORDER BY ledger_id DESC LIMIT 1").fetchone()
    upstream = row[0] if row else "GENESIS"
    con.execute("""INSERT INTO pipeline_ledger (stage, from_agent, to_agent, upstream_hash, payload_hash)
                   VALUES (?, ?, ?, ?, ?)""", (stage, from_agent, to_agent, upstream, sha16(payload)))
    con.commit()


def tool_for(con, tb_id: str):
    row = con.execute("SELECT tool_name, output_contract FROM tools WHERE tb_id=?", (tb_id,)).fetchone()
    if not row:
        raise RuntimeError(f"no tool in DB for {tb_id}")
    body = con.execute("SELECT body FROM machine_talk_contracts WHERE tb_id=?", (tb_id,)).fetchone()
    schema = json.loads(row[1])
    return {
        "type": "function",
        "function": {
            "name": row[0],
            "description": body[0] if body else row[0],
            "parameters": schema,
        },
    }, schema


# ---------------------------------------------------------------- model call
class ModelCalls:
    def __init__(self):
        self.calls = []
        if str(ROOT) not in sys.path:
            sys.path.insert(0, str(ROOT))
        from turnkey_profile_select import resolve_profile
        self.profile = resolve_profile(str(ROOT / "auto_ats_profiles" / "auto-ats.json"))
        tk = os.path.expanduser("~/turn-key")
        if tk not in sys.path:
            sys.path.insert(0, tk)
        from turnkey.sdk import SDK
        self.sdk = SDK(profile_path=self.profile)

    def call(self, stage: str, tool: dict, data: dict) -> tuple:
        """One tool-call request: one user message of pure JSON + one tool. Returns (args|None, record)."""
        messages = [{"role": "user", "content": json.dumps(data, ensure_ascii=False)}]
        self.attempt = getattr(self, "attempt", 0) + 1
        sent_at = time.time()
        job_trace.event("call_sent", stage=stage, attempt=self.attempt)
        t0 = time.monotonic()
        raw = None
        call_error = None
        try:
            raw = self.sdk.run_stage(stage, messages=messages, tools=[tool], tool_choice="required",
                                     temperature=TEMPERATURE.get(stage, 0.3))
        except Exception as e:
            call_error = f"{type(e).__name__}: {e}"
            raise
        finally:
            ms = (time.monotonic() - t0) * 1000
            if call_error is not None:
                job_trace.call_record({"t": round(sent_at, 3),
                                       "ts": datetime.fromtimestamp(sent_at).isoformat(timespec="milliseconds"),
                                       "stage": stage, "attempt": self.attempt, "latency_ms": round(ms),
                                       "input": data, "tool_name": (tool.get("function") or {}).get("name"),
                                       "error": call_error})
        rec = {"stage": stage, "model": None, "prompt_tokens": 0, "completion_tokens": 0,
               "total_tokens": 0, "latency_ms": round(ms), "tool_call": False}
        args = None
        if isinstance(raw, dict):
            rec["model"] = raw.get("model")
            usage = raw.get("usage") or {}
            for k in ("prompt_tokens", "completion_tokens", "total_tokens"):
                try:
                    rec[k] = int(usage.get(k) or 0)
                except Exception:
                    pass
            choices = raw.get("choices") or []
            msg = (choices[0].get("message") or {}) if choices else {}
            tcs = msg.get("tool_calls") or []
            if tcs:
                fn = tcs[0].get("function") or {}
                a = fn.get("arguments")
                if isinstance(a, str):
                    try:
                        a = json.loads(a)
                        if isinstance(a, str):
                            a = json.loads(a)
                    except Exception:
                        a = None
                if isinstance(a, dict):
                    args = a
                    rec["tool_call"] = True
                    rec["tool_name"] = fn.get("name")
        found_where = "tool_calls" if args is not None else ""
        if args is None:
            # Same response, other places providers put the tool-call arguments (read only).
            a2, name2, where2 = job_trace.extract_tool_call(raw)
            if a2 is not None:
                args = a2
                found_where = where2
                rec["tool_call"] = True
                if name2:
                    rec["tool_name"] = name2
        if not rec.get("tool_name"):
            rec["tool_name"] = (tool.get("function") or {}).get("name")
        rec["key_label"] = job_trace.extract_key_label(raw)
        rec["_sent_at"] = sent_at
        rec["_input"] = data
        rec["_raw"] = raw
        rec["_found_where"] = found_where
        self.calls.append(rec)
        return args, rec


def validate(args: dict, schema: dict) -> list:
    try:
        import jsonschema
    except ImportError:
        return []
    v = jsonschema.Draft202012Validator(schema)
    return [f"{'/'.join(map(str, e.path))}: {e.message}"[:200] for e in v.iter_errors(args)]


def _log_call_done(stage: str, attempt: int, rec: dict, result: str, errors: list, will_retry: bool) -> None:
    job_trace.event("call_done", stage=stage, attempt=attempt, model=rec.get("model"),
                    tokens=rec.get("total_tokens") or 0, ms=rec.get("latency_ms"),
                    result=result, retry=bool(will_retry))
    raw = rec.get("_raw")
    sent_at = rec.get("_sent_at") or time.time()
    job_trace.call_record({
        "t": round(sent_at, 3),
        "ts": datetime.fromtimestamp(sent_at).isoformat(timespec="milliseconds"),
        "stage": stage,
        "attempt": attempt,
        "model": rec.get("model"),
        "key_label": rec.get("key_label"),
        "prompt_tokens": rec.get("prompt_tokens") or 0,
        "completion_tokens": rec.get("completion_tokens") or 0,
        "total_tokens": rec.get("total_tokens") or 0,
        "latency_ms": rec.get("latency_ms"),
        "tool_name": rec.get("tool_name"),
        "tool_call": bool(rec.get("tool_call")),
        "args_found_in": rec.get("_found_where"),
        "result": result,
        "retry": bool(will_retry),
        "validation_errors": errors[:10],
        "reasoning": job_trace.extract_reasoning(raw),
        "arguments": _tool_args_for_log(raw),
        "input": rec.get("_input"),
        "response": raw,
    })


def _tool_args_for_log(raw):
    a, _, _ = job_trace.extract_tool_call(raw)
    return a


def tool_stage(mc: ModelCalls, con, stage: str, data: dict) -> tuple:
    tool, schema = tool_for(con, stage)
    errors = []
    mc.attempt = 0
    last_args = None
    for attempt in range(PROSE_RETRIES + 1):
        args, rec = mc.call(stage, tool, data)
        last = attempt == PROSE_RETRIES
        if args is None:
            errors = ["prose_instead_of_tool_call"]
            _log_call_done(stage, attempt + 1, rec, "no_tool_call", errors, not last)
            continue
        last_args = args
        errors = validate(args, schema)
        if not errors:
            _log_call_done(stage, attempt + 1, rec, "tool_call_ok", [], False)
            return args, []
        _log_call_done(stage, attempt + 1, rec, "schema_retry", errors, not last)
    return None, errors


# ---------------------------------------------------------------- merge helpers
RESUME_KEYS = ["name", "email", "phone", "linkedin", "github", "contact_info", "summary",
               "skills", "experience", "projects", "education", "certifications"]


def find_resume(obj):
    """Find a resume-schema dict inside a tool-call result."""
    if not isinstance(obj, dict):
        return None
    if any(k in obj for k in ("summary", "skills", "experience")) and "name" in obj:
        return obj
    for v in obj.values():
        r = find_resume(v)
        if r:
            return r
    return None


def merge_owned(prior: dict, out: dict, owned: list) -> dict:
    """Python owns pass-through: copy prior, overwrite only the fields this stage owns."""
    merged = json.loads(json.dumps(prior))
    src = find_resume(out) or out
    if not isinstance(src, dict):
        return merged
    for k in owned:
        v = src.get(k)
        if v not in (None, "", [], {}):
            merged[k] = v
    if "summary_sentences" in out and "summary" in owned:
        ss = out["summary_sentences"]
        if isinstance(ss, list) and ss:
            parts = [s.get("text", "") if isinstance(s, dict) else str(s) for s in ss]
            text = " ".join(p.strip() for p in parts if p and p.strip())
            if text:
                merged["summary"] = text
    return merged


def resume_is_empty(r) -> bool:
    if not isinstance(r, dict):
        return True
    return not (str(r.get("name") or "").strip() or r.get("experience") or r.get("skills"))


# ---------------------------------------------------------------- pipeline
def run(job_id: str, title: str, company: str, master: Path, jd: Path, out_dir: Path) -> dict:
    from ats_scorer import ATSScorer
    from resume_text_parser import parse_resume_text

    job_trace.set_job(job_id)
    started = datetime.now().isoformat(timespec="seconds")
    out_dir.mkdir(parents=True, exist_ok=True)
    db = build_job_db(job_id, title, company, master, jd)
    log(f"[db] per-job DB built: {db}")
    con = sqlite3.connect(db)
    master_text = master.read_text(encoding="utf-8")
    jd_text = jd.read_text(encoding="utf-8")

    edges = con.execute("""SELECT edge_id, kind, stage_index, from_agent, to_agent, condition
                           FROM machine_talk_routing ORDER BY edge_id""").fetchall()
    order = [e[3] for e in edges[:1]] + [e[4] for e in edges]
    gate_note = None
    plan, _ats = [], 0
    for st in order:
        if st == "ATS_SCORER":
            _ats += 1
            plan.append("ATS_SCORER:baseline" if _ats == 1 else "ATS_SCORER:final")
        else:
            plan.append(st)
    job_trace.event("plan", stages=plan)

    resume = None
    recon = {}
    implied = []
    baseline = final = None
    stage_status = {}
    mc = None
    prev_node = f"{job_id}:master"

    for i, stage in enumerate(order, 1):
        node_id = f"{job_id}:{stage}"
        label = stage
        if stage == "ATS_SCORER":
            label = "ATS_SCORER:baseline" if baseline is None else "ATS_SCORER:final"
        t_stage = time.time()
        job_trace.event("stage_start", stage=label)
        if stage == "EXPERIENCE_DB":
            resume = parse_resume_text(master_text)
            put_node(con, node_id, "ExperienceDB", {"job_id": job_id, "resume": resume,
                                                    "experience_entries": len(resume.get("experience") or [])})
            stage_status[stage] = "ok" if not resume_is_empty(resume) else "empty"
        elif stage == "ATS_SCORER":
            if baseline is None:
                baseline = ATSScorer(recon=recon or None).score_resume_text_vs_jd(
                    master_text, jd_text, target_dir=None)
                put_node(con, f"{job_id}:baseline", "BaselineScore", {"job_id": job_id, "score": baseline})
                stage_status["ATS_SCORER:baseline"] = baseline.get("score")
                ledger(con, i, "EXPERIENCE_DB", stage, baseline)
                node_id = f"{job_id}:baseline"
            else:
                final = ATSScorer(recon=recon or None).score_resume_text_vs_jd(
                    json.dumps(resume, ensure_ascii=False), jd_text, target_dir=None,
                    implied_skills=implied or None)
                put_node(con, f"{job_id}:final", "FinalScore", {"job_id": job_id, "score": final})
                stage_status["ATS_SCORER:final"] = final.get("score")
                ledger(con, i, "TB-105", stage, final)
                node_id = f"{job_id}:final"
            add_edge(con, prev_node, "FEEDS", node_id)
            prev_node = node_id
            job_trace.event("stage_done", stage=label, status="ok", ms=round((time.time() - t_stage) * 1000))
            continue
        elif stage == "TB-101" or stage in LLM_STAGES:
            # gate check sits on the edge into TB-101
            if stage == "TB-101":
                b = (baseline or {}).get("score")
                if b is not None and b < GATE_THRESHOLD:
                    gate_note = f"baseline {b} < {GATE_THRESHOLD} (advisory, run continued)"
            if mc is None:
                mc = ModelCalls()
                log(f"[turnkey] profile: {mc.profile}")
            if stage == "TB-101":
                data = {"session_id": job_id, "job_description": jd_text, "master_resume_text": master_text}
            elif stage == "TB-100":
                data = {"session_id": job_id, "resume_flat": master_text, "jd_recon": recon}
            elif stage == "TB-102":
                data = {"session_id": job_id, "resume_schema": resume, "jd_recon": recon,
                        "job_description": jd_text}
            elif stage == "TB-103":
                data = {"session_id": job_id, "resume_with_summary": resume, "jd_recon": recon,
                        "implied_skills": implied}
            elif stage == "TB-104":
                data = {"session_id": job_id, "resume_with_skills": resume, "jd_recon": recon}
            else:
                data = {"session_id": job_id, "resume_with_projects": resume, "job_description": jd_text,
                        "weighted_keyword_block": job_trace.render_weighted_block(recon),
                        "implied_skills": implied}
            args, errors = tool_stage(mc, con, stage, data)
            if args is None:
                stage_status[stage] = "failed: " + "; ".join(errors)[:200]
                log(f"[✗] {stage} {stage_status[stage]}")
            else:
                if stage == "TB-101":
                    recon = job_trace.normalize_jd_recon(args)
                    put_node(con, node_id, "JDRecon", {"job_id": job_id, "jd_recon": recon})
                elif stage == "TB-100":
                    implied = args.get("implied_skills")
                    if not isinstance(implied, list) and isinstance(args.get("tb100"), dict):
                        implied = args["tb100"].get("implied_skills")
                    implied = implied if isinstance(implied, list) else []
                    put_node(con, node_id, "ImpliedSkills", {"job_id": job_id, "implied_skills": implied})
                else:
                    # fields each stage owns per its DB contract scope
                    # (TB-105 scope: "all fields")
                    owned = {"TB-102": ["summary"], "TB-103": ["skills"],
                             "TB-104": ["projects", "education", "certifications"],
                             "TB-105": RESUME_KEYS + ["location"]}[stage]
                    resume = merge_owned(resume or {}, args, owned)
                    put_node(con, node_id, "ResumeSchema", {"job_id": job_id, "resume": resume})
                stage_status[stage] = "ok"
                log(f"[✓] {stage} tool call ok")
        elif stage == "FINALIZER":
            put_node(con, node_id, "FinalResume", {"job_id": job_id, "resume": resume})
            stage_status[stage] = "ok"
        else:
            stage_status[stage] = "skipped"
            job_trace.event("stage_done", stage=label, status="skipped", ms=round((time.time() - t_stage) * 1000))
            continue
        ledger(con, i, "pipeline", stage, {"stage": stage, "status": stage_status.get(stage)})
        add_edge(con, prev_node, "FEEDS", node_id)
        prev_node = node_id
        _st = str(stage_status.get(stage, "ok"))
        if _st.startswith("failed"):
            job_trace.event("error", stage=label, message=_st)
        job_trace.event("stage_done", stage=label, status="failed" if _st.startswith("failed") else "ok",
                        ms=round((time.time() - t_stage) * 1000))

    # read the final resume back from the DB
    row = con.execute("SELECT properties FROM nodes WHERE node_id=?", (f"{job_id}:FINALIZER",)).fetchone()
    final_resume = json.loads(row[0]).get("resume") if row else resume
    calls = mc.calls if mc else []
    models = []
    for c in calls:
        if c.get("model") and c["model"] not in models:
            models.append(c["model"])
    bscore = (baseline or {}).get("score")
    fscore = (final or {}).get("score")
    improvement = (fscore - bscore) if (bscore is not None and fscore is not None) else None
    con.execute("UPDATE jobs SET status=?, baseline_score=?, final_score=?, improvement=? WHERE job_id=?",
                ("DONE" if not resume_is_empty(final_resume) else "FAILED", bscore, fscore, improvement, job_id))
    con.commit()
    node_counts = dict(con.execute("SELECT node_type, COUNT(*) FROM nodes GROUP BY node_type").fetchall())
    ledger_rows = con.execute("SELECT COUNT(*) FROM pipeline_ledger").fetchone()[0]
    con.close()

    soma_output = {
        "structured_resume": final_resume,
        "jd_recon": recon,
        "implied_skills": implied,
        "chain_metrics": {"total_ms": None},
    }
    (out_dir / "soma_output.json").write_text(json.dumps(soma_output, indent=2, ensure_ascii=False), encoding="utf-8")
    if not resume_is_empty(final_resume):
        (out_dir / "resume.json").write_text(json.dumps(final_resume, indent=2, ensure_ascii=False), encoding="utf-8")
    meta = {
        "job_id": job_id,
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "started_at": started,
        "db_path": str(db),
        "turnkey_profile": mc.profile if mc else None,
        "model_calls": len(calls),
        "tool_calls_returned": sum(1 for c in calls if c.get("tool_call")),
        "total_tokens": sum(c.get("total_tokens") or 0 for c in calls),
        "prompt_tokens": sum(c.get("prompt_tokens") or 0 for c in calls),
        "completion_tokens": sum(c.get("completion_tokens") or 0 for c in calls),
        "models_used": models,
        "calls": calls,
        "stage_status": stage_status,
        "gate": gate_note,
        "db_nodes": node_counts,
        "ledger_rows": ledger_rows,
        "baseline_score": bscore,
        "final_score": fscore,
        "improvement": improvement,
        "empty_resume": resume_is_empty(final_resume),
    }
    (out_dir / "run_meta.json").write_text(json.dumps(meta, indent=2, ensure_ascii=False), encoding="utf-8")
    return meta


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--job-id", required=True)
    p.add_argument("--title", default="")
    p.add_argument("--company", default="")
    p.add_argument("--master", type=Path, required=True)
    p.add_argument("--jd", type=Path, required=True)
    p.add_argument("--out", type=Path, required=True)
    a = p.parse_args()
    job_trace.set_job(a.job_id)
    try:
        meta = run(a.job_id, a.title, a.company, a.master, a.jd, a.out)
    except Exception as e:
        job_trace.event("error", message=f"{type(e).__name__}: {e}"[:500])
        job_trace.event("finished", status="error")
        raise
    job_trace.event("finished", status="ok" if not meta.get("empty_resume") else "empty_resume",
                    model_calls=meta.get("model_calls"), total_tokens=meta.get("total_tokens"))
    print(json.dumps({k: meta[k] for k in ("db_path", "model_calls", "tool_calls_returned", "total_tokens",
                                           "models_used", "empty_resume", "stage_status")}, indent=1))


if __name__ == "__main__":
    main()
