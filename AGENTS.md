# AGENTS.md — auto-ATS is TOOL-CALLING ONLY

## The one rule
LLMs are called ONLY via tool schemas stored in the per-job SQLite DB. No prompts. No prose to a model. Ever.

- Instructions = `machine_talk_contracts` rows (md bodies, sha256), seeded from `machine-talk/contracts/`
- Tool schemas = `tools` rows (JSON output_contract, e.g. `tb-101_execute`), seeded from `agents/*.json`
- Stage graph = `machine_talk_routing` (stages 0–8); audit chain = `pipeline_ledger` (sha256, GENESIS start)
- Scoring law = ATS_KERNEL contract (hard 3.0 / soft 1.0 / preferred ×0.6; gate baseline ≥ 35.0)

A model call = `tools=[<tool from DB>]` + ONE user message of pure JSON data (master text, JD, prior stage outputs). No system prompt. No fences. No few-shot text. Writing a prompt string = doing it wrong.

## Forbidden (archived in auto-ats-nov30.tar.gz — never restore/recreate)
orchestrator.py, pipeline-scripts/strike_handler.py, machine_talk_runner.py, resume_ingester.py, payloads/prompts/, any render_prompt-style function, any {"role":"system"} message, any prose instruction to an LLM.

## Pipeline
1. `python3 build_resume_soma.py` → resume_soma_template.db (once)
2. Per job: `python3 new_job.py --template resume_soma_template.db --job-id <id> --title … --company … --master master.txt --jd jd.txt --out jobs/<id>/resume.db`
3. Run stages 0→8 per machine_talk_routing. LLM stages = one tool call each from `tools`. Deterministic stages (TB-001 load, TB-002 ledger/route, TB-003 score, TB-106 write) are runner code, NOT model calls.
4. Gate: baseline < 35.0 → stop.
5. Success metric = final_score − baseline_score. Preservation: every emitted string traces to master_resume (the ceiling). Invention = ∅.

## Adding an agent
New md in machine-talk/contracts/ + output_contract in agents/tb-XXX.json + routing edge in resume_soma_template.sql + rebuild template. Never patch instructions via runtime prompts.

## Invariants
Model output = raw JSON ({…}, no fences/prose). Pass-through fields byte-identical. Experience is pass-through (TB-104 v1.0.1). TB-100 inferred skills: skills array only, confidence 0.50–0.92, cap 16. Metrics trace to master.
