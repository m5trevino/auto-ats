from flask import Flask, jsonify, request, send_from_directory
import sqlite3
import json
import os
import random
import glob
import traceback
import subprocess
import re
import threading
from datetime import datetime
import httpx
from dotenv import load_dotenv

# Store original proxy environment variables to restore them later
_original_http_proxy = os.environ.get('HTTP_PROXY')
_original_https_proxy = os.environ.get('HTTPS_PROXY')
_original_all_proxy = os.environ.get('ALL_PROXY')
_original_no_proxy = os.environ.get('NO_PROXY')

# Clear proxy environment variables for this process to prevent external interference
if 'HTTP_PROXY' in os.environ: del os.environ['HTTP_PROXY']
if 'HTTPS_PROXY' in os.environ: del os.environ['HTTPS_PROXY']
if 'ALL_PROXY' in os.environ: del os.environ['ALL_PROXY']
# Also ensure NO_PROXY is cleared or set to bypass localhost if needed
if 'NO_PROXY' in os.environ: del os.environ['NO_PROXY']

# Make pipeline-scripts and project root importable
import sys
_PROJECT_ROOT = os.path.dirname(os.path.abspath(__file__))
_PIPELINE_SCRIPTS = os.path.join(_PROJECT_ROOT, "pipeline-scripts")
for p in (_PROJECT_ROOT, _PIPELINE_SCRIPTS):
    if p not in sys.path:
        sys.path.insert(0, p)

try:
    import migration_engine
    import pdf_engine
    from ats_scorer import ATSScorer
    from job_import import add_job, import_jobs
except ImportError as e:
    print(f"[!] CRITICAL ENGINE IMPORT ERROR: {e}")

PIPELINE_REMOVED = "prompt pipeline removed — use soma machine-talk DB"

load_dotenv()

app = Flask(__name__, static_folder='static', template_folder='templates')

import sources as _sources
app.register_blueprint(_sources.bp)
try:
    _sources.ensure_schema()
except Exception as _e:
    print(f"[!] sources schema: {_e}")

# --- CONFIGURATION ---
DB_FILE = 'jobs.db'
HISTORY_FILE = 'job_history.json'
TAGS_FILE = 'categorized_tags.json'
BLACKLIST_FILE = 'blacklist.json'
RESUME_FILE = 'master.txt' # UPDATED
PROMPTS_FILE = 'user_prompts.json'
PROVIDER_FILE = 'provider_config.json'
PEACOCK_URL = os.getenv("PEACOCK_URL", "http://localhost:3099")
SESSION_STATS = {"scraped":0, "approved":0, "denied":0, "sent_to_groq":0}

# --- HELPERS ---
def get_db():
    conn = sqlite3.connect(DB_FILE)
    conn.row_factory = sqlite3.Row
    return conn

def get_provider_config():
    """Return the effective LLM routing config.

    TurnKey is the live path: it resolves its engine from the profile's
    pipeline.engineUrl and authenticates with ENGINE_KEY. The FreeLLM endpoint
    below is only the raw-HTTP fallback used when the TurnKey SDK raises.
    """
    cfg = {
        "url": os.getenv("ENGINE_URL") or "http://engine.save-aichats.com:3099",
        "api_key": "TurnKey (ENGINE_KEY in .env)" if os.getenv("ENGINE_KEY") else "",
        "model": os.getenv("FREELLM_MODEL", "auto"),
    }
    file_cfg = load_json(PROVIDER_FILE, {})
    # Only let the file override a field when it is explicitly set and not the
    # stale localhost fallback that predates the TurnKey wiring.
    for k in cfg:
        v = file_cfg.get(k)
        if v and not (k == "url" and "localhost:3001" in str(v)):
            cfg[k] = v
    return cfg

def save_provider_config(cfg: dict):
    save_json(PROVIDER_FILE, cfg)

def load_json(filename, default=None):
    if default is None: default = {}
    if not os.path.exists(filename): return default
    try:
        with open(filename, 'r') as f: return json.load(f)
    except: return default

def save_json(filename, data):
    with open(filename, 'w') as f: json.dump(data, f, indent=2)

def update_history(key, amount=1):
    if key in SESSION_STATS: SESSION_STATS[key] += amount
    h = load_json(HISTORY_FILE, {"all_time":{}})
    if "all_time" not in h: h["all_time"] = {}
    if key not in h["all_time"]: h["all_time"][key] = 0
    h["all_time"][key] += amount
    save_json(HISTORY_FILE, h)

def sanitize_filename(text):
    return "".join(c for c in text if c.isalnum() or c in " -_").strip()[:50]

def get_target_dir(job_id, title, company):
    safe_title = sanitize_filename(title)
    safe_company = sanitize_filename(company)
    path = f"targets/{safe_title}_{safe_company}_{job_id}"
    if not os.path.exists(path): os.makedirs(path)
    return path

def extract_json(text):
    """
    Strips markdown noise and extracts the JSON block,
    handling various LLM output formats.
    """
    cleaned_text = text.strip()

    # Strategy 1: Look for ```json ... ``` or just ``` ... ``` blocks
    match = re.search(r'```(?:json)?\s*(\{.*?\})\s*```', cleaned_text, re.DOTALL)
    if match:
        try:
            return json.loads(match.group(1))
        except json.JSONDecodeError as e:
            print(f"[!] JSON Extraction Failed (Strategy 1 - Markdown block): {e}")
            pass # Fall through to other strategies

    # Strategy 2: Find the first { and last } that form a valid JSON object
    # This handles cases where JSON is embedded without markdown blocks
    try:
        json_start = cleaned_text.find('{')
        json_end = cleaned_text.rfind('}')
        if json_start != -1 and json_end != -1 and json_end > json_start:
            potential_json = cleaned_text[json_start : json_end + 1]
            return json.loads(potential_json)
        # If no valid {} block is found, or it's malformed, try direct parse
    except json.JSONDecodeError as e:
        print(f"[!] JSON Extraction Failed (Strategy 2 - Loose object): {e}")
        pass # Fall through to other strategies

    # Strategy 3: Attempt to parse the entire text directly as JSON
    # This catches cases where the LLM outputs pure JSON with no wrapping
    try:
        return json.loads(cleaned_text)
    except json.JSONDecodeError as e:
        print(f"[!] JSON Extraction Failed (Strategy 3 - Direct parse): {e}")
        pass # Fall through, indicating failure

    print(f"[!] All JSON extraction strategies failed.")
    return None

# --- API ROUTES ---
@app.route('/api/status')
def status():
    h = load_json(HISTORY_FILE, {"all_time":{}})
    return jsonify({"session": SESSION_STATS, "all_time": h.get("all_time", {})})

def _list_resume_files():
    files = []
    if os.path.isdir("resumes"):
        files.extend(glob.glob("resumes/*.txt"))
    files.extend(glob.glob("master*.txt"))
    return sorted(set(files))


@app.route('/api/resumes')
def list_resumes():
    return jsonify(_list_resume_files())


@app.route('/api/profiles')
def list_profiles():
    """Resume profiles with a friendly display label.

    Label rule: prefer an explicit name line from the resume text; fall back
    to the filename. A 'jr' variant is labelled "Matt Jr", the primary "Matt".
    """
    out = []
    for path in _list_resume_files():
        label = os.path.basename(path).rsplit(".", 1)[0]
        try:
            with open(path, "r", encoding="utf-8", errors="ignore") as fh:
                head = [ln.strip() for ln in fh.read(400).splitlines() if ln.strip()]
            for ln in head[:4]:
                cand = ln.lstrip("#*_ ").strip()
                # Skip decorative/all-caps banner lines like "THE TREVINO DOCTRINE"
                if (cand and "@" not in cand and not any(c.isdigit() for c in cand)
                        and 2 <= len(cand.split()) <= 4
                        and not re.search(r"(?i)resume|doctrine|manifest|profile|summary", cand)):
                    label = cand.title() if cand.isupper() else cand
                    break
        except Exception:
            pass

        if label.lower() in ("master", "master-resume"):
            label = "Matthew Trevino"

        lower = path.lower()
        if "jr" in lower and "jr" not in label.lower():
            label = "Matthew Trevino Jr."
        if "jr" in lower:
            short = "Matt Jr"
        elif lower.endswith("master.txt"):
            short = "Matt"
        else:
            short = label.split()[0] if label else "Profile"

        out.append({"path": path, "label": label, "short": short})
    return jsonify(out)


@app.route('/api/cities')
def list_cities():
    """Distinct city + job count for the current status filter (feed organizer)."""
    status_filter = request.args.get('status', 'NEW')
    conn = get_db()
    where = ""
    if status_filter == 'NEW':
        where = "WHERE (status IS NULL OR status='NEW')"
    elif status_filter == 'APPROVED':
        where = "WHERE status IN ('APPROVED','GENERATED','DELIVERED')"
    elif status_filter == 'DENIED':
        where = "WHERE status IN ('DENIED','AUTO_DENIED')"
    elif status_filter == 'DELIVERED':
        where = "WHERE status='DELIVERED'"
    params = []
    src_filter = _source_list_arg()
    if src_filter:
        cond = f"COALESCE(NULLIF(source,''),'unknown') IN ({','.join('?' for _ in src_filter)})"
        where = (where + " AND " + cond) if where else ("WHERE " + cond)
        params = list(src_filter)
    rows = conn.execute(
        f"SELECT COALESCE(NULLIF(TRIM(city),''),'Unknown') AS city, COUNT(*) AS n "
        f"FROM jobs {where} GROUP BY city ORDER BY n DESC", params
    ).fetchall()
    conn.close()
    return jsonify([{"city": r["city"], "count": r["n"]} for r in rows])


@app.route('/api/upload_resume', methods=['POST'])
def upload_resume():
    """Accept a pasted resume text or uploaded file and save it to resumes/."""
    try:
        os.makedirs("resumes", exist_ok=True)
        name = request.form.get("name", "master.txt").strip()
        if not name.endswith(".txt"):
            name += ".txt"
        name = "".join(c for c in name if c.isalnum() or c in " ._-").strip()
        if not name or name == ".txt":
            name = "master.txt"
        path = os.path.join("resumes", name)

        text = None
        if "file" in request.files:
            file = request.files["file"]
            if file.filename:
                text = file.read().decode("utf-8", errors="ignore")
                if not name or name == "master.txt":
                    base = file.filename.rsplit(".", 1)[0]
                    path = os.path.join("resumes", f"{base}.txt")
        if text is None:
            text = request.form.get("text") or request.json.get("text", "")

        if not text or not text.strip():
            return jsonify({"status": "error", "reason": "No resume text provided"}), 400

        with open(path, "w", encoding="utf-8") as f:
            f.write(text)
        return jsonify({"status": "saved", "path": path})
    except Exception as e:
        traceback.print_exc()
        return jsonify({"status": "error", "reason": str(e)}), 500

@app.route('/api/models')
def list_models():
    """Return available model options.

    The real routing happens inside TurnKey: the model deck in
    auto_ats_profiles/auto-ats.json decides which gateway serves each stage.
    These labels are display-only.
    """
    return jsonify([
        {"id": "auto", "note": "TurnKey Deck (auto-rotate)"},
        {"id": "auto:fast", "note": "TurnKey Deck (fast)"},
        {"id": "moonshotai/kimi-k2-instruct", "note": "Kimi K2"},
        {"id": "llama-3.3-70b-versatile", "note": "Llama 3.3 70B"},
        {"id": "qwen/qwen3-32b", "note": "Qwen3 32B"},
    ])

def _source_list_arg():
    """?source=indeed or ?source=indeed,honest -> ['indeed','honest'] ('' / 'all' -> [])."""
    raw = (request.args.get('source') or '').strip().lower()
    if not raw or raw == 'all':
        return []
    return [_sources.slugify_source(x) for x in raw.split(',') if x.strip()]


def _job_source(row):
    keys = row.keys()
    s = row['source'] if 'source' in keys else None
    return s or 'unknown'


@app.route('/api/jobs')
def jobs():
    status_filter = request.args.get('status', 'NEW')
    view_mode = request.args.get('view_mode', 'pending') # 'pending' or 'generated' for GENERATION tab
    city_filter = (request.args.get('city') or '').strip()
    sort_by = (request.args.get('sort') or '').strip().lower()
    conn = get_db()
    _ensure_generated_at_column(conn)
    try:
        _sources.backfill_sources(conn)  # no-op unless some job has no source yet
    except Exception:
        pass
    query = "SELECT * FROM jobs WHERE 1=1"

    if status_filter == 'NEW':
        query += " AND (status IS NULL OR status = 'NEW')"
    elif status_filter == 'APPROVED': # For Refinery Tab
        query += " AND (status = 'APPROVED' OR status = 'GENERATED' OR status = 'DELIVERED')"
    elif status_filter == 'DENIED':
        query += " AND (status = 'DENIED' OR status = 'AUTO_DENIED')"
    elif status_filter == 'DELIVERED':
        query += " AND status = 'DELIVERED'"
    elif status_filter == 'GENERATION': # Special handling for Generation tab with view_mode
        if view_mode == 'pending':
            query += " AND status = 'APPROVED'" # Show approved jobs awaiting generation
        elif view_mode == 'generated':
            query += " AND status = 'DELIVERED'" # Show delivered/generated jobs
        else:
            return jsonify([]), 400 # Bad request for unknown view_mode
    elif status_filter == 'BONEYARD':
        query += " AND status = 'BONEYARD'"

    params = []
    if city_filter:
        query += " AND city = ?"
        params.append(city_filter)
    src_filter = _source_list_arg()
    if src_filter:
        query += f" AND COALESCE(NULLIF(source,''),'unknown') IN ({','.join('?' for _ in src_filter)})"
        params.extend(src_filter)

    if sort_by == 'city':
        query += " ORDER BY city ASC, score DESC"
    elif status_filter == 'GENERATION' and view_mode == 'generated':
        query += " ORDER BY date_posted DESC" # Newest on top for generated view
    else:
        query += " ORDER BY score DESC, date_posted ASC" # Default order for others

    try:
        rows = conn.execute(query, params).fetchall()
        out = []
        for r in rows:
            t_dir = get_target_dir(r['id'], r['title'], r['company'])
            safe_title = sanitize_filename(r['title'])
            safe_company = sanitize_filename(r['company'])
            dir_name = f"{safe_title}_{safe_company}_{r['id']}"
            pdf_web_path = f"/done/{dir_name}/resume.pdf"

            has_ai = os.path.exists(os.path.join(t_dir, "resume.json"))
            has_pdf = os.path.exists(os.path.join(t_dir, "resume.pdf"))

            # Only include in DELIVERED if it actually has AI/PDF, regardless of DB status for robustness
            if status_filter == 'DELIVERED' and not (has_ai or has_pdf):
                continue
            # For GENERATION tab, 'pending' view should only show APPROVED jobs
            if status_filter == 'GENERATION' and view_mode == 'pending' and r['status'] != 'APPROVED':
                continue
            # For GENERATION tab, 'generated' view should only show DELIVERED jobs
            if status_filter == 'GENERATION' and view_mode == 'generated' and r['status'] != 'DELIVERED':
                continue

            raw_data = json.loads(r['raw_json'])
            job_url = raw_data.get('url') or raw_data.get('link') or raw_data.get('jobUrl') or '#'

            extra = {}
            if r['status'] == 'DELIVERED':
                gen = r['generated_at'] if 'generated_at' in r.keys() else None
                meta, meta_dir = _read_run_meta(r['id'], r['title'], r['company'])
                if not gen and meta:
                    gen = meta.get('generated_at')
                if not gen:
                    gen = _newest_mtime_iso(meta_dir)
                extra = {"generated_at": gen,
                         "model_calls": (meta or {}).get('model_calls'),
                         "total_tokens": (meta or {}).get('total_tokens'),
                         "models_used": (meta or {}).get('models_used')}
            out.append({
                **extra,
                "id": r['id'], "title": r['title'], "company": r['company'],
                "city": r['city'], "pay": r['pay_fmt'], "freshness": r['date_posted'],
                "score": r['score'], "status": r['status'],
                "has_ai": has_ai, "has_pdf": has_pdf,
                "pdf_link": pdf_web_path if has_pdf else None,
                "job_url": job_url,
                "safe_title": safe_title,
                "source_file": (r['source_file'] if 'source_file' in r.keys() else None) or 'legacy',
                "source": _job_source(r),
                "source_name": _sources.source_meta(_job_source(r))["name"],
                "source_color": _sources.source_meta(_job_source(r))["color"],
                "imported_at": r['imported_at'] if 'imported_at' in r.keys() else None
            })
        return jsonify(out)
    except Exception as e:
        traceback.print_exc()
        return jsonify([])
    finally: conn.close()

@app.route('/api/get_job_details')
def job_details():
    id = request.args.get('id')
    conn = get_db()
    row = conn.execute("SELECT raw_json FROM jobs WHERE id=?", (id,)).fetchone()
    conn.close()
    if not row: return jsonify({"description":"Not Found", "skills":[]})

    data = json.loads(row['raw_json'])
    desc = data.get('description', {}).get('html') or data.get('description', {}).get('text') or "No Desc"
    url = data.get('url') or data.get('link') or data.get('jobUrl') or '#'

    tags_db = load_json(TAGS_FILE, {"qualifications": [], "skills": [], "benefits": [], "ignored": [], "denied": []})
    category_map = {}
    for cat, items in tags_db.items():
        for item in items: category_map[item.lower()] = cat
    job_skills = []
    for k, v in data.get('attributes', {}).items():
        cat = category_map.get(v.lower(), "new")
        job_skills.append({"name": v, "category": cat})

    return jsonify({"description": desc, "skills": job_skills, "url": url})

@app.route('/api/harvest_tag', methods=['POST'])
def harvest_tag():
    tag = request.json.get('tag')
    category = request.json.get('category', 'skills')
    tags_db = load_json(TAGS_FILE, {"qualifications": [], "skills": [], "benefits": [], "ignored": [], "denied": []})
    for cat in tags_db:
        if tag in tags_db[cat]: tags_db[cat].remove(tag)
    if tag not in tags_db[category]:
        tags_db[category].append(tag)
        save_json(TAGS_FILE, tags_db)
    return jsonify({"status": "harvested"})

@app.route('/api/open_folder', methods=['POST'])
def open_folder():
    id = request.json.get('id')
    conn = get_db()
    row = conn.execute("SELECT title, company FROM jobs WHERE id=?", (id,)).fetchone()
    conn.close()
    if row:
        t_dir = get_target_dir(id, row['title'], row['company'])
        subprocess.Popen(['xdg-open', t_dir])
        return jsonify({"status": "opened"})
    return jsonify({"status": "error"})

@app.route('/api/approve', methods=['POST'])
def approve():
    conn = get_db()
    conn.execute("UPDATE jobs SET status='APPROVED' WHERE id=?", (request.json['id'],))
    conn.commit()
    conn.close()
    update_history('approved')
    return jsonify({"status":"approved"})

@app.route('/api/deny', methods=['POST'])
def deny():
    conn = get_db()
    conn.execute("UPDATE jobs SET status='DENIED' WHERE id=?", (request.json['id'],))
    conn.commit()
    conn.close()
    update_history('denied')
    return jsonify({"status":"denied"})


@app.route('/api/deny_batch', methods=['POST'])
def deny_batch():
    """Deny multiple jobs at once.

    Body:
      {"ids": [...]}           → deny exactly these ids
      {"all": true, "city": ""} → deny every job in the current feed filter
    """
    body = request.json or {}
    ids = body.get("ids") or []
    deny_all = bool(body.get("all"))
    city = (body.get("city") or "").strip()
    source = _sources.slugify_source(body.get("source")) if body.get("source") not in (None, "", "all") else ""

    conn = get_db()
    try:
        if deny_all:
            query = "UPDATE jobs SET status='DENIED' WHERE (status IS NULL OR status='NEW')"
            params = []
            if city:
                query += " AND city = ?"
                params.append(city)
            if source:
                query += " AND COALESCE(NULLIF(source,''),'unknown') = ?"
                params.append(source)
            cur = conn.execute(query, params)
        elif ids:
            placeholders = ",".join("?" for _ in ids)
            cur = conn.execute(
                f"UPDATE jobs SET status='DENIED' WHERE id IN ({placeholders})", ids
            )
        else:
            conn.close()
            return jsonify({"status": "error", "reason": "Provide ids or set all=true"}), 400
        count = cur.rowcount
        conn.commit()
    finally:
        conn.close()

    update_history('denied', max(count, 1))
    return jsonify({"status": "denied", "count": count})

@app.route('/api/restore', methods=['POST'])
def restore():
    conn = get_db()
    conn.execute("UPDATE jobs SET status='NEW' WHERE id=?", (request.json['id'],))
    conn.commit()
    conn.close()
    return jsonify({"status":"restored"})

@app.route('/api/boneyard', methods=['POST'])
def boneyard():
    conn = get_db()
    conn.execute("UPDATE jobs SET status='BONEYARD' WHERE id=?", (request.json['id'],))
    conn.commit()
    conn.close()
    return jsonify({"status":"boneyard"})

@app.route('/api/blacklist', methods=['POST'])
def blacklist():
    term = request.json.get('term', '').lower()
    bl = load_json(BLACKLIST_FILE, [])
    if term not in bl:
        bl.append(term)
        save_json(BLACKLIST_FILE, bl)
    conn = get_db()
    conn.execute(f"UPDATE jobs SET status='AUTO_DENIED' WHERE (lower(title) LIKE ? OR lower(company) LIKE ?) AND status != 'APPROVED'", (f'%{term}%', f'%{term}%'))
    conn.commit()
    conn.close()
    return jsonify({"status": "blacklisted"})

@app.route('/api/get_artifact', methods=['POST'])
def get_artifact():
    id = request.json.get('id')
    save_content = request.json.get('save_content')
    conn = get_db()
    row = conn.execute("SELECT title, company FROM jobs WHERE id=?", (id,)).fetchone()
    conn.close()
    t_dir = get_target_dir(id, row['title'], row['company'])
    json_path = os.path.join(t_dir, "resume.json")
    if save_content:
        with open(json_path, 'w') as f: f.write(save_content)
        return jsonify({"status": "saved"})
    if os.path.exists(json_path):
        with open(json_path, 'r') as f: return jsonify({"content": f.read()})
    return jsonify({"content": "No Artifact"})

@app.route('/api/scrapes', methods=['GET'])
def list_scrapes():
    """List scraped job dataset files with record counts so the UI can let
    the user pick WHICH files to sync instead of importing everything.

    Scans the project root, indeed-scrapes/ and scrapes/<source>/ (recursive).
    Only returns files that actually look like job datasets.
    """
    exclude_names = {
        HISTORY_FILE, TAGS_FILE, BLACKLIST_FILE, "package.json",
        "tsconfig.json", PROMPTS_FILE, "master_resume.json",
        "resume-strike-team.json", "ai-engine-models.json",
        "provider_config.json",
    }
    candidates = []
    candidates.extend(glob.glob("*.json"))
    candidates.extend(glob.glob("indeed-scrapes/*.json"))
    candidates.extend(glob.glob("scrapes/*.json"))
    # scrapes/<source>/*.json — the sub-folder name is the job source (any folder name works)
    candidates.extend(glob.glob(os.path.join("scrapes", "**", "*.json"), recursive=True))

    out = []
    seen = set()
    for f in sorted(set(candidates)):
        base = os.path.basename(f)
        if base in exclude_names or "input_json" in f:
            continue
        if f in seen:
            continue
        seen.add(f)
        try:
            with open(f, "r", encoding="utf-8") as fh:
                content = json.load(fh)
            if isinstance(content, list):
                records = content
            elif isinstance(content, dict):
                records = content.get("jobs") or content.get("items") or content.get("data") or []
            else:
                continue
            if not isinstance(records, list) or not records:
                continue
            # Heuristic: a job dataset has dicts carrying a title
            sample = records[0]
            if not isinstance(sample, dict):
                continue
            if not (sample.get("title") or sample.get("jobTitle") or sample.get("positionName")):
                continue
            out.append({
                "path": f,
                "name": base,
                "count": len(records),
                "size_kb": round(os.path.getsize(f) / 1024, 1),
                "source": _sources.source_from_path(f),
            })
        except Exception:
            continue
    return jsonify(out)

@app.route('/api/migrate', methods=['POST'])
def run_migration():
    files = request.json.get('files', [])
    try:
        stats = migration_engine.process_files(files)
        SESSION_STATS['scraped'] += stats["new"]
        update_history('scraped', stats["new"])
        return jsonify({"status": "success", "stats": stats})
    except Exception as e:
        traceback.print_exc()
        return jsonify({"error": str(e)}), 500


@app.route('/api/add_job', methods=['POST'])
def api_add_job():
    """Add a single job manually from Indeed or any source."""
    try:
        data = request.json
        result = add_job(data)
        if result["status"] == "added":
            SESSION_STATS['scraped'] += 1
            update_history('scraped')
        return jsonify(result)
    except Exception as e:
        traceback.print_exc()
        return jsonify({"status": "error", "reason": str(e)}), 500


@app.route('/api/import_jobs', methods=['POST'])
def api_import_jobs():
    """Bulk import jobs from any JSON array (Apify, LinkedIn, manual list, etc.)."""
    try:
        payload = request.json
        records = payload if isinstance(payload, list) else payload.get('jobs', [])
        stats = import_jobs(records)
        SESSION_STATS['scraped'] += stats["added"]
        update_history('scraped', stats["added"])
        return jsonify({"status": "success", "stats": stats})
    except Exception as e:
        traceback.print_exc()
        return jsonify({"status": "error", "reason": str(e)}), 500


def _extract_indeed_job(html: str, url: str, key: str) -> dict:
    """Parse Indeed job-detail HTML into a canonical job record."""
    from bs4 import BeautifulSoup
    soup = BeautifulSoup(html, 'html.parser')

    # Title
    title_el = (
        soup.find(attrs={"data-testid": "jobsearch-JobInfoHeader-title"})
        or soup.find(class_="jobsearch-JobInfoHeader-title")
        or soup.find('h1')
    )
    title = title_el.get_text(strip=True) if title_el else "Unknown"

    # Company — usually in a link or div near the title
    company = "Unknown"
    company_el = soup.find(attrs={"data-testid": "jobsearch-JobInfoHeader-companyName"}) \
        or soup.find(class_="jobsearch-JobInfoHeader-companyName") \
        or soup.find('a', href=re.compile(r'/cmp/'))
    if company_el:
        company = company_el.get_text(strip=True)
    else:
        # Try the subtitle line
        sub = soup.find(class_="jobsearch-JobInfoHeader-subtitle")
        if sub:
            parts = [p.get_text(strip=True) for p in sub.find_all(class_="css-")]
            if parts:
                company = parts[0]

    # Location
    location = ""
    loc_el = soup.find(attrs={"data-testid": "jobsearch-JobInfoHeader-location"}) \
        or soup.find(class_="jobsearch-JobInfoHeader-location")
    if loc_el:
        location = loc_el.get_text(strip=True)

    # Description
    desc_el = (
        soup.find(id="jobDescriptionText")
        or soup.find(attrs={"data-testid": "text-job-description"})
        or soup.find(class_="jobsearch-JobComponent-description")
    )
    description = desc_el.get_text(separator="\n", strip=True) if desc_el else ""

    # Salary — look for common salary text in the header or description
    salary_min = 0
    salary_text = ""
    for el in soup.find_all(string=re.compile(r'\$\d[\d,]*\s*(?:-\s*\$?\d[\d,]*)?\s*(?:a year|per year|yearly|/year|yr|annual|hour|hr)', re.I)):
        salary_text = el.strip()
        break
    if not salary_text:
        for el in soup.find_all(string=re.compile(r'\$\d[\d,]*', re.I)):
            salary_text = el.strip()
            break
    m = re.search(r'\$?([\d,]+(?:\.\d+)?)\s*(?:-\s*\$?([\d,]+(?:\.\d+)?))?\s*(a year|per year|yearly|/year|yr|annual|hour|hr)', salary_text, re.I)
    if m:
        low = float(m.group(1).replace(',', ''))
        unit = m.group(3).lower()
        if unit.startswith('hour'):
            salary_min = int(low * 2080)
        else:
            salary_min = int(low)

    return {
        "key": key,
        "title": title,
        "employer": {"name": company},
        "location": {"city": location},
        "description": {"text": description, "html": str(desc_el) if desc_el else ""},
        "url": url,
        "datePublished": datetime.now().isoformat(),
        "baseSalary": {"min": salary_min, "unitOfWork": "YEAR"} if salary_min else {},
    }


@app.route('/api/tm-save', methods=['POST'])
def tm_save():
    """Receive raw HTML job captures from the Indeed browser userscript."""
    try:
        payload = request.json
        records = payload if isinstance(payload, list) else [payload]
        imported = 0
        errors = []
        for rec in records:
            try:
                html = rec.get("html", "")
                url = rec.get("url", "")
                key = rec.get("key") or rec.get("id") or f"tm_{int(datetime.now().timestamp() * 1000)}"
                source = rec.get("source", "unknown")
                if source.lower() == "indeed" or "indeed.com" in url:
                    normalized = _extract_indeed_job(html, url, key)
                else:
                    # Generic fallback: try to find any text block and h1
                    from bs4 import BeautifulSoup
                    soup = BeautifulSoup(html, 'html.parser')
                    desc = soup.get_text(separator="\n", strip=True)[:8000]
                    normalized = {
                        "key": key,
                        "title": (soup.find('h1') or soup.find('title') or {}).get_text(strip=True) if (soup.find('h1') or soup.find('title')) else "Unknown",
                        "employer": {"name": "Unknown"},
                        "location": {"city": ""},
                        "description": {"text": desc, "html": html},
                        "url": url,
                        "datePublished": datetime.now().isoformat(),
                    }
                if source and source.lower() != "unknown":
                    normalized["source"] = source
                elif "indeed.com" in url:
                    normalized["source"] = "indeed"
                result = add_job(normalized)
                if result["status"] == "added":
                    imported += 1
            except Exception as e:
                traceback.print_exc()
                errors.append(str(e))
        return jsonify({"status": "saved", "imported": imported, "errors": errors})
    except Exception as e:
        traceback.print_exc()
        return jsonify({"status": "error", "reason": str(e)}), 500


@app.route('/api/provider', methods=['GET', 'POST'])
def provider_config():
    """Read or write the LLM provider configuration."""
    try:
        if request.method == 'GET':
            cfg = get_provider_config()
            # Return masked key to avoid leaking it over the wire unnecessarily
            masked = cfg.copy()
            if masked.get("api_key"):
                key = masked["api_key"]
                masked["api_key"] = key[:4] + "*" * (len(key) - 8) + key[-4:] if len(key) > 8 else "*" * len(key)
            return jsonify(masked)

        data = request.json
        cfg = {
            "url": data.get("url", "").strip(),
            "api_key": data.get("api_key", "").strip(),
            "model": data.get("model", "").strip(),
        }
        # Merge with existing so a masked value doesn't overwrite the real key
        existing = get_provider_config()
        if cfg["api_key"].startswith("****") or cfg["api_key"].count("*") > len(cfg["api_key"]) // 2:
            cfg["api_key"] = existing.get("api_key", "")
        for k in list(cfg):
            if not cfg[k]:
                cfg[k] = existing.get(k, "")
        save_provider_config(cfg)
        return jsonify({"status": "saved"})
    except Exception as e:
        traceback.print_exc()
        return jsonify({"status": "error", "reason": str(e)}), 500

@app.route('/api/generate_pdf', methods=['POST'])
def trigger_pdf():
    try:
        job_id = request.json['id']
        result = pdf_engine.generate_pdf(job_id)
        return jsonify(result)
    except Exception as e:
        return jsonify({"status": "error", "message": str(e)})

@app.route('/api/prompts', methods=['GET', 'POST'])
def manage_prompts():
    if request.method == 'POST':
        name, content = request.json.get('name'), request.json.get('content')
        data = load_json(PROMPTS_FILE)
        data[name] = content
        save_json(PROMPTS_FILE, data)
        return jsonify({"status": "saved"})
    return jsonify(list(load_json(PROMPTS_FILE).keys()))

@app.route('/api/get_prompt_content', methods=['POST'])
def get_prompt_content():
    name = request.json.get('name')
    if name == 'DEFAULT':
        return jsonify({"content": "SYSTEM IDENTITY:\nYou are Parker Lewis..."})
    return jsonify({"content": load_json(PROMPTS_FILE).get(name, "")})

@app.route('/api/scores', methods=['GET'])
def get_scores():
    """Return baseline and final ATS scores for a job target."""
    job_id = request.args.get('id')
    if not job_id:
        return jsonify({"error": "Missing id"}), 400

    conn = get_db()
    row = conn.execute("SELECT title, company FROM jobs WHERE id=?", (job_id,)).fetchone()
    conn.close()
    if not row:
        return jsonify({"error": "Job not found"}), 404

    t_dir = get_target_dir(job_id, row['title'], row['company'])
    result = {"baseline": None, "final": None}

    baseline_path = os.path.join(t_dir, "baseline_score.json")
    if os.path.exists(baseline_path):
        with open(baseline_path, 'r', encoding='utf-8') as f:
            result["baseline"] = json.load(f)

    final_path = os.path.join(t_dir, "final_score.json")
    if os.path.exists(final_path):
        with open(final_path, 'r', encoding='utf-8') as f:
            result["final"] = json.load(f)

    return jsonify(result)

def _ensure_generated_at_column(conn):
    """Idempotent: add jobs.generated_at if it is missing."""
    cols = [r[1] for r in conn.execute("PRAGMA table_info(jobs)").fetchall()]
    if 'generated_at' not in cols:
        conn.execute("ALTER TABLE jobs ADD COLUMN generated_at TEXT")
        conn.commit()


def _resume_is_empty(r):
    if not isinstance(r, dict):
        return True
    return not (str(r.get('name') or '').strip() or r.get('experience') or r.get('skills'))


def _newest_mtime_iso(t_dir):
    try:
        times = [os.path.getmtime(os.path.join(t_dir, f)) for f in os.listdir(t_dir)]
    except OSError:
        return None
    if not times:
        return None
    return datetime.fromtimestamp(max(times)).isoformat(timespec='seconds')


def _read_run_meta(job_id, title, company):
    """run_meta.json from the job's target dir (title-based, or the older job_<id> dir)."""
    for t_dir in (get_target_dir(job_id, title, company), f"targets/job_{job_id}_{job_id}"):
        mp = os.path.join(t_dir, "run_meta.json")
        if os.path.exists(mp):
            try:
                with open(mp, encoding='utf-8') as f:
                    return json.load(f), t_dir
            except Exception:
                pass
    return None, get_target_dir(job_id, title, company)


def _process_one_job(job_id, model=None, temp=0.3, resume_file=None, force=False):
    """Generate one tailored resume through the per-job Soma DB + tool-call pipeline."""
    job_id = str(job_id)
    conn = get_db()
    row = conn.execute("SELECT raw_json, title, company FROM jobs WHERE id=?", (job_id,)).fetchone()
    conn.close()
    if not row:
        return {"status": "error", "error": "job not found"}
    try:
        jd_text = (json.loads(row['raw_json']).get('description') or {}).get('text', '') or ""
    except Exception:
        jd_text = row['raw_json'] or ""

    master_path = resume_file if resume_file and os.path.exists(resume_file) else "master.txt"
    if not os.path.exists(master_path):
        return {"status": "error", "error": f"master resume not found: {master_path}"}

    # Same directory the Vault and /api/jobs look in.
    target_dir = get_target_dir(job_id, row['title'], row['company'])
    os.makedirs(target_dir, exist_ok=True)
    jd_path = os.path.join(target_dir, "jd.txt")
    with open(jd_path, "w", encoding='utf-8') as f:
        f.write(jd_text)

    cmd = [sys.executable, "soma_db_runner.py",
           "--job-id", job_id, "--title", row['title'] or job_id, "--company", row['company'] or "Unknown",
           "--master", master_path, "--jd", jd_path, "--out", target_dir]
    try:
        import job_trace
        job_trace.reset(job_id)
    except Exception:
        pass
    proc = subprocess.run(cmd, capture_output=True, text=True, cwd=_PROJECT_ROOT)
    meta_path = os.path.join(target_dir, "run_meta.json")
    out_path = os.path.join(target_dir, "soma_output.json")
    if proc.returncode != 0 or not os.path.exists(meta_path) or not os.path.exists(out_path):
        _trace_server_error(job_id, "db pipeline failed: " + (proc.stderr or proc.stdout)[-400:])
        return {"status": "error", "error": "db pipeline failed",
                "detail": (proc.stderr or proc.stdout)[-800:]}
    with open(out_path, encoding='utf-8') as f:
        soma_out = json.load(f)
    with open(meta_path, encoding='utf-8') as f:
        meta = json.load(f)
    meta["resume_file"] = master_path
    with open(meta_path, "w", encoding='utf-8') as f:
        json.dump(meta, f, indent=2, ensure_ascii=False)

    if _resume_is_empty(soma_out.get("structured_resume")):
        return {"status": "error", "error": "empty resume output", "target_dir": target_dir,
                "run_meta": meta}

    generated_at = meta.get("generated_at") or datetime.now().isoformat(timespec='seconds')
    conn = get_db()
    _ensure_generated_at_column(conn)
    conn.execute("UPDATE jobs SET status='DELIVERED', generated_at=? WHERE id=?", (generated_at, job_id))
    conn.commit()
    conn.close()

    return {"status": "success", "target_dir": target_dir,
            "baseline_score": meta.get("baseline_score"), "final_score": meta.get("final_score"),
            "improvement": meta.get("improvement"), "generated_at": generated_at,
            "db_path": meta.get("db_path"), "model_calls": meta.get("model_calls"),
            "total_tokens": meta.get("total_tokens"), "soma_output": soma_out}


@app.route('/api/process_job', methods=['POST'])
def process_job():
    """Run the soma machine-talk chain for a job and return scores."""
    body = request.json or {}
    res = _process_one_job(
        job_id=body.get('id'), model=body.get('model'),
        temp=body.get('temp', 0.3), resume_file=body.get('resume_file'),
        force=body.get('force', False))
    if res.get("status") == "success":
        update_history('sent_to_groq')
    return jsonify(res)


# ── Batch processing with live progress ────────────────────────────────────
BATCH_STATE = {
    "running": False,
    "total": 0,
    "done": 0,
    "failed": 0,
    "current": "",
    "current_id": "",
    "started_at": None,
    "finished_at": None,
    "results": [],
    "cancel": False,
}


@app.route('/api/batch_status')
def batch_status():
    """Poll endpoint for the Process All progress HUD."""
    return jsonify(BATCH_STATE)


@app.route('/api/batch_cancel', methods=['POST'])
def batch_cancel():
    BATCH_STATE["cancel"] = True
    return jsonify({"status": "cancelling"})


def _run_batch(job_ids, model, temp, resume_file, prompt_override, force):
    """Worker thread: run execute_strike for each id, updating BATCH_STATE."""
    BATCH_STATE.update({
        "running": True, "total": len(job_ids), "done": 0, "failed": 0,
        "current": "", "current_id": "", "results": [], "cancel": False,
        "started_at": datetime.now().isoformat(), "finished_at": None,
    })
    for jid in job_ids:
        if BATCH_STATE["cancel"]:
            break
        conn = get_db()
        row = conn.execute("SELECT title, company FROM jobs WHERE id=?", (str(jid),)).fetchone()
        conn.close()
        label = f"{row['title']} — {row['company']}" if row else str(jid)
        BATCH_STATE["current"] = label
        BATCH_STATE["current_id"] = jid
        try:
            res = _process_one_job(jid, model=model, temp=temp,
                                   resume_file=resume_file, force=force)
            ok = res.get("status") == "success"
            score = res.get("final_score")
            BATCH_STATE["results"].append({
                "id": jid, "label": label, "status": "ok" if ok else "failed",
                "score": score, "error": res.get("error"),
            })
            if not ok:
                BATCH_STATE["failed"] += 1
            else:
                update_history('sent_to_groq')
        except Exception as e:
            traceback.print_exc()
            BATCH_STATE["failed"] += 1
            BATCH_STATE["results"].append({
                "id": jid, "label": label, "status": "failed", "error": str(e),
            })
        BATCH_STATE["done"] += 1
    BATCH_STATE["running"] = False
    BATCH_STATE["current"] = ""
    BATCH_STATE["current_id"] = ""
    BATCH_STATE["finished_at"] = datetime.now().isoformat()


@app.route('/api/process_batch', methods=['POST'])
def process_batch():
    """Start a background batch. Returns immediately; poll /api/batch_status."""
    if BATCH_STATE["running"]:
        return jsonify({"status": "error", "reason": "A batch is already running"}), 409
    body = request.json or {}
    ids = body.get("ids") or []
    if not isinstance(ids, list) or not ids:
        return jsonify({"status": "error", "reason": "No job ids provided"}), 400
    t = threading.Thread(
        target=_run_batch,
        args=(ids, body.get("model"), body.get("temp", 0.3),
              body.get("resume_file"), body.get("prompt_override"),
              body.get("force", False)),
        daemon=True,
    )
    t.start()
    return jsonify({"status": "started", "total": len(ids)})


# -- Turn Key profile selection (which profile JSON gets loaded; nothing else) --
import turnkey_profile_select as _tkps


@app.route('/api/turnkey_profiles')
def turnkey_profiles():
    sel = _tkps.resolve_profile(None)
    return jsonify({
        "profiles": _tkps.list_profiles(),
        "selected": os.path.basename(sel) if sel else None,
        "source": _tkps.selection_source(),
        "env_override": bool(os.environ.get(_tkps.ENV_VAR)),
        "dir": str(_tkps.PROFILES_DIR),
    })


@app.route('/api/turnkey_profile', methods=['GET', 'POST'])
def turnkey_profile():
    if request.method == 'POST':
        body = request.get_json(silent=True) or {}
        try:
            target = _tkps.save_selection(body.get('file') or request.form.get('file', ''))
        except ValueError as e:
            return jsonify({"status": "error", "reason": str(e)}), 400
        return jsonify({"status": "saved", "selected": target.name,
                        "env_override": bool(os.environ.get(_tkps.ENV_VAR))})
    sel = _tkps.resolve_profile(None)
    return jsonify({"selected": os.path.basename(sel) if sel else None,
                    "path": sel, "source": _tkps.selection_source()})


# ── Live progress + raw call logs (read-only) ───────────────────────────────
import time as _time
import job_trace as _jt


def _trace_server_error(job_id, message):
    jid = _jt.safe_job_id(job_id)
    if not jid:
        return
    _jt.set_job(jid)
    _jt.event("error", message=str(message)[:500], source="server")
    _jt.event("finished", status="error")


def _job_title(job_id):
    try:
        conn = get_db()
        row = conn.execute("SELECT title, company FROM jobs WHERE id=?", (str(job_id),)).fetchone()
        conn.close()
        if row:
            return row["title"] or "", row["company"] or ""
    except Exception:
        pass
    return "", ""


def _find_run_meta(job_id):
    for d in glob.glob(os.path.join(_PROJECT_ROOT, "targets", "*")):
        if os.path.basename(d).endswith("_" + str(job_id)):
            mp = os.path.join(d, "run_meta.json")
            if os.path.exists(mp):
                try:
                    with open(mp, encoding="utf-8") as f:
                        return json.load(f)
                except Exception:
                    return None
    return None


def _ledger_stage_times(job_id):
    """Fallback for runs before progress.jsonl existed: stage completion times from the DB ledger (UTC)."""
    db = os.path.join(_PROJECT_ROOT, "jobs", str(job_id), "resume.db")
    if not os.path.exists(db):
        return []
    out = []
    try:
        con = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
        rows = con.execute("SELECT ledger_id, from_agent, to_agent, ts FROM pipeline_ledger ORDER BY ledger_id").fetchall()
        con.close()
    except Exception:
        return []
    ats = 0
    from datetime import timezone
    for _lid, frm, to, ts in rows:
        name = to
        if to == "ATS_SCORER":
            ats += 1
            name = "ATS_SCORER:baseline" if ats == 1 else "ATS_SCORER:final"
        if name in ("GENESIS",) or frm == "GENESIS":
            continue
        try:
            t = datetime.strptime(ts, "%Y-%m-%d %H:%M:%S").replace(tzinfo=timezone.utc).timestamp()
        except Exception:
            continue
        out.append({"stage": name, "t": t})
    return out


@app.route('/api/job_progress')
def api_job_progress():
    jid = _jt.safe_job_id(request.args.get("id"))
    if not jid:
        return jsonify({"error": "bad id"}), 400
    events = _jt.read_jsonl(_jt.job_dir(jid) / "progress.jsonl")
    plan = list(_jt.DEFAULT_STAGES)
    stages = {}
    order = []
    calls_sent = calls_returned = 0
    total_tokens = 0
    current_model = None
    last_error = None
    finished = False
    finished_status = None
    start_t = None
    end_t = None
    for e in events:
        t = e.get("t")
        kind = e.get("event")
        if start_t is None and t:
            start_t = t
        if kind == "plan" and isinstance(e.get("stages"), list) and e["stages"]:
            plan = e["stages"]
        elif kind == "stage_start":
            st = e.get("stage")
            if st not in stages:
                order.append(st)
            stages[st] = {"name": st, "status": "running", "started": t}
        elif kind == "stage_done":
            st = e.get("stage")
            d = stages.setdefault(st, {"name": st})
            if st not in order:
                order.append(st)
            d["status"] = "failed" if e.get("status") == "failed" else ("skipped" if e.get("status") == "skipped" else "done")
            d["ended"] = t
            d["seconds"] = round((e.get("ms") or 0) / 1000, 1)
        elif kind == "call_sent":
            calls_sent += 1
        elif kind == "call_done":
            calls_returned += 1
            total_tokens += int(e.get("tokens") or 0)
            if e.get("model"):
                current_model = e.get("model")
        elif kind == "error":
            last_error = e.get("message")
            st = e.get("stage")
            if st and st in stages and stages[st]["status"] == "running":
                stages[st]["status"] = "failed"
                stages[st]["error"] = last_error
        elif kind == "finished":
            finished = True
            finished_status = e.get("status")
            end_t = t
    source = "progress"
    if not events:
        # older run: rebuild from ledger + run_meta
        led = _ledger_stage_times(jid)
        if led:
            source = "ledger"
            prev = None
            for item in led:
                st = item["stage"]
                d = {"name": st, "status": "done", "ended": item["t"]}
                if prev is not None:
                    d["seconds"] = round(item["t"] - prev, 1)
                stages[st] = d
                order.append(st)
                prev = item["t"]
            start_t = led[0]["t"]
            end_t = led[-1]["t"]
            finished = True
        meta = _find_run_meta(jid)
        if meta:
            calls_sent = calls_returned = int(meta.get("model_calls") or 0)
            total_tokens = int(meta.get("total_tokens") or 0)
            mu = meta.get("models_used") or []
            current_model = mu[-1] if mu else None
            finished = True
    stage_list = []
    names = list(plan)
    for st in order:
        if st not in names:
            names.append(st)
    current_stage = None
    for st in names:
        d = stages.get(st, {"name": st, "status": "pending"})
        if d.get("status") == "running":
            current_stage = st
            if d.get("started"):
                d["seconds"] = round(_time.time() - d["started"], 1)
        stage_list.append(d)
    now = _time.time()
    elapsed = None
    if start_t:
        elapsed = round((end_t if (finished and end_t) else now) - start_t, 1)
    if finished and current_stage is None:
        pass
    return jsonify({
        "job_id": jid,
        "current_stage": current_stage,
        "stages": stage_list,
        "calls_sent": calls_sent,
        "calls_returned": calls_returned,
        "current_model": current_model,
        "total_tokens": total_tokens,
        "elapsed_seconds": elapsed,
        "started_at": start_t,
        "last_error": last_error,
        "finished": finished,
        "finished_status": finished_status,
        "source": source,
        "server_time": now,
    })


def _iso_local(t):
    try:
        return datetime.fromtimestamp(float(t)).isoformat(timespec="seconds")
    except Exception:
        return None


@app.route('/api/job_logs')
def api_job_logs():
    jid = _jt.safe_job_id(request.args.get("id"))
    if not jid:
        return jsonify({"error": "bad id"}), 400
    jd = _jt.job_dir(jid)
    progress = _jt.read_jsonl(jd / "progress.jsonl")
    calls = _jt.read_jsonl(jd / "calls.jsonl")
    timeline = []
    for e in progress:
        if e.get("event") in ("queued", "plan", "call_sent", "call_done"):
            continue
        timeline.append({
            "kind": "stage",
            "event": e.get("event"),
            "stage": e.get("stage"),
            "t": e.get("t"),
            "local_time": _iso_local(e.get("t")),
            "status": e.get("status"),
            "ms": e.get("ms"),
            "message": e.get("message"),
        })
    call_items = []
    for c in calls:
        item = dict(c)
        item["kind"] = "call"
        item["local_time"] = _iso_local(c.get("t"))
        call_items.append(item)
    source = "calls.jsonl"
    if not call_items:
        meta = _find_run_meta(jid)
        if meta and meta.get("calls"):
            source = "run_meta.json (older run: no raw response saved)"
            for c in meta["calls"]:
                call_items.append({
                    "kind": "call", "stage": c.get("stage"), "model": c.get("model"),
                    "prompt_tokens": c.get("prompt_tokens"), "completion_tokens": c.get("completion_tokens"),
                    "total_tokens": c.get("total_tokens"), "latency_ms": c.get("latency_ms"),
                    "tool_name": c.get("tool_name"), "tool_call": c.get("tool_call"),
                    "result": "tool_call_ok" if c.get("tool_call") else "no_tool_call",
                })
        if not timeline:
            led = _ledger_stage_times(jid)
            for item in led:
                timeline.append({"kind": "stage", "event": "stage_done", "stage": item["stage"],
                                 "t": item["t"], "local_time": _iso_local(item["t"]), "status": "ok"})
    entries = timeline + call_items
    entries.sort(key=lambda x: (x.get("t") is None, x.get("t") or 0))
    total_tokens = sum(int(c.get("total_tokens") or 0) for c in call_items)
    tokens_in = sum(int(c.get("prompt_tokens") or 0) for c in call_items)
    tokens_out = sum(int(c.get("completion_tokens") or 0) for c in call_items)
    call_ms = sum(int(c.get("latency_ms") or 0) for c in call_items)
    failures = [c for c in call_items if c.get("error") or c.get("result") in ("no_tool_call", "schema_retry")]
    stage_errors = [e for e in timeline if e.get("event") == "error"]
    running = any(e.get("event") == "stage_start" for e in progress) and not any(e.get("event") == "finished" for e in progress)
    ts_all = [x.get("t") for x in entries if x.get("t")]
    wall = round(max(ts_all) - min(ts_all), 1) if len(ts_all) >= 2 else None
    title, company = _job_title(jid)
    return jsonify(_jt.redact({
        "job_id": jid, "title": title, "company": company,
        "entries": entries,
        "summary": {
            "calls": len(call_items),
            "total_tokens": total_tokens,
            "tokens_in": tokens_in,
            "tokens_out": tokens_out,
            "call_seconds": round(call_ms / 1000, 1),
            "wall_seconds": wall,
            "failures": len(failures) + len(stage_errors),
        },
        "running": running,
        "source": source,
    }))


@app.route('/api/log_jobs')
def api_log_jobs():
    ids = set()
    base = os.path.join(_PROJECT_ROOT, "jobs")
    if os.path.isdir(base):
        for name in os.listdir(base):
            d = os.path.join(base, name)
            if os.path.isdir(d) and _jt.safe_job_id(name) and (
                    os.path.exists(os.path.join(d, "resume.db")) or os.path.exists(os.path.join(d, "progress.jsonl"))):
                ids.add(name)
    out = []
    for jid in ids:
        title, company = _job_title(jid)
        d = _jt.job_dir(jid)
        mt = 0
        for n in ("calls.jsonl", "progress.jsonl", "resume.db"):
            p = d / n
            if p.exists():
                mt = max(mt, p.stat().st_mtime)
        out.append({"id": jid, "title": title, "company": company, "mtime": mt,
                    "when": _iso_local(mt)})
    out.sort(key=lambda x: x["mtime"], reverse=True)
    return jsonify(out)


@app.route('/logs')
def logs_page():
    return send_from_directory('static/camouflage', 'logs.html')


@app.route('/')
def index(): return send_from_directory('static/camouflage', 'index.html')
@app.route('/static/<path:path>')
def send_static(path): return send_from_directory('static', path)
@app.route('/done/<path:filename>')
def send_done(filename): return send_from_directory('targets', filename)

if __name__ == "__main__":
    print(f"\n--- WAR ROOM ONLINE (v6.0 APEX PROTOCOL) ---")
    try:
        app.run(port=5000, debug=False)
    finally:
        # Restore original proxy environment variables on shutdown
        if _original_http_proxy: os.environ['HTTP_PROXY'] = _original_http_proxy
        elif 'HTTP_PROXY' in os.environ: del os.environ['HTTP_PROXY']

        if _original_https_proxy: os.environ['HTTPS_PROXY'] = _original_https_proxy
        elif 'HTTPS_PROXY' in os.environ: del os.environ['HTTPS_PROXY']

        if _original_all_proxy: os.environ['ALL_PROXY'] = _original_all_proxy
        elif 'ALL_PROXY' in os.environ: del os.environ['ALL_PROXY']

        if _original_no_proxy: os.environ['NO_PROXY'] = _original_no_proxy
        elif 'NO_PROXY' in os.environ: del os.environ['NO_PROXY']
