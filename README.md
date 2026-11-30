# Auto-ATS

Open-source, self-hosted resume tailoring system. Clone it, drop in your master resume, add job postings from any source, and generate targeted resumes + PDFs with ATS scoring.

## What it does

- Scores your master resume against a job description before generation.
- Tailors your resume via tool-calling stages stored in a per-job soma DB (no prompts).
- Scores the generated resume and shows improvement.
- Generates a PDF automatically.
- Supports manual entry, bulk JSON import, file upload, and browser userscripts (e.g. Indeed).

## Quick start (soma machine-talk flow)

```bash
git clone <repo-url> auto-ats
cd auto-ats
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt

cp .env.example .env
# Edit .env with your LLM provider URL and API key, OR create provider_config.json.

cp /path/to/your/resume.txt master.txt

python3 build_resume_soma.py        # builds resume_soma_template.db (once)
python3 new_job.py --template resume_soma_template.db --job-id job_001 \
  --title "<title>" --company "<company>" --master master.txt --jd jd.txt \
  --out jobs/job_001/resume.db
```

LLMs are called only through tool schemas stored in the per-job DB. See `AGENTS.md`.

The web UI is also available via `python3 server.py` for browsing jobs and approving them visually.

## LLM Provider Setup

Auto-ATS uses any OpenAI-compatible chat-completions endpoint.

### Option 1: Environment file

```bash
cp .env.example .env
# edit .env
FREELLM_URL=https://api.openai.com/v1
FREELLM_API_KEY=sk-...
FREELLM_MODEL=gpt-4o
```

### Option 2: Web UI

1. Click any job.
2. Click the **gear** icon.
3. Under **LLM PROVIDER**, enter:
   - **URL**: your provider's `/v1` endpoint
   - **API Key**: your key
   - **Default Model**: e.g. `gpt-4o`, `llama-3.3-70b-versatile`, `auto`
4. Click **Save Provider**.

### Supported providers

Any provider with an OpenAI-compatible `/chat/completions` endpoint:

- OpenAI
- Groq
- Together
- LocalAI / LM Studio / llama.cpp server
- Any custom FreeLLM-style proxy

The per-job **MODEL** dropdown still lets you override the model for each generation.

## Add your master resume

The app uses your master resume for two things:

1. Baseline ATS scoring against each job.
2. Source material for the AI tailoring pipeline.

### Option 1: Replace `master.txt`

```bash
cp your_resume.txt master.txt
```

### Option 2: Upload in the app

1. Click any job.
2. Click the **gear** icon.
3. Under **UPLOAD / PASTE RESUME**, choose a `.txt` file or paste text.
4. Click **Save Resume**.
5. Select it from the **RESUME** dropdown.

You can store multiple resumes in `resumes/` and switch between them per job.

## Add jobs

| Method | How |
|--------|-----|
| **Manual form** | Click **+ Add Job** in the top nav |
| **JSON paste** | Same modal → JSON Array tab |
| **JSON file** | Same modal → JSON File tab |
| **Indeed userscript** | Install `src/userscripts/indeed-saver.js` in Tampermonkey/Violentmonkey, click **Save to ATS** on an Indeed job page |
| **Scraper files** | Drop Apify/Indeed/LinkedIn `.json` files in the project root and click **+ Import Scrapes** |

## Workflow

### Soma machine-talk DB

1. Build the template once: `python3 build_resume_soma.py`
2. Create a per-job DB: `python3 new_job.py --template resume_soma_template.db --job-id <id> --title <t> --company <c> --master master.txt --jd <jd.txt> --out jobs/<id>/resume.db`
3. Stages 0-8 run per `machine_talk_routing`; the audit chain lives in `pipeline_ledger`.

### Web UI workflow

1. Jobs arrive in **Job Feed** (status `NEW`).
2. Click a job and **Approve** the ones you want to pursue.
3. Switch to **Generation**, select the job, choose your resume + model, and click **Create Tailored**.
4. If the ATS gate blocks a low-match job, click **Force** to generate anyway.
5. Generated resumes move to **The Vault**. Click **VIEW PDF** or open the `targets/<job>/` folder.

## Environment variables

Copy `.env.example` to `.env` and set:

```env
FREELLM_URL=http://localhost:3001/v1
FREELLM_API_KEY=optional
ATS_GATE_THRESHOLD=35.0
ATS_GATE_MIN_SIGNAL=5.0
```

Or create `provider_config.json`:

```json
{
  "url": "http://localhost:3001/v1",
  "api_key": "your-key",
  "model": "auto"
}
```

## Project layout

```
auto-ats/
├── AGENTS.md                 # Tool-calling-only rule and pipeline spec
├── server.py                 # Flask API / camouflage UI
├── build_resume_soma.py      # Builds resume_soma_template.db
├── new_job.py                # Creates a per-job soma DB
├── agents/                   # tb-*.json tool schemas
├── machine-talk/             # Contracts and manifest
├── mt/                       # SOMA v2 conversion chain
├── pipeline-scripts/         # Scorer and import engine
├── static/camouflage/        # Indeed-clone web UI
├── docs/                     # Reference only
├── targets/                  # Generated resumes + PDFs (gitignored)
├── jobs/                     # Per-job soma DBs
├── jobs.db                   # SQLite job metadata (gitignored)
└── master.txt                # Your master resume (gitignored, template provided)
```

## Notes

- `master.txt`, `jobs.db`, `targets/`, `.env`, and other runtime data are excluded from git so the repo is safe to share.
- The default `master.txt` is a template. Do not commit your real resume.

## License

MIT
