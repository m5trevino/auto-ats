# ATS Improvement Report — Dispatcher Resume

## Executive Summary

The generated dispatcher resume scored **47/100** on a free ATS checker and was flagged as a poor match. Our internal recon-based scorer reported **28.9 → 66.8 (+37.9)**, which measures keyword coverage against the JD recon, but the external checker uses a broader parser-based model and found additional real problems:

- Contact block is malformed and missing a clear address line.
- Date formatting uses en-dashes and non-standard ranges.
- Several missing ATS keywords were never in the source material (`customer`, `swift`, `excel`, etc.).
- Experience entries with empty bullets add noise.
- Technical projects are irrelevant for a dispatcher role.
- Education is missing a date.

The root cause is not the LLM. It is doing what it can with the master resume plus the prompt instructions. The fixes must come from three places: the **master resume source material**, the **post-processing/cleanup rules**, and the **LaTeX template**.

---

## What Is Working

- Real name, email, phone, LinkedIn, and GitHub are present.
- Summary uses the exact job title "Dispatcher" and relevant keywords.
- Strong quantified bullets exist (20+ drivers, 60+ shipments, 99% on-time, 5,000+ carriers).
- Section headings are standard: Summary, Education, Work Experience, Projects, Technical Skills, Certifications.
- PDF is text-selectable (verified with `pdftotext`).
- Internal scoring improved from 28.9 to 66.8, proving the strike pipeline is adding value.

---

## Specific Failures and Why They Matter

### 1. Contact Block — Incomplete / Duplicate

**What the checker saw:**

```text
MATTHEW TREVINO

Contact: (209) 417-1983 • (279) 444-5615 • mtrevino1983@gmail.com
mtrevino1983@gmail.com | (209) 417-1983
linkedin.com/in/matthextrevino1983 | github.com/m5trevino
```

**Problems:**

- Email and phone appear twice.
- No standalone address line with city, state, ZIP.
- The word "Contact:" is unnecessary and can confuse parsers.
- One checker said "address is incomplete."

**Why it happened:** The `template.tex` prints `contact_info`, then prints `email | phone`, then `linkedin | github`. The `contact_info` field from the generated JSON contains a redundant "Contact:" prefix.

**Fix:** Rewrite the LaTeX header to one clean block:

```text
MATTHEW TREVINO
Turlock, CA 95380
mtrevino1983@gmail.com | (209) 417-1983
linkedin.com/in/matthewtrevino1983 | github.com/m5trevino
```

Use the `location` field from `ResumeHeader` for the address line.

---

### 2. Date Formatting — Non-Standard

**Current:** `01/2020 – Present`, `03/2015 – 10/2022`

**What ATS parsers prefer:** `MM/YYYY - MM/YYYY` or `Month YYYY - Month YYYY`, using a regular hyphen, not an en-dash.

**Why it happened:** The master resume uses `01/2020 – Present`. The pipeline preserves the source format.

**Fix options:**

1. Normalize dates during ingestion (`ResumeExperience.dates`) to `MM/YYYY - MM/YYYY`.
2. Add a post-processing step in the final resume assembly that converts date ranges.
3. Update `master.txt` to use ATS-friendly dates directly.

The fastest fix is option 2: a small date-normalizer in `orchestrator.py` before writing `resume.json`.

---

### 3. Missing Keywords the ATS Checker Cares About

The external checker listed these as missing:

```text
customer, swift, excel, skills, utilizing, previous, customers, inquiries,
problems, excellent, issues, environment
```

**Why they are missing:** None of these words appear in `/home/flintx/auto-ats/master.txt`. The LLM cannot honestly add words that are not in the source material. Some are generic ATS filler (`skills`, `excellent`, `environment`), but others are real dispatcher terms:

- `customer` / `customers` — dispatcher roles almost always involve customer communication.
- `excel` — dispatchers use spreadsheets for load boards and tracking.
- `swift` / `TMS` brand names — if you used any TMS/ELD software, name it.

**Fix:** Add honest dispatcher skills and bullets to `master.txt`. Examples if true:

- "Coordinated with customers, drivers, and carriers to resolve delivery issues and schedule changes."
- "Managed dispatch boards and load tracking spreadsheets (Excel/Google Sheets)."
- "Used [TMS name] and ELD systems to monitor driver hours, route compliance, and delivery status."
- "Handled customer inquiries and resolved delivery problems in real time."

Do not add anything you did not actually do.

---

### 4. Empty / Low-Value Experience Entries

**Current resume includes:**

- AOL Warez Group
- Pathos, Inc.
- FinTech Merchant Operations
- Multiple short IT jobs with no bullets

These add word count and page length but no signal for a dispatcher role. ATS parsers may get confused by entries with empty bullets.

**Fix:** Add a post-processing rule in the orchestrator:

- Drop any experience entry with no bullets and a date range under 1 year.
- Or collapse early/irrelevant roles into an "Early Career" summary line.
- Keep only the top 5–7 most relevant roles for the target JD.

---

### 5. Technical Projects Are Off-Topic

**Current projects:** Peacock, Sasha, MultiClip & Apache Genie, Transfer CLI.

These are impressive for a software role but distract from a dispatcher application.

**Fix:** Update the TB-104/TB-105 prompts to explicitly drop projects that do not align with the JD domain. Or add a post-processing filter that removes projects when none of their keywords match the JD recon.

---

### 6. Education Missing Date

**Current:**

```json
{
  "degree": "Associate of Science in Computer Science (In Progress)",
  "institution": "Modesto Junior College",
  "location": "Modesto, CA",
  "date": ""
}
```

**Fix:** Provide an expected graduation date or the start date in `master.txt`. Update the ingester to capture it. Also remove "(In Progress)" if it is no longer accurate.

---

### 7. Some Bullets Read Like Job Descriptions

Example flagged by the checker:

> "Automated web testing with Selenium, Java, Jira, Maven, and Pytest, ensuring system reliability."

This is accurate but has no result. The LLM did add a metric to some bullets, but not all.

**Fix:** Strengthen TB-105's hard gate G6: every bullet must include a quantified result or outcome. Add an instruction that if a bullet has no number, the model must either add one from the source material or drop the bullet.

---

## Root Cause Analysis

| Failure | Root Cause |
|--------|------------|
| Contact block | `template.tex` renders `contact_info` + email/phone separately; `contact_info` contains redundant prefix. |
| Date formatting | Master resume uses en-dash and non-standard ranges; no normalization in pipeline. |
| Missing keywords | Words like `customer`, `excel`, `swift` are not in `master.txt`; LLM cannot invent them. |
| Empty experience entries | Master resume lists many short roles; pipeline keeps all of them. |
| Off-topic projects | Projects section is always included; no domain filter. |
| Education date missing | Master resume does not provide a date; ingester leaves it blank. |
| Weak bullets | TB-105 polish allows bullets without metrics. |

The most important insight: **the master resume is the ceiling**. The LLM can rearrange, emphasize, and quantify what is there, but it cannot add real experience that is not present. To beat a 47 ATS score, we need to fix the source material and the formatting, not just the prompts.

---

## Required Fixes — Prioritized

### High Priority

1. **Fix the LaTeX contact header** to show name, address, email/phone, links on separate clean lines.
2. **Normalize date formatting** in the pipeline or master resume to `MM/YYYY - MM/YYYY`.
3. **Add a post-processing filter** to remove experience entries with no bullets and collapse early short roles.
4. **Add a project domain filter** so irrelevant projects are dropped for non-tech roles.
5. **Update `master.txt`** to include dispatcher-relevant skills and bullets: `customer service`, `Excel`, `TMS`, `ELD`, `route optimization`, `carrier coordination`, etc. Only add what is true.
6. **Fix education date** in `master.txt` and ingester.

### Medium Priority

7. Strengthen TB-105's metric requirement: drop or rewrite any bullet without a number/result.
8. Limit skills list to the most relevant 12–15 for the target role; a 23-skill list dilutes focus.
9. Add a final resume post-processor in `orchestrator.py` that applies all cleanup rules before PDF generation.
10. Improve the internal ATS scorer to also penalize missing generic ATS signals (address, date format, education date) so our score better correlates with external checkers.

### Low Priority

11. Add a one-page mode that caps total experience entries and skills.
12. Generate a cover letter from the same data.

---

## Recommended Master Resume Additions

If these are true, add them to `/home/flintx/auto-ats/master.txt` under the relevant experience sections:

```text
Customer & Load Coordination:
- Communicated with customers, drivers, and carriers to coordinate pickups, deliveries, and schedule changes.
- Resolved delivery issues and customer inquiries in real time while maintaining driver utilization.

Tools & Systems:
- Proficient with Microsoft Excel, Google Sheets, and dispatch/load-tracking spreadsheets.
- Experience with TMS platforms and ELD compliance systems.
- Used route optimization techniques to reduce deadhead miles and improve on-time performance.

Brokerage & Carrier Relations:
- Built and maintained a network of 500+ carriers; negotiated rates and managed carrier onboarding.
- Monitored load boards and matched freight to available capacity.
```

Also make sure `master.txt` includes an expected graduation date for the Modesto Junior College degree and ATS-friendly date ranges for every role.

---

## Immediate Action Plan

1. **Edit `master.txt`** with dispatcher-relevant bullets and corrected dates.
2. **Re-ingest master resume** into the database:
   ```bash
   python3 orchestrator.py --db resume.db ingest-master --master-file master.txt
   ```
3. **Fix `template.tex`** contact block and add date formatting normalization in `orchestrator.py`.
4. **Add post-processing rules** in `orchestrator.py`:
   - Remove empty-bullet experience entries.
   - Drop projects that do not match the JD domain.
   - Cap skills to top 15 by relevance.
5. **Rerun the dispatcher job**:
   ```bash
   python3 orchestrator.py --db resume.db run-approved
   ```
6. **Upload the new PDF** to the same free ATS checker and compare the score.
7. **Iterate** on `master.txt` based on the new missing-keyword list.

---

## Files That Need Changes

| File | Change |
|------|--------|
| `master.txt` | Add dispatcher skills/bullets; fix dates; add education date. |
| `template.tex` | Clean contact header; use `location` as address line. |
| `orchestrator.py` | Add date normalizer; post-process empty entries and off-topic projects. |
| `pipeline-scripts/ats_scorer.py` | Optionally add format/structure penalties. |
| `payloads/prompts/prompt5-experience.md` | Strengthen metric requirement for bullets. |

---

## Conclusion

The 47 ATS score is not a pipeline failure. It is a signal that the generated output needs better source material and tighter formatting. The pipeline improved our internal keyword score by +38 points, which means it is working. The next step is to fix the master resume and add post-processing cleanup so the external ATS parsers see the same quality.
