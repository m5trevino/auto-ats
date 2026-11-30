#!/usr/bin/env python3
"""Build the resume Soma template.

Usage:
  python build_resume_soma.py --contracts-dir machine-talk/contracts --agents-dir agents --out resume_soma_template.db
"""

import argparse
import hashlib
import json
import sqlite3
from pathlib import Path

# Kernel and router are not stages. Stage indices match the routing table.
CONTRACTS = [
    ("ATS_KERNEL",    "kernel", None, "ats-kernel.md"),
    ("EXPERIENCE_DB", "stage",  0,    "tb-001-experience-db.md"),
    ("RESUME_ROUTER", "router", None, "tb-002-resume-router.md"),
    ("ATS_SCORER",    "stage",  None, "tb-003-ats-scorer.md"),
    ("TB-100",        "stage",  2,    "tb-100-implicator.md"),
    ("TB-101",        "stage",  1,    "tb-101-jd-recon.md"),
    ("TB-102",        "stage",  3,    "tb-102-summary-forge.md"),
    ("TB-103",        "stage",  4,    "tb-103-skills-array.md"),
    ("TB-104",        "stage",  5,    "tb-104-projects-edu-certs.md"),
    ("TB-105",        "stage",  6,    "tb-105-final-polish.md"),
    ("TB-106",        "stage",  8,    "tb-106-finalizer.md"),
]

def sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()

def main():
    p = argparse.ArgumentParser()
    p.add_argument("--contracts-dir", type=Path, default=Path("machine-talk/contracts"))
    p.add_argument("--agents-dir", type=Path, default=Path("agents"))
    p.add_argument("--template", type=Path, default=Path("resume_soma_template.sql"))
    p.add_argument("--out", type=Path, default=Path("resume_soma_template.db"))
    args = p.parse_args()

    if args.out.exists():
        args.out.unlink()

    con = sqlite3.connect(args.out)
    con.executescript(args.template.read_text(encoding="utf-8"))

    for tb_id, role, stage_index, filename in CONTRACTS:
        body = (args.contracts_dir / filename).read_text(encoding="utf-8")
        body_hash = sha256(body)
        con.execute(
            """INSERT INTO machine_talk_contracts
               (tb_id, stage_index, agent, role, version, body, body_sha256)
               VALUES (?, ?, ?, ?, '1.0.0', ?, ?)""",
            (tb_id, stage_index, tb_id, role, body, body_hash),
        )

        import re
        m = re.search('tb-[0-9]+', filename)
        json_name = (m.group(0) + '.json') if m else filename.replace('.md', '.json')
        json_path = args.agents_dir / json_name
        if json_path.exists():
            data = json.loads(json_path.read_text(encoding="utf-8"))
            contract = json.dumps(data.get("output_contract", data), indent=2)
            # Align with machine_talk_runner.py: tb-100_execute
            tool_name = f"{tb_id.lower()}_execute"
            con.execute(
                """INSERT OR REPLACE INTO tools (tool_name, tb_id, output_contract, version)
                   VALUES (?, ?, ?, '1.0.0')""",
                (tool_name, tb_id, contract),
            )

    con.commit()
    con.close()
    print(f"Built: {args.out}")

if __name__ == "__main__":
    main()
