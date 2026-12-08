#!/usr/bin/env python3
"""
Machine Talk Runner v2 — tool-calling pipeline.

Per-job SQLite database. Model gets tool schemas, not prose.
Output is structurally guaranteed by the tool call return type.

Usage:
    python machine_talk_runner.py run --db machine-talk.db --job-id 1
    python machine_talk_runner.py status --db machine-talk.db --job-id 1
"""

import argparse
import hashlib
import json
import os
import re
import sqlite3
import sys
import time


# ── TurnKey LLM adapter ─────────────────────────────────────────────────────
# Wraps the TurnKey SDK so the dendrites' `llm_client.call(stage, messages)`
# contract is satisfied. Stages are defined in autoats_profile.json; the deck
# rotates models per stage (or pins if configured).
class _TurnKeyResponse:
    def __init__(self, content, model_id, prompt_tokens, completion_tokens):
        self.content = content
        self.model_id = model_id
        self.prompt_tokens = prompt_tokens
        self.completion_tokens = completion_tokens
        self.total_tokens = prompt_tokens + completion_tokens


class TurnKeyLLM:
    """LLMClient-compatible adapter over the TurnKey SDK (engine deck rotation)."""

    def __init__(self, profile_path=None):
        if "/home/flintx/turn-key" not in sys.path:
            sys.path.insert(0, "/home/flintx/turn-key")
        from turnkey.sdk import SDK
        if profile_path is None:
            _default = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                    "autoats_profile.json")
            try:
                from turnkey_profile_select import resolve_profile
                profile_path = resolve_profile(_default) or _default
            except Exception:
                profile_path = _default
        self._profile_path = profile_path
        self._sdk = SDK(profile_path=profile_path)

    def call(self, stage, messages, **kwargs):
        # The free/cheap engine models are slow and occasionally fail transiently.
        # A fresh SDK resets the per-session deck breaker, so retry with a clean
        # client on failure (up to 3 attempts) before giving up.
        from turnkey.sdk import SDK
        last_exc = None
        for attempt in range(3):
            try:
                result = self._sdk.run_stage(stage, messages)
                choices = result.get("choices", [])
                content = ""
                if choices:
                    content = (choices[0].get("message", {}) or {}).get("content", "") or ""
                usage = result.get("usage", {}) or {}
                return _TurnKeyResponse(
                    content=content,
                    model_id=result.get("model", "unknown"),
                    prompt_tokens=usage.get("prompt_tokens", 0),
                    completion_tokens=usage.get("completion_tokens", 0),
                )
            except Exception as exc:
                last_exc = exc
                self._sdk = SDK(profile_path=self._profile_path)  # reset breaker
        raise last_exc

    def chat(self, messages, **kwargs):
        return self.call("classifier", messages, **kwargs)
import uuid
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

# ---------------------------------------------------------------------------
# Schema
# ---------------------------------------------------------------------------

# Per-job database schema:
#   job          — master resume text, job description, allow_inferred
#   tools        — tool schema for each agent (extracted from agent JSON)
#   results      — intermediate results keyed by agent_id and seq
#   pipeline     — pipeline execution state (status, started_at, finished_at)
#   model_config — which model/gateway to use

SCHEMA = """
CREATE TABLE IF NOT EXISTS job (
    id INTEGER PRIMARY KEY,
    resume_raw TEXT NOT NULL,
    resume_parsed TEXT,           -- JSON, parsed resume
    job_description TEXT NOT NULL,
    allow_inferred INTEGER DEFAULT 1,
    status TEXT DEFAULT 'created',
    created_at TEXT DEFAULT (datetime('now')),
    finished_at TEXT
);

CREATE TABLE IF NOT EXISTS tools (
    job_id INTEGER NOT NULL REFERENCES job(id),
    agent_id TEXT NOT NULL,
    seq INTEGER NOT NULL,
    name TEXT NOT NULL,           -- tool name, e.g. "tb_101_extract"
    description TEXT NOT NULL,    -- what this tool does
    parameters TEXT NOT NULL,     -- JSON schema for tool call args
    output_schema TEXT NOT NULL,  -- JSON schema for tool call output
    hard_gates TEXT NOT NULL,     -- JSON array of hard gate rules
    type_map TEXT NOT NULL,       -- JSON type map used in processing
    input_fields TEXT NOT NULL,   -- which fields to pull from the job row
    PRIMARY KEY (job_id, agent_id, seq)
);

CREATE TABLE IF NOT EXISTS results (
    job_id INTEGER NOT NULL REFERENCES job(id),
    agent_id TEXT NOT NULL,
    seq INTEGER NOT NULL,
    tool_name TEXT NOT NULL,
    status TEXT DEFAULT 'queued',  -- queued, running, succeeded, failed
    input_snapshot TEXT,          -- what was passed in
    output_json TEXT,             -- tool call result
    error TEXT,
    latency_ms INTEGER,
    created_at TEXT DEFAULT (datetime('now')),
    finished_at TEXT,
    PRIMARY KEY (job_id, agent_id, seq)
);

CREATE TABLE IF NOT EXISTS pipeline (
    job_id INTEGER PRIMARY KEY REFERENCES job(id),
    status TEXT DEFAULT 'created',
    started_at TEXT,
    finished_at TEXT,
    current_agent TEXT,
    steps_completed INTEGER DEFAULT 0
);

CREATE TABLE IF NOT EXISTS model_config (
    job_id INTEGER PRIMARY KEY REFERENCES job(id),
    model_id TEXT NOT NULL DEFAULT 'deepseek/deepseek-v4-flash',
    gateway TEXT NOT NULL DEFAULT 'novita',
    temperature REAL DEFAULT 0.3
);
"""

# Pipeline execution order
PIPELINE_ORDER = ["TB-100", "TB-101", "TB-102", "TB-103", "TB-104", "TB-105"]

# ---------------------------------------------------------------------------
# Agent spec → Tool schema extractor
# ---------------------------------------------------------------------------
# SOMA v2 Machine Talk: ONE tool per agent.
# - Tool description = identity + processing_protocol (the "how to think")
# - Tool parameters schema = output_contract (the "what to return")
# - Job data (resume + JD + prev results) comes via messages, not tool params
# The model receives NO prose prompt. It receives a tool definition.
# The output is structurally guaranteed by the tool's parameter schema.

def extract_tools_from_spec(agent_json: dict, job_id: int) -> List[dict]:
    """Convert an agent JSON spec into a single tool definition for the DB.

    One agent → one tool. The tool's:
      - description contains identity + processing_protocol steps
      - parameters contains the output_contract schema (structurally guaranteed)
    
    The model's tool call output will match output_contract exactly.
    """
    agent_id = agent_json["agent_id"]
    identity = agent_json.get("identity", "")
    protocol = agent_json.get("processing_protocol", [])
    output_contract = agent_json.get("output_contract", {})
    hard_gates = agent_json.get("hard_gates", [])
    type_map = agent_json.get("type_map", {})
    exemplar = agent_json.get("exemplar", {})
    
    # Build description: identity + processing protocol as thinking instructions
    desc_parts = [identity]
    if protocol:
        desc_parts.append("\n\nPROCESSING PROTOCOL — execute in exact order:")
        for step in protocol:
            desc_parts.append(f"  Step {step.get('step','')} — {step.get('op','').upper()}: {step.get('detail','')}")
    if hard_gates:
        desc_parts.append("\n\nHARD GATES — these cause immediate failure if violated:")
        for gate in hard_gates:
            desc_parts.append(f"  G{gate.get('gate_id','')}: {gate.get('when','')} → {gate.get('then','')}")
    if exemplar:
        desc_parts.append("\n\nEXEMPLAR OUTPUT STRUCTURE:")
        desc_parts.append(json.dumps(exemplar.get("output", {}), indent=2)[:500])
    
    description = "\n".join(desc_parts)
    
    # Parameter schema IS the output contract — structurally guaranteed
    parameters = {
        "type": "object",
        "properties": {},
        "required": output_contract.get("required", []),
    }
    for field_name, field_def in output_contract.get("properties", {}).items():
        parameters["properties"][field_name] = _clean_schema(field_def, mode="output")
    
    tool = {
        "job_id": job_id,
        "agent_id": agent_id,
        "seq": 1,
        "name": f"{agent_id.lower()}_execute",
        "description": description.strip(),
        "parameters": json.dumps(parameters),
        "output_schema": json.dumps({
            "type": "object",
            "properties": {k: _clean_schema(v, mode="output") for k, v in output_contract.get("properties", {}).items()},
            "required": output_contract.get("required", []),
        }),
        "hard_gates": json.dumps(hard_gates),
        "type_map": json.dumps(type_map),
    }
    return [tool]


def _clean_schema(schema: dict, mode: str = "input") -> dict:
    """Make a JSON schema field DB-safe by removing non-standard keys."""
    cleaned = {}
    for k, v in schema.items():
        if k in ("type", "properties", "required", "items", "description",
                  "additionalProperties", "enum", "minimum", "maximum",
                  "default", "minItems", "maxItems"):
            cleaned[k] = v
        elif isinstance(v, dict):
            cleaned[k] = _clean_schema(v, mode)
        elif isinstance(v, list):
            cleaned[k] = [_clean_schema(item, mode) if isinstance(item, dict) else item for item in v]
        else:
            cleaned[k] = v
    return cleaned


def build_tool_call_schema(agent_json: dict) -> dict:
    """Build the tool definition that the LLM sees.

    This is what gets passed to the model via the tools API.
    The model receives: name, description, parameters.
    
    The parameters schema IS the contract — the model's output
    matches the output schema because it's the tool call return type.
    """
    output_contract = agent_json.get("output_contract", {})
    input_contract = agent_json.get("input_contract", {})
    
    # The tool call takes the input fields as arguments
    # and returns the output schema fields
    
    tool_call_schema = {
        "type": "object",
        "properties": {},
        "required": input_contract.get("required", []),
    }
    
    for field_name, field_def in input_contract.get("properties", {}).items():
        tool_call_schema["properties"][field_name] = _clean_schema(field_def, mode="input")
    
    return tool_call_schema


# ---------------------------------------------------------------------------
# Database
# ---------------------------------------------------------------------------

def init_db(db_path: str):
    """Create the machine-talk database."""
    conn = sqlite3.connect(db_path)
    conn.executescript(SCHEMA)
    conn.commit()
    conn.close()


def load_job_db(db_path: str, job_id: int) -> sqlite3.Connection:
    """Open a connection to the per-job database."""
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    return conn


def seed_job(conn: sqlite3.Connection, job_id: int, resume_text: str, 
             job_description: str, resume_parsed: Optional[dict] = None):
    """Seed the job database with master resume and job description."""
    conn.execute("DELETE FROM job WHERE id=?", (job_id,))
    conn.execute("""
        INSERT INTO job (id, resume_raw, resume_parsed, job_description, allow_inferred)
        VALUES (?, ?, ?, ?, 1)
    """, (job_id, resume_text, json.dumps(resume_parsed) if resume_parsed else None, job_description))
    conn.execute("""
        INSERT OR REPLACE INTO pipeline (job_id, status) VALUES (?, 'created')
    """, (job_id,))
    conn.execute("""
        INSERT OR REPLACE INTO model_config (job_id, model_id, gateway, temperature)
        VALUES (?, 'deepseek/deepseek-v4-flash', 'novita', 0.3)
    """, (job_id,))
    conn.commit()


def seed_tools(conn: sqlite3.Connection, job_id: int, agent_jsons: dict):
    """Seed tool schemas for all agents."""
    for agent_id in PIPELINE_ORDER:
        if agent_id not in agent_jsons:
            continue
        tools = extract_tools_from_spec(agent_jsons[agent_id], job_id)
        for t in tools:
            conn.execute("""
                INSERT OR REPLACE INTO tools 
                (job_id, agent_id, seq, name, description, parameters, output_schema, hard_gates, type_map, input_fields)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """, (
                job_id, t["agent_id"], t["seq"], t["name"], t["description"],
                t["parameters"], t["output_schema"], t["hard_gates"], t["type_map"],
                "{}"  # input_fields — will be computed at runtime
            ))
    conn.commit()


def get_tool_definitions(conn: sqlite3.Connection, job_id: int, agent_id: str) -> List[dict]:
    """Get tool definitions for a specific agent as OpenAI-style tools."""
    rows = conn.execute(
        "SELECT name, description, parameters FROM tools WHERE job_id=? AND agent_id=? AND seq=1",
        (job_id, agent_id)
    ).fetchall()
    
    tools = []
    for row in rows:
        tools.append({
            "type": "function",
            "function": {
                "name": row["name"],
                "description": row["description"],
                "parameters": json.loads(row["parameters"]),
            }
        })
    return tools


def save_result(conn: sqlite3.Connection, job_id: int, agent_id: str, seq: int,
                status: str, input_snapshot: Optional[dict], 
                output_json: Optional[dict], error: Optional[str] = None,
                latency_ms: int = 0):
    """Save a tool call result."""
    conn.execute("""
        INSERT OR REPLACE INTO results 
        (job_id, agent_id, seq, tool_name, status, input_snapshot, output_json, error, latency_ms)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
    """, (
        job_id, agent_id, seq,
        f"{agent_id.lower()}_extract" if status != "failed" else "error",
        status,
        json.dumps(input_snapshot) if input_snapshot else None,
        json.dumps(output_json) if output_json else None,
        error,
        latency_ms
    ))
    conn.commit()


def get_result(conn: sqlite3.Connection, job_id: int, agent_id: str) -> Optional[dict]:
    """Get the last successful output for an agent."""
    row = conn.execute(
        "SELECT output_json FROM results WHERE job_id=? AND agent_id=? AND status='succeeded' ORDER BY seq DESC LIMIT 1",
        (job_id, agent_id)
    ).fetchone()
    if row and row["output_json"]:
        return json.loads(row["output_json"])
    return None


def get_job_data(conn: sqlite3.Connection, job_id: int, llm_client: Any = None) -> Optional[dict]:
    """Get all data for a job, pre-computing SOMA v2 conversion chain.
    
    If SOMA chain results haven't been precomputed, runs the full chain
    (Receptor → Classifier → Integrator → Retrograde) and caches results
    in the job table's resume_parsed column as enriched structured data.
    
    This ensures agents see structured classified sections, not raw prose.
    """
    job = conn.execute("SELECT * FROM job WHERE id=?", (job_id,)).fetchone()
    if not job:
        return None
    
    model_cfg = conn.execute("SELECT * FROM model_config WHERE job_id=?", (job_id,)).fetchone()
    
    # Check if SOMA chain has been precomputed for this job
    soma_data = None
    resume_parsed_raw = job["resume_parsed"]
    
    if resume_parsed_raw:
        try:
            parsed = json.loads(resume_parsed_raw)
            if parsed.get("_soma_chain", {}).get("structured_resume"):
                # SOMA chain already run — use precomputed structured data
                soma_data = parsed
        except (json.JSONDecodeError, KeyError):
            pass
    
    # If not precomputed, run SOMA chain now
    if soma_data is None:
        print("[→] Running SOMA v2 conversion chain before agents...")
        soma_data = run_soma_chain(conn, job_id, job["resume_raw"], job["job_description"], llm_client)
        if "error" in soma_data:
            print(f"  [!] SOMA chain error: {soma_data['error']} — proceeding with raw data")
            soma_data = None
    
    # Build the combined data store the model sees
    data = {
        "id": job["id"],
        # Always preserve raw text for agents that need it
        "resume_raw": job["resume_raw"],
        # Use SOMA structured data if available, fall back to resume_parsed
        "resume_parsed": soma_data.get("structured_resume") if soma_data else (json.loads(resume_parsed_raw) if resume_parsed_raw else None),
        # Add SOMA chain enrichment if available
        "jd_recon": soma_data.get("jd_recon") if soma_data else None,
        "implied_skills": soma_data.get("implied_skills") if soma_data else None,
        "resume_sections": soma_data.get("resume_sections") if soma_data else None,
        "allow_inferred": bool(job["allow_inferred"]),
    }
    
    # Cache SOMA results back to DB for reuse
    if soma_data and not job["resume_parsed"]:
        cache = soma_data.copy()
        cache["_soma_chain"] = {"structured_resume": cache.pop("structured_resume", {})}
        cache["_chain_metrics"] = cache.pop("chain_metrics", {})
        try:
            conn.execute("UPDATE job SET resume_parsed=? WHERE id=?",
                        (json.dumps(cache), job_id))
            conn.commit()
        except Exception:
            pass  # non-critical — don't break on DB write failure
    
    # Add previous agent results
    prev_results = conn.execute(
        "SELECT agent_id, seq, output_json FROM results WHERE job_id=? AND status='succeeded' ORDER BY seq",
        (job_id,)
    ).fetchall()
    data["agent_outputs"] = {r["agent_id"]: json.loads(r["output_json"]) for r in prev_results if r["output_json"]}
    
    if model_cfg:
        data["model_config"] = dict(model_cfg)
    
    return data


def update_pipeline(conn: sqlite3.Connection, job_id: int, status: str, 
                    current_agent: Optional[str] = None):
    """Update pipeline status."""
    now = datetime.now(timezone.utc).isoformat()
    if status == "started":
        conn.execute("UPDATE pipeline SET status=?, started_at=?, current_agent=? WHERE job_id=?",
                    ("running", now, current_agent, job_id))
    elif status == "finished":
        conn.execute("UPDATE pipeline SET status=?, finished_at=? WHERE job_id=?",
                    ("done", now, job_id))
    elif status == "error":
        conn.execute("UPDATE pipeline SET status=?, finished_at=?, current_agent=? WHERE job_id=?",
                    ("error", now, current_agent, job_id))
    else:
        conn.execute("UPDATE pipeline SET status=?, current_agent=? WHERE job_id=?",
                    (status, current_agent, job_id))
    conn.commit()


# ---------------------------------------------------------------------------
# Model execution
# ---------------------------------------------------------------------------

def call_model_with_tools(
    job_data: dict,
    tools: List[dict],
    model_config: dict
) -> dict:
    """Call an LLM with tool definitions.

    The model receives:
    1. System message: processing instructions
    2. Tools: tool definitions (name, description, parameters)
    3. Messages: conversation history
    
    The model's response is a tool call → structurally guaranteed by the tool schema.
    """
    import urllib.request
    import urllib.error
    
    model_id = model_config.get("model_id", "deepseek/deepseek-v4-flash")
    gateway = model_config.get("gateway", "novita")
    temperature = model_config.get("temperature", 0.3)
    
    # Build the system message from the first tool's description
    # (which contains the identity + processing protocol)
    system_message = tools[0]["function"]["description"] if tools else "Process the input data."
    
    # Build messages with tool definitions
    messages = [
        {"role": "system", "content": system_message}
    ]
    
    # Add current context: what we know so far
    context_parts = []
    if job_data.get("resume_parsed"):
        context_parts.append(f"MASTER RESUME (parsed):\n{json.dumps(job_data['resume_parsed'], indent=2)}")
    if job_data.get("job_description"):
        context_parts.append(f"JOB DESCRIPTION:\n{job_data['job_description']}")
    if job_data.get("agent_outputs"):
        for aid, output in job_data["agent_outputs"].items():
            context_parts.append(f"TB-{aid.split('-')[1]} OUTPUT:\n{json.dumps(output, indent=2)}")
    
    messages.append({
        "role": "user",
        "content": "\n\n".join(context_parts)
    })
    
    # Load provider config
    api_key = os.getenv("AUTOMATED_ATS_API_KEY") or os.getenv("NOVITA_API_KEY", "")
    
    # Build API URL based on gateway
    if gateway == "novita":
        url = "https://api.novita.ai/v1/chat/completions"
    elif gateway == "ollama":
        url = "http://localhost:11434/v1/chat/completions"
    elif gateway == "openrouter":
        url = "https://openrouter.ai/api/v1/chat/completions"
        api_key = os.getenv("OPENROUTER_API_KEY", api_key)
    else:
        url = f"https://api.{gateway}.ai/v1/chat/completions"
    
    payload = {
        "model": model_id,
        "messages": messages,
        "temperature": temperature,
        "tools": tools,
        "tool_choice": "required",  # model must call a tool
    }
    
    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
    }
    
    max_retries = 3
    for attempt in range(max_retries + 1):
        try:
            req = urllib.request.Request(
                url,
                data=json.dumps(payload).encode("utf-8"),
                headers=headers,
                method="POST",
            )
            timeout = int(os.getenv("AI_ENGINE_TIMEOUT", "240"))
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                data = json.loads(resp.read().decode("utf-8"))
            
            choice = data.get("choices", [{}])[0]
            message = choice.get("message", {})
            
            # Handle tool calls
            if message.get("tool_calls"):
                tool_call = message["tool_calls"][0]
                args = json.loads(tool_call["function"]["arguments"])
                return {
                    "tool_name": tool_call["function"]["name"],
                    "arguments": args,
                    "raw_output": message.get("content"),
                }
            else:
                # No tool call — model returned text
                content = message.get("content", "")
                # Try to parse as JSON
                start = content.find("{")
                end = content.rfind("}")
                if start >= 0 and end >= 0:
                    return json.loads(content[start:end + 1])
                return {"text": content}
                
        except Exception as e:
            if attempt < max_retries:
                time.sleep(1.5 * (2 ** attempt))
                continue
            raise


# ---------------------------------------------------------------------------
# Pipeline runner
# ---------------------------------------------------------------------------

def run_pipeline(conn: sqlite3.Connection, job_id: int, agent_jsons: dict):
    """Run the full agent pipeline with tool-calling.

    For each agent in order:
    1. Load current job data (includes previous results)
    2. Get tool definitions for this agent
    3. Call model with tools
    4. Save result to DB
    5. Move to next agent
    """
    update_pipeline(conn, job_id, "started", PIPELINE_ORDER[0] if PIPELINE_ORDER else None)
    
    model_row = conn.execute(
        "SELECT * FROM model_config WHERE job_id=?", (job_id,)
    ).fetchone()
    model_config = dict(model_row) if model_row else {"model_id": "deepseek/deepseek-v4-flash", "gateway": "novita", "temperature": 0.3}
    
    results_data = {}
    
    for i, agent_id in enumerate(PIPELINE_ORDER):
        if agent_id not in agent_jsons:
            print(f"[!] Agent {agent_id} not found, skipping")
            continue
        
        update_pipeline(conn, job_id, "running", agent_id)
        print(f"\n[→] TB-{agent_id.split('-')[1]} ({agent_jsons[agent_id]['name']})")
        
        # Load current job data
        job_data = get_job_data(conn, job_id)
        if not job_data:
            print(f"[!] Job {job_id} not found in DB")
            update_pipeline(conn, job_id, "error", agent_id)
            return False
        
        # Get tool definitions for this agent
        tools = get_tool_definitions(conn, job_id, agent_id)
        if not tools:
            print(f"[!] No tools found for {agent_id}")
            update_pipeline(conn, job_id, "error", agent_id)
            return False
        
        # Call model with tools
        start = time.time()
        try:
            result = call_model_with_tools(job_data, tools, model_config)
            latency_ms = int((time.time() - start) * 1000)
            
            # Save result
            output = {"_tool_name": result.get("tool_name"), **result.get("arguments", {})}
            save_result(conn, job_id, agent_id, 1, "succeeded", job_data, output, latency_ms=latency_ms)
            
            # Store for next agent
            results_data[agent_id] = output
            
            # Extract just the output_contract fields (drop _tool_name etc)
            agent_spec = agent_jsons[agent_id]
            output_props = agent_spec.get("output_contract", {}).get("properties", {})
            clean_output = {}
            for k in output_props:
                if k in output and k != "_tool_name":
                    clean_output[k] = output[k]
            
            print(f"[✓] TB-{agent_id.split('-')[1]} succeeded ({latency_ms}ms)")
            
        except Exception as e:
            latency_ms = int((time.time() - start) * 1000)
            save_result(conn, job_id, agent_id, 1, "failed", job_data, None, str(e), latency_ms=latency_ms)
            print(f"[✗] TB-{agent_id.split('-')[1]} failed: {e}")
            update_pipeline(conn, job_id, "error", agent_id)
            return False
    
    update_pipeline(conn, job_id, "finished")
    print(f"\n[✓] Pipeline complete. All {len(PIPELINE_ORDER)} agents executed.")
    return True


# ---------------------------------------------------------------------------
# SOMA v2 Pipeline Chain: Receptor → Classifier → Integrator → Retrograde → Agents
# ---------------------------------------------------------------------------
# The model never sees raw prose. The conversion chain transforms human text
# into structured data BEFORE any agent runs. Each module reads the structured
# output of its predecessor. This eliminates context degradation.

def run_soma_chain(conn: sqlite3.Connection, job_id: int, resume_text: str, 
                   jd_text: str, llm_client: Any = None) -> dict:
    """Run the full SOMA v2 conversion chain.
    
    Returns dict with:
      - resume_sections: classified resume sections
      - jd_recon: structured JD reconnaissance  
      - implied_skills: inferred skills from candidate
      - structured_resume: full resume schema ready for agents
      - chain_metrics: timing/tokens for each stage
    """
    from mt.receptor import clean as receptor_clean, ReceptorOutput
    from mt.classifier import ClassifierDendrite, build_resume_from_sections
    from mt.integrator import IntegratorDendrite
    from mt.retrograde import RetrogradeDendrite

    # Build the TurnKey LLM client (engine deck rotation) unless one was given.
    if llm_client is None:
        try:
            llm_client = TurnKeyLLM()
            print(f"  [TurnKey] LLM client ready (stages: classifier/integrator/retrograde)")
        except Exception as e:
            print(f"  [!] TurnKey init failed ({e}); falling back to heuristic")
            llm_client = None

    start = time.monotonic()
    chain_metrics = {}
    
    # ─── STAGE 1: Receptor ───
    print("[→] Stage 1: RECEPTOR (deterministic text clean)")
    try:
        resume_clean = receptor_clean(resume_text)
        jd_clean = receptor_clean(jd_text)
        chain_metrics["receptor"] = {
            "resume_compression": resume_clean.compression_ratio,
            "jd_compression": jd_clean.compression_ratio,
            "resume_dates_fixed": resume_clean.date_normalized,
            "jd_dates_fixed": jd_clean.date_normalized,
            "sections_found": resume_clean.sections_found,
        }
        print(f"  [✓] Resume cleaned: {resume_clean.compression_ratio:.2%} size, "
              f"{resume_clean.date_normalized} dates fixed, "
              f"{len(resume_clean.sections_found)} sections found")
    except Exception as e:
        print(f"  [✗] Receptor failed: {e}")
        return {"error": f"Receptor failed: {e}"}
    
    # ─── STAGE 2: Classifier ───
    print("[→] Stage 2: CLASSIFIER (prose → structured sections)")
    try:
        classifier = ClassifierDendrite(llm_client=llm_client)
        classified = classifier.run(resume_clean.cleaned_text, jd_clean.cleaned_text)
        resume_sections = classified.get("resume_sections", [])
        jd_sections = classified.get("jd_sections", [])
        chain_metrics["classifier"] = {
            "resume_section_count": len(resume_sections),
            "jd_section_count": len(jd_sections),
        }
        print(f"  [✓] Classified: {len(resume_sections)} resume sections, "
              f"{len(jd_sections)} JD sections")
    except Exception as e:
        print(f"  [✗] Classifier failed: {e}")
        return {"error": f"Classifier failed: {e}"}
    
    # ─── Build structured resume ───
    try:
        structured_resume = build_resume_from_sections(resume_sections)
    except Exception as e:
        print(f"  [✗] Resume building failed: {e}")
        structured_resume = {}
    
    # ─── STAGE 3: Integrator (JD Recon) ───
    print("[→] Stage 3: INTEGRATOR (structured sections → JD recon)")
    try:
        integrator = IntegratorDendrite(llm_client=llm_client)
        jd_recon = integrator.run(resume_sections, jd_clean.cleaned_text)
        chain_metrics["integrator"] = {
            "hard_skills_count": len(jd_recon.get("hard_skills", [])),
            "soft_skills_count": len(jd_recon.get("soft_skills", [])),
            "domain_keywords_count": len(jd_recon.get("domain_keywords", [])),
            "gatekeeper_credentials_count": len(jd_recon.get("gatekeeper_credentials", [])),
        }
        print(f"  [✓] JD Recon: {len(jd_recon.get('hard_skills', []))} hard skills, "
              f"{len(jd_recon.get('soft_skills', []))} soft skills, "
              f"{len(jd_recon.get('gatekeeper_credentials', []))} credentials")
    except Exception as e:
        print(f"  [✗] Integrator failed: {e}")
        # Heuristic fallback produces empty but valid recon
        jd_recon = {
            "hard_skills": [], "soft_skills": [],
            "domain_keywords": [], "gatekeeper_credentials": [],
            "required_priorities": [], "preferred_priorities": [],
        }
    
    # ─── STAGE 4: Retrograde (Implied Skills) ───
    print("[→] Stage 4: RETROGRADE (implied skills inference)")
    try:
        retrograde = RetrogradeDendrite(llm_client=llm_client)
        implied = retrograde.run(resume_sections, jd_recon, resume_clean.cleaned_text)
        implied_skills = implied.get("implied_skills", [])
        chain_metrics["retrograde"] = {
            "implied_count": len(implied_skills),
        }
        if implied_skills:
            top_skills = ", ".join(s["skill"] for s in implied_skills[:3])
            print(f"  [✓] Inferred {len(implied_skills)} skills: {top_skills}...")
        else:
            print(f"  [✓] No implied skills needed")
    except Exception as e:
        print(f"  [✗] Retrograde failed: {e}")
        implied_skills = []
    
    elapsed = (time.monotonic() - start) * 1000
    chain_metrics["total_ms"] = elapsed
    
    return {
        "resume_sections": resume_sections,
        "jd_recon": jd_recon,
        "implied_skills": implied_skills,
        "structured_resume": structured_resume,
        "chain_metrics": chain_metrics,
    }


def get_status(conn: sqlite3.Connection, job_id: int) -> dict:
    """Get pipeline status for a job."""
    job = conn.execute("SELECT * FROM job WHERE id=?", (job_id,)).fetchone()
    pipeline = conn.execute("SELECT * FROM pipeline WHERE job_id=?", (job_id,)).fetchone()
    results = conn.execute(
        "SELECT agent_id, seq, tool_name, status, latency_ms, error FROM results WHERE job_id=? ORDER BY seq",
        (job_id,)
    ).fetchall()
    
    return {
        "job": dict(job) if job else None,
        "pipeline": dict(pipeline) if pipeline else None,
        "results": [dict(r) for r in results],
    }


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def main():
    parser = argparse.ArgumentParser(description="Machine Talk Runner v2")
    sub = parser.add_subparsers(dest="command")
    
    # init-db
    init_parser = sub.add_parser("init-db")
    init_parser.add_argument("--db", required=True)
    
    # seed
    seed_parser = sub.add_parser("seed")
    seed_parser.add_argument("--db", required=True)
    seed_parser.add_argument("--job-id", required=True, type=int)
    seed_parser.add_argument("--resume-text", required=True)
    seed_parser.add_argument("--job-description", required=True)
    seed_parser.add_argument("--resume-parsed", default=None)
    seed_parser.add_argument("--agents-dir", default="./agents")
    
    # run
    run_parser = sub.add_parser("run")
    run_parser.add_argument("--db", required=True)
    run_parser.add_argument("--job-id", required=True, type=int)
    run_parser.add_argument("--agents-dir", default="./agents")
    
    # status
    status_parser = sub.add_parser("status")
    status_parser.add_argument("--db", required=True)
    status_parser.add_argument("--job-id", required=True, type=int)
    
    # soma-run: run SOMA v2 conversion chain only (no agent execution)
    soma_parser = sub.add_parser("soma-run")
    soma_parser.add_argument("--resume-text", required=True, help="Path to resume text file or raw text")
    soma_parser.add_argument("--jd-text", required=True, help="Path to JD text file or raw text")
    soma_parser.add_argument("--resume-file", default=None, help="Path to resume file (alternative to --resume-text)")
    soma_parser.add_argument("--jd-file", default=None, help="Path to JD file (alternative to --jd-text)")
    soma_parser.add_argument("--output", default=None, help="Output JSON file (default: stdout)")
    soma_parser.add_argument("--llm-client", default=None, help="LLM client name for LLM-based stages")
    
    # build-resume: build structured resume from text file
    build_parser = sub.add_parser("build-resume")
    build_parser.add_argument("--input", required=True, help="Path to resume text file")
    build_parser.add_argument("--output", default=None, help="Output JSON file (default: stdout)")
    
    args = parser.parse_args()
    
    if args.command == "init-db":
        init_db(args.db)
        print(f"[✓] DB initialized: {args.db}")
        
    elif args.command == "seed":
        init_db(args.db)
        conn = load_job_db(args.db, args.job_id)
        
        # Load agent specs — files are lowercase (tb-100.json) but agent_id inside is uppercase (TB-100)
        agent_jsons = {}
        for agent_id in PIPELINE_ORDER:
            fname = agent_id.lower() + ".json"
            path = os.path.join(args.agents_dir, fname)
            if os.path.exists(path):
                with open(path) as f:
                    spec = json.load(f)
                agent_jsons[spec["agent_id"]] = spec
            else:
                print(f"[!] Agent file not found: {path}")
        
        # Seed job
        resume_parsed = json.loads(args.resume_parsed) if args.resume_parsed else None
        seed_job(conn, args.job_id, args.resume_text, args.job_description, resume_parsed)
        
        # Seed tools
        seed_tools(conn, args.job_id, agent_jsons)
        
        tools_count = sum(len(extract_tools_from_spec(a, args.job_id)) for a in agent_jsons.values())
        print(f"[✓] Job {args.job_id} seeded with {len(agent_jsons)} agents, {tools_count} tools")
        conn.close()
        
    elif args.command == "run":
        conn = load_job_db(args.db, args.job_id)
        
        # Load agent specs
        agent_jsons = {}
        for agent_id in PIPELINE_ORDER:
            path = os.path.join(args.agents_dir, f"{agent_id}.json")
            if os.path.exists(path):
                with open(path) as f:
                    agent_jsons[agent_id] = json.load(f)
        
        success = run_pipeline(conn, args.job_id, agent_jsons)
        conn.close()
        sys.exit(0 if success else 1)
        
    elif args.command == "status":
        conn = load_job_db(args.db, args.job_id)
        status = get_status(conn, args.job_id)
        print(json.dumps(status, indent=2, default=str))
        conn.close()
        
    elif args.command == "soma-run":
        # Load resume and JD text
        resume_text = args.resume_file if args.resume_file else args.resume_text
        jd_text = args.jd_file if args.jd_file else args.jd_text
        if not args.resume_file and args.resume_text:
            try:
                with open(args.resume_text) as f:
                    resume_text = f.read()
            except IsADirectoryError:
                resume_text = args.resume_text
            except FileNotFoundError:
                resume_text = args.resume_text
        if not args.jd_file and args.jd_text:
            try:
                with open(args.jd_text) as f:
                    jd_text = f.read()
            except IsADirectoryError:
                jd_text = args.jd_text
            except FileNotFoundError:
                jd_text = args.jd_text
        
        # Run SOMA chain
        result = run_soma_chain(None, 0, resume_text, jd_text)
        output = json.dumps(result, indent=2, default=str)
        if args.output:
            with open(args.output, "w") as f:
                f.write(output)
            print(f"[✓] SOMA chain complete. Output: {args.output}")
        else:
            print(output)
        
    elif args.command == "build-resume":
        from mt.receptor import clean as receptor_clean
        from mt.classifier import ClassifierDendrite, build_resume_from_sections
        
        with open(args.input) as f:
            resume_text = f.read()
        clean = receptor_clean(resume_text)
        classifier = ClassifierDendrite(llm_client=None)
        classified = classifier.run(clean.cleaned_text, "")
        structured = build_resume_from_sections(classified.get("resume_sections", []))
        structured["_chain_metrics"] = {
            "compression": clean.compression_ratio,
            "sections_found": clean.sections_found,
            "dates_fixed": clean.date_normalized,
        }
        output = json.dumps(structured, indent=2, default=str)
        if args.output:
            with open(args.output, "w") as f:
                f.write(output)
            print(f"[✓] Structured resume: {args.output}")
        else:
            print(output)
        
    else:
        parser.print_help()


if __name__ == "__main__":
    main()
