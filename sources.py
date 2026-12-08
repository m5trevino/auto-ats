"""Job sources: load scrape files, remove jobs by source, UI saves, change tracking.

Every job carries source_file (basename of the scrape file it came from;
NULL = 'legacy', i.e. imported before tracking existed) and imported_at.
job_events records every import, status change and removal with a timestamp
(status changes and removals are captured by SQLite triggers, so every route
that changes a status is covered without touching it).
"""
import colorsys
import glob
import hashlib
import json
import os
import re
import sqlite3
from datetime import datetime
from urllib.parse import urlparse

from flask import Blueprint, jsonify, request

DB_FILE = "jobs.db"
SAVES_DIR = "ui-saves"
EXCLUDE = {"job_history.json", "categorized_tags.json", "blacklist.json", "package.json",
           "tsconfig.json", "user_prompts.json", "master_resume.json", "resume-strike-team.json",
           "ai-engine-models.json", "provider_config.json", "autoats_profile.json", "profile.json",
           "scrape_fail_clean.json"}

bp = Blueprint("sources", __name__)

# ── SOURCE (where a job originally came from) ────────────────────────────────
# The source of a job is the sub-folder name under scrapes/<source>/ it was
# imported from. Detection is generic (any folder works); SOURCE_META below is
# only an optional display-name/color override, unknown sources get a
# title-cased name and a stable color derived from the slug.
SCRAPE_ROOT = "scrapes"
LEGACY_INDEED_DIR = "indeed-scrapes"
SOURCE_META = {
    "honest": ("HonestJobs", "#d9480f"),
    "indeed": ("Indeed", "#2557a7"),
    "manual": ("Manual", "#5f6b7a"),
    "unknown": ("Unknown", "#868e96"),
}
SOURCE_ALIASES = {"honestjobs": "honest", "honestjobs.com": "honest", "indeed.com": "indeed"}


def slugify_source(val):
    """'HonestJobs' -> 'honest', 'My Board' -> 'my-board'. '' / None -> ''."""
    s = re.sub(r"[^a-z0-9._-]+", "-", str(val or "").strip().lower()).strip("-")
    return SOURCE_ALIASES.get(s, s)


def source_from_path(path):
    """scrapes/<src>/.../file.json -> '<src>'; indeed-scrapes/*.json -> 'indeed'; else ''."""
    if not path:
        return ""
    parts = os.path.normpath(os.path.abspath(path)).split(os.sep)
    root = os.path.abspath(".")
    try:
        rel = os.path.relpath(os.path.abspath(path), root).split(os.sep)
    except ValueError:
        rel = parts
    for i, part in enumerate(rel[:-1]):
        if part == SCRAPE_ROOT and i + 1 < len(rel) - 1:
            return slugify_source(rel[i + 1])
        if part == LEGACY_INDEED_DIR:
            return "indeed"
    return ""


def source_from_url(url):
    try:
        host = (urlparse(str(url or "")).hostname or "").lower()
    except Exception:
        return ""
    if not host:
        return ""
    if "indeed." in host:
        return "indeed"
    if "honestjobs" in host:
        return "honest"
    labels = host.split(".")
    if len(labels) >= 2:
        sld = labels[-3] if len(labels) >= 3 and labels[-2] in ("co", "com", "org", "net") else labels[-2]
        return slugify_source(sld)
    return ""


def guess_source(record=None, url=None, filename=None, default="unknown"):
    """Best-effort source for a job record: explicit record['source'] > url host > file name hints."""
    rec = record if isinstance(record, dict) else {}
    s = slugify_source(rec.get("source")) if isinstance(rec.get("source"), str) else ""
    if s and s != "unknown":
        return s
    u = url or rec.get("url") or rec.get("jobUrl") or rec.get("link") or rec.get("job_url") or ""
    s = source_from_url(u)
    if s:
        return s
    fn = (filename or "").lower()
    if fn.startswith("honestjobs"):
        return "honest"
    if "indeed" in fn:
        return "indeed"
    return default


def source_meta(slug):
    slug = slug or "unknown"
    if slug in SOURCE_META:
        name, color = SOURCE_META[slug]
    else:
        name = slug.replace("-", " ").replace("_", " ").title()
        h = int(hashlib.md5(slug.encode()).hexdigest()[:6], 16) % 360
        r, g, b = colorsys.hls_to_rgb(h / 360.0, 0.36, 0.55)
        color = "#%02x%02x%02x" % (int(r * 255), int(g * 255), int(b * 255))
    return {"source": slug, "name": name, "color": color}


def _scrape_file_sources():
    """basename -> source for every file currently under scrapes/*/ (recursive) or indeed-scrapes/."""
    m = {}
    for f in glob.glob(os.path.join(SCRAPE_ROOT, "**", "*.json"), recursive=True) + \
            glob.glob(os.path.join(LEGACY_INDEED_DIR, "*.json")):
        s = source_from_path(f)
        if s:
            m.setdefault(os.path.basename(f), s)
    return m


def backfill_sources(conn):
    """Fill jobs.source where NULL/empty. Idempotent, cheap when nothing to do.
    Order: scrape folder of source_file > url host in raw_json > raw_json.source > file-name hint > 'unknown'
    (jobs added by hand with no url get 'manual')."""
    rows = conn.execute("SELECT id, source_file, raw_json FROM jobs WHERE source IS NULL OR source=''").fetchall()
    if not rows:
        return 0
    fmap = _scrape_file_sources()
    for r in rows:
        jid, sf, raw = r[0], r[1], r[2]
        src = fmap.get(sf or "", "")
        if not src:
            try:
                rec = json.loads(raw) if raw else {}
            except Exception:
                rec = {}
            src = guess_source(rec if isinstance(rec, dict) else {}, filename=sf,
                               default=("manual" if sf == "manual" else "unknown"))
        conn.execute("UPDATE jobs SET source=? WHERE id=?", (src, jid))
    conn.commit()
    return len(rows)


def now():
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def connect():
    conn = sqlite3.connect(DB_FILE, timeout=30)
    conn.execute("PRAGMA busy_timeout = 30000")
    conn.row_factory = sqlite3.Row
    return conn


def ensure_schema(conn=None):
    """Idempotent. Adds tracking columns/tables/triggers. Never changes job data."""
    own = conn is None
    conn = conn or connect()
    cols = [r[1] for r in conn.execute("PRAGMA table_info(jobs)").fetchall()]
    for col in ("generated_at", "source_file", "imported_at", "ui_save", "source"):
        if col not in cols:
            conn.execute(f"ALTER TABLE jobs ADD COLUMN {col} TEXT")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_jobs_source ON jobs(source)")
    conn.execute("""CREATE TABLE IF NOT EXISTS job_events (
        id INTEGER PRIMARY KEY AUTOINCREMENT, job_id TEXT, ts TEXT, event TEXT,
        from_status TEXT, to_status TEXT, source TEXT, source_file TEXT, title TEXT, company TEXT)""")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_job_events_job ON job_events(job_id)")
    conn.execute("CREATE TABLE IF NOT EXISTS event_ctx (v TEXT)")
    conn.execute("""CREATE TRIGGER IF NOT EXISTS trg_jobs_status AFTER UPDATE OF status ON jobs
        WHEN OLD.status IS NOT NEW.status BEGIN
          INSERT INTO job_events(job_id, ts, event, from_status, to_status, source, source_file, title, company)
          VALUES (NEW.id, datetime('now','localtime'), 'status', OLD.status, NEW.status,
                  COALESCE((SELECT v FROM event_ctx LIMIT 1), 'ui'),
                  COALESCE(NEW.source_file,'legacy'), NEW.title, NEW.company);
        END""")
    conn.execute("""CREATE TRIGGER IF NOT EXISTS trg_jobs_delete AFTER DELETE ON jobs BEGIN
          INSERT INTO job_events(job_id, ts, event, from_status, to_status, source, source_file, title, company)
          VALUES (OLD.id, datetime('now','localtime'), 'removed', OLD.status, NULL,
                  COALESCE((SELECT v FROM event_ctx LIMIT 1), 'ui'),
                  COALESCE(OLD.source_file,'legacy'), OLD.title, OLD.company);
        END""")
    conn.execute("DELETE FROM event_ctx")
    conn.commit()
    try:
        backfill_sources(conn)
    except Exception as e:  # never block startup on a backfill problem
        print(f"[!] source backfill: {e}")
    if own:
        conn.close()


def _read_records(path):
    with open(path, "r", encoding="utf-8") as fh:
        content = json.load(fh)
    if isinstance(content, dict):
        content = content.get("jobs") or content.get("items") or content.get("data") or []
    return content if isinstance(content, list) else []


def scrape_files():
    out = {}
    cands = (glob.glob("*.json") + glob.glob("indeed-scrapes/*.json") + glob.glob("scrapes/*.json")
             + glob.glob(os.path.join(SCRAPE_ROOT, "**", "*.json"), recursive=True))
    for f in sorted(set(cands)):
        base = os.path.basename(f)
        if base in EXCLUDE or "input_json" in f or base in out:
            continue
        try:
            recs = _read_records(f)
        except Exception:
            continue
        if not recs or not isinstance(recs[0], dict):
            continue
        if not (recs[0].get("title") or recs[0].get("jobTitle") or recs[0].get("positionName")):
            continue
        out[base] = {"path": f, "name": base, "count": len(recs), "source": source_from_path(f),
                     "keys": [r.get("key") for r in recs if isinstance(r, dict)],
                     "size_kb": round(os.path.getsize(f) / 1024, 1),
                     "modified": datetime.fromtimestamp(os.path.getmtime(f)).strftime("%Y-%m-%d %H:%M:%S")}
    return out


def save_files():
    out = []
    for f in sorted(glob.glob(os.path.join(SAVES_DIR, "ui-save-*.json")), reverse=True):
        try:
            with open(f, "r", encoding="utf-8") as fh:
                d = json.load(fh)
            out.append({"name": os.path.basename(f), "created_at": d.get("created_at"),
                        "provenance": d.get("provenance"), "total": d.get("total"),
                        "counts": d.get("counts"), "source_files": d.get("source_files")})
        except Exception:
            continue
    return out


def _events(conn, job_ids=None):
    if job_ids is None:
        rows = conn.execute("SELECT * FROM job_events ORDER BY id").fetchall()
    else:
        ids = list(job_ids)
        rows = []
        for i in range(0, len(ids), 500):
            chunk = ids[i:i + 500]
            rows += conn.execute(f"SELECT * FROM job_events WHERE job_id IN ({','.join('?' * len(chunk))}) ORDER BY id",
                                 chunk).fetchall()
    by = {}
    for r in rows:
        by.setdefault(r["job_id"], []).append({"ts": r["ts"], "event": r["event"], "from": r["from_status"],
                                               "to": r["to_status"], "source": r["source"]})
    return by


@bp.route("/api/sources")
def list_sources():
    conn = connect()
    ensure_schema(conn)
    db = {}
    for r in conn.execute("""SELECT COALESCE(source_file,'legacy') s, COALESCE(status,'NEW') st, COUNT(*) n,
                                    MIN(imported_at) first, MAX(imported_at) last
                             FROM jobs GROUP BY s, st""").fetchall():
        d = db.setdefault(r["s"], {"by_status": {}, "total": 0, "first_import": r["first"], "last_import": r["last"]})
        d["by_status"][r["st"]] = r["n"]
        d["total"] += r["n"]
        if r["first"] and (not d["first_import"] or r["first"] < d["first_import"]):
            d["first_import"] = r["first"]
        if r["last"] and (not d["last_import"] or r["last"] > d["last_import"]):
            d["last_import"] = r["last"]
    conn.close()
    files = scrape_files()
    out = []
    for name, f in files.items():
        d = db.pop(name, None) or {"by_status": {}, "total": 0, "first_import": None, "last_import": None}
        out.append({"name": name, "path": f["path"], "kind": "scrape", "file_count": f["count"],
                    "source": f.get("source") or "", "source_info": source_meta(f.get("source") or "unknown"),
                    "size_kb": f["size_kb"], "file_modified": f["modified"], "loaded": d["total"] > 0, **d})
    for name, d in db.items():  # sources in DB with no file on disk (legacy, manual, deleted files)
        out.append({"name": name, "path": None, "kind": "legacy" if name == "legacy" else "db-only",
                    "file_count": None, "loaded": True, **d})
    out.sort(key=lambda x: (not x["loaded"], x["kind"] == "legacy", x["name"]))
    return jsonify({"sources": out, "saves": save_files()})


@bp.route("/api/sources/load", methods=["POST"])
def load_source():
    """Load ONE scrape file (additive). Delegates to migration_engine (dedupe by job key)."""
    import migration_engine
    name = (request.json or {}).get("name", "")
    files = scrape_files()
    f = files.get(name) or files.get(os.path.basename(name))
    if not f:
        return jsonify({"status": "error", "reason": f"file not found: {name}"}), 404
    conn = connect(); ensure_schema(conn); conn.close()
    stats = migration_engine.process_files([f["path"]])
    return jsonify({"status": "success", "name": name, "stats": stats})


@bp.route("/api/sources/remove", methods=["POST"])
def remove_source():
    name = (request.json or {}).get("name", "")
    if not name or name == "legacy":
        return jsonify({"status": "error", "reason": "pick a scrape file source"}), 400
    conn = connect()
    ensure_schema(conn)
    conn.execute("INSERT INTO event_ctx(v) VALUES (?)", (f"remove-source:{name}",))
    n = conn.execute("DELETE FROM jobs WHERE source_file=?", (name,)).rowcount
    conn.execute("DELETE FROM event_ctx")
    conn.commit()
    conn.close()
    return jsonify({"status": "removed", "name": name, "count": n})


@bp.route("/api/sources/save", methods=["POST"])
def save_state():
    conn = connect()
    ensure_schema(conn)
    rows = conn.execute("SELECT * FROM jobs ORDER BY COALESCE(source_file,'legacy'), id").fetchall()
    ev = _events(conn)
    conn.close()
    counts, srcs, jobs = {}, {}, []
    for r in rows:
        st = r["status"] or "NEW"
        sf = r["source_file"] or "legacy"
        counts[st] = counts.get(st, 0) + 1
        srcs[sf] = srcs.get(sf, 0) + 1
        try:
            raw = json.loads(r["raw_json"]) if r["raw_json"] else None
        except Exception:
            raw = r["raw_json"]
        jobs.append({"id": r["id"], "title": r["title"], "company": r["company"], "city": r["city"],
                     "state": r["state"], "status": st, "score": r["score"], "date_posted": r["date_posted"],
                     "annual_pay": r["annual_pay"], "pay_fmt": r["pay_fmt"], "source_file": sf,
                     "source": r["source"] if "source" in r.keys() else None,
                     "imported_at": r["imported_at"], "generated_at": r["generated_at"],
                     "ui_save": r["ui_save"], "events": ev.get(r["id"], []), "raw": raw})
    ts = datetime.now()
    os.makedirs(SAVES_DIR, exist_ok=True)
    name = f"ui-save-{ts.strftime('%Y%m%d-%H%M%S')}.json"
    data = {"provenance": "ui-save", "note": "Saved from the Auto-ATS UI. Not scraped source data.",
            "created_at": ts.strftime("%Y-%m-%d %H:%M:%S"), "total": len(jobs), "counts": counts,
            "source_files": srcs, "jobs": jobs}
    with open(os.path.join(SAVES_DIR, name), "w", encoding="utf-8") as fh:
        json.dump(data, fh, indent=1)
    return jsonify({"status": "saved", "name": name, "total": len(jobs), "counts": counts})


@bp.route("/api/sources/load_save", methods=["POST"])
def load_save():
    """Restore a UI save: jobs missing from the DB are re-added, statuses set back
    to what the save had. Original source_file kept; ui_save marks where it came from.
    Jobs in the DB that are not in the save are left alone."""
    name = os.path.basename((request.json or {}).get("name", ""))
    path = os.path.join(SAVES_DIR, name)
    if not os.path.exists(path):
        return jsonify({"status": "error", "reason": f"save not found: {name}"}), 404
    with open(path, "r", encoding="utf-8") as fh:
        d = json.load(fh)
    if d.get("provenance") != "ui-save":
        return jsonify({"status": "error", "reason": "not a ui-save file"}), 400
    conn = connect()
    ensure_schema(conn)
    conn.execute("INSERT INTO event_ctx(v) VALUES (?)", (f"ui-save:{name}",))
    added = restored = same = 0
    t = now()
    for j in d.get("jobs", []):
        sf = None if j.get("source_file") == "legacy" else j.get("source_file")
        row = conn.execute("SELECT status FROM jobs WHERE id=?", (j["id"],)).fetchone()
        if row is None:
            raw = j.get("raw")
            conn.execute("""INSERT INTO jobs (id,title,company,city,state,date_posted,annual_pay,pay_fmt,score,
                            raw_json,status,generated_at,source_file,imported_at,ui_save,source)
                            VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                         (j["id"], j.get("title"), j.get("company"), j.get("city"), j.get("state"),
                          j.get("date_posted"), j.get("annual_pay"), j.get("pay_fmt"), j.get("score"),
                          raw if isinstance(raw, str) else json.dumps(raw), j.get("status"),
                          j.get("generated_at"), sf, j.get("imported_at"), name,
                          slugify_source(j.get("source")) or guess_source(raw if isinstance(raw, dict) else {}, filename=sf)))
            conn.execute("""INSERT INTO job_events(job_id,ts,event,from_status,to_status,source,source_file,title,company)
                            VALUES (?,?,?,?,?,?,?,?,?)""",
                         (j["id"], t, "restored", None, j.get("status"), f"ui-save:{name}",
                          j.get("source_file"), j.get("title"), j.get("company")))
            added += 1
        elif (row["status"] or "NEW") != j.get("status"):
            conn.execute("UPDATE jobs SET status=?, ui_save=? WHERE id=?", (j.get("status"), name, j["id"]))
            restored += 1
        else:
            same += 1
    conn.execute("DELETE FROM event_ctx")
    conn.commit()
    conn.close()
    return jsonify({"status": "loaded", "name": name, "added": added, "status_restored": restored, "unchanged": same})


@bp.route("/api/sources/changes")
def changes():
    """What changed for one source: a scrape file vs the DB, or a UI save vs the DB now."""
    name = request.args.get("name", "")
    conn = connect()
    ensure_schema(conn)
    rows_out = []
    summary = {}
    if name.startswith("ui-save-"):
        path = os.path.join(SAVES_DIR, os.path.basename(name))
        if not os.path.exists(path):
            conn.close()
            return jsonify({"status": "error", "reason": "save not found"}), 404
        with open(path, "r", encoding="utf-8") as fh:
            d = json.load(fh)
        saved = {j["id"]: j for j in d.get("jobs", [])}
        cur = {r["id"]: r for r in conn.execute("SELECT id,title,company,status,source_file,imported_at FROM jobs")}
        ev = _events(conn, set(saved) | set(cur))
        created = d.get("created_at") or ""
        summary = {"kind": "ui-save", "saved_at": created, "in_save": len(saved), "in_db_now": len(cur),
                   "removed_since": 0, "added_since": 0, "status_changed_since": 0}
        for jid, j in saved.items():
            r = cur.get(jid)
            if r is None:
                change = "removed since save"; summary["removed_since"] += 1; now_st = None
            elif (r["status"] or "NEW") != j["status"]:
                change = "status changed since save"; summary["status_changed_since"] += 1; now_st = r["status"] or "NEW"
            else:
                continue
            rows_out.append({"id": jid, "title": j.get("title"), "company": j.get("company"),
                             "source_file": j.get("source_file"), "was": j["status"], "now": now_st, "change": change,
                             "events": [e for e in ev.get(jid, []) if (e["ts"] or "") >= created]})
        for jid, r in cur.items():
            if jid not in saved:
                summary["added_since"] += 1
                rows_out.append({"id": jid, "title": r["title"], "company": r["company"],
                                 "source_file": r["source_file"] or "legacy", "was": None,
                                 "now": r["status"] or "NEW", "change": "added since save",
                                 "events": [e for e in ev.get(jid, []) if (e["ts"] or "") >= created]})
    else:
        f = scrape_files().get(name)
        file_keys = set(k for k in (f["keys"] if f else []) if k)
        mine = {r["id"]: r for r in conn.execute(
            "SELECT id,title,company,status,source_file,imported_at FROM jobs WHERE COALESCE(source_file,'legacy')=?", (name,))}
        others = {}
        if file_keys:
            ks = list(file_keys)
            others = {r["id"]: r for r in conn.execute(
                f"SELECT id,title,company,status,source_file FROM jobs WHERE id IN ({','.join('?' * len(ks))})", ks)
                if (r["source_file"] or "legacy") != name}
        removed_ids = {r["job_id"]: r for r in conn.execute(
            "SELECT job_id,title,company,MAX(ts) ts FROM job_events WHERE source_file=? AND event='removed' GROUP BY job_id", (name,))}
        ev = _events(conn, file_keys | set(mine) | set(removed_ids))
        summary = {"kind": "scrape" if f else "db-only", "in_file": len(file_keys) if f else None,
                   "loaded": len(mine), "status_changed": 0, "removed": 0, "under_other_source": len(others),
                   "not_loaded": 0}
        for jid, r in mine.items():
            e = ev.get(jid, [])
            st = r["status"] or "NEW"
            changed = any(x["event"] == "status" for x in e)
            if changed:
                summary["status_changed"] += 1
            was = next((x["to"] for x in e if x["event"] == "imported"), "NEW")
            rows_out.append({"id": jid, "title": r["title"], "company": r["company"], "imported_at": r["imported_at"],
                             "was": was, "now": st, "change": "status changed" if changed else "unchanged",
                             "events": e})
        for jid in file_keys - set(mine):
            if jid in others:
                o = others[jid]
                rows_out.append({"id": jid, "title": o["title"], "company": o["company"], "was": None,
                                 "now": o["status"] or "NEW",
                                 "change": f"already in DB from {o['source_file'] or 'legacy'} (not duplicated)",
                                 "events": ev.get(jid, [])})
            elif jid in removed_ids:
                summary["removed"] += 1
                rr = removed_ids[jid]
                rows_out.append({"id": jid, "title": rr["title"], "company": rr["company"], "was": None, "now": None,
                                 "change": f"removed {rr['ts']}", "events": ev.get(jid, [])})
            else:
                summary["not_loaded"] += 1
                rows_out.append({"id": jid, "title": None, "company": None, "was": None, "now": None,
                                 "change": "in file, not loaded", "events": []})
    conn.close()
    order = {"status changed": 0, "status changed since save": 0}
    rows_out.sort(key=lambda x: (order.get(x["change"], 1), x["change"], x.get("title") or ""))
    return jsonify({"name": name, "summary": summary, "rows": rows_out})


@bp.route("/api/job_sources")
def job_sources():
    """Sources present in the DB (for the source filter chips), with display name/color."""
    conn = connect()
    ensure_schema(conn)
    rows = conn.execute("SELECT COALESCE(NULLIF(source,''),'unknown') s, COUNT(*) n FROM jobs GROUP BY s ORDER BY n DESC, s").fetchall()
    conn.close()
    return jsonify([{**source_meta(r["s"]), "total": r["n"]} for r in rows])
