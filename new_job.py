#!/usr/bin/env python3
"""Create a new per-job resume Soma database.

Usage:
  python new_job.py --template resume_soma_template.db --job-id job_001 \
                    --title "Senior Automation Engineer" --company "Acme" \
                    --master master.txt --jd jd.txt --out jobs/job_001/resume.db
"""

import argparse
import json
import shutil
import sqlite3
from pathlib import Path

def main():
    p = argparse.ArgumentParser()
    p.add_argument("--template", type=Path, required=True)
    p.add_argument("--job-id", required=True)
    p.add_argument("--title", required=True)
    p.add_argument("--company", required=True)
    p.add_argument("--master", type=Path, required=True)
    p.add_argument("--jd", type=Path, required=True)
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--force", action="store_true")
    args = p.parse_args()

    if args.out.exists() and not args.force:
        raise SystemExit(f"{args.out} already exists. Use --force to overwrite.")

    args.out.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(args.template, args.out)

    con = sqlite3.connect(args.out)
    con.execute("PRAGMA journal_mode=DELETE;")
    con.execute("PRAGMA wal_checkpoint(TRUNCATE);")

    master_text = args.master.read_text(encoding="utf-8")
    jd_text = args.jd.read_text(encoding="utf-8")

    con.execute(
        "INSERT INTO jobs (job_id, title, company, status) VALUES (?, ?, ?, 'PENDING')",
        (args.job_id, args.title, args.company),
    )
    # Canonical ceiling. The MasterResume node below is graph presence only.
    # Do not treat the node properties as a second source of truth.
    con.execute(
        "INSERT INTO master_resume (resume_id, content) VALUES (1, ?)",
        (master_text,),
    )

    # Provenance graph
    job_anchor = f"{args.job_id}:anchor"
    master_node = f"{args.job_id}:master"
    jd_node = f"{args.job_id}:jd"

    con.execute(
        """INSERT INTO nodes (node_id, node_type, properties)
           VALUES (?, 'JobAnchor', ?)""",
        (job_anchor, json.dumps({"job_id": args.job_id, "title": args.title, "company": args.company})),
    )
    # Graph presence only. Canonical content lives in master_resume table.
    con.execute(
        """INSERT INTO nodes (node_id, node_type, properties)
           VALUES (?, 'MasterResume', ?)""",
        (master_node, json.dumps({"job_id": args.job_id, "content_ref": "master_resume.resume_id=1"})),
    )
    con.execute(
        """INSERT INTO nodes (node_id, node_type, properties)
           VALUES (?, 'JobDescription', ?)""",
        (jd_node, json.dumps({"job_id": args.job_id, "text": jd_text})),
    )
    con.execute(
        """INSERT INTO edges (edge_id, source, rel_type, target)
           VALUES (?, ?, 'CONTAINS', ?)""",
        (f"{args.job_id}:contains:master", job_anchor, master_node),
    )
    con.execute(
        """INSERT INTO edges (edge_id, source, rel_type, target)
           VALUES (?, ?, 'CONTAINS', ?)""",
        (f"{args.job_id}:contains:jd", job_anchor, jd_node),
    )
    # No FEEDS edge yet. Stage 0 (EXPERIENCE_DB) will write the first real handoff.
    # JobAnchor does not feed the JD. The master does not feed the JD.

    con.execute(
        """INSERT INTO pipeline_ledger (stage, from_agent, to_agent, upstream_hash, payload_hash)
           VALUES (0, 'GENESIS', 'EXPERIENCE_DB', 'GENESIS', 'GENESIS')""",
    )
    con.commit()
    con.close()
    print(f"Created: {args.out}")

if __name__ == "__main__":
    main()
