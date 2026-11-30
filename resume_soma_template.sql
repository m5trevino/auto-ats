-- ═══════════════════════════════════════════════════════════════════
-- RESUME SOMA SQLITE DATABASE TEMPLATE
-- Per-job graph store with strike-team machine talks and ATS Kernel
-- One schema. No refresh deletes. Ledger separate from edges.
-- ═══════════════════════════════════════════════════════════════════

PRAGMA journal_mode=WAL;
PRAGMA foreign_keys=ON;
PRAGMA encoding='UTF-8';
PRAGMA page_size=4096;

-- ── Jobs ────────────────────────────────────────────────────────────
CREATE TABLE IF NOT EXISTS jobs (
    job_id          TEXT PRIMARY KEY,
    title           TEXT,
    company         TEXT,
    status          TEXT DEFAULT 'PENDING',
    baseline_score  REAL,
    final_score     REAL,
    improvement     REAL,
    created_at      TEXT DEFAULT (datetime('now'))
);

-- ── Nodes (provenance graph) ────────────────────────────────────────
CREATE TABLE IF NOT EXISTS nodes (
    node_id     TEXT PRIMARY KEY,
    node_type   TEXT NOT NULL CHECK(node_type IN (
        'JobAnchor', 'MasterResume', 'JobDescription', 'StageOutput',
        'ExperienceDB', 'JDRecon', 'ImpliedSkills', 'ResumeSchema',
        'BaselineScore', 'FinalScore', 'FinalResume'
    )),
    properties  TEXT NOT NULL,
    created_at  TEXT DEFAULT (datetime('now'))
);
CREATE INDEX IF NOT EXISTS idx_nodes_type ON nodes(node_type);
-- JSON1 index. Requires SQLite ≥ 3.38.
CREATE INDEX IF NOT EXISTS idx_nodes_job  ON nodes(json_extract(properties, '$.job_id'));

-- ── Edges (graph structure only) ────────────────────────────────────
CREATE TABLE IF NOT EXISTS edges (
    edge_id   TEXT PRIMARY KEY,
    source    TEXT NOT NULL REFERENCES nodes(node_id),
    rel_type  TEXT NOT NULL CHECK(rel_type IN (
        'CONTAINS', 'FEEDS', 'HANDOFF_TO', 'SCORED_BY', 'WRITES'
    )),
    target    TEXT NOT NULL REFERENCES nodes(node_id)
);

-- ── Pipeline Ledger (append-only hash chain — TB-002) ───────────────
CREATE TABLE IF NOT EXISTS pipeline_ledger (
    ledger_id     INTEGER PRIMARY KEY AUTOINCREMENT,
    stage         INTEGER NOT NULL,
    from_agent    TEXT NOT NULL,
    to_agent      TEXT NOT NULL,
    upstream_hash TEXT NOT NULL,
    payload_hash  TEXT NOT NULL,
    ts            TEXT DEFAULT (datetime('now'))
);
CREATE INDEX IF NOT EXISTS idx_ledger_stage ON pipeline_ledger(stage);

-- ── Stage Instructions (md body = tool description) ─────────────────
CREATE TABLE IF NOT EXISTS stage_instructions (
    stage_name  TEXT PRIMARY KEY,
    tb_number   TEXT,
    body        TEXT NOT NULL,
    version     INTEGER DEFAULT 1
);

-- ── Machine Talk Contracts ──────────────────────────────────────────
CREATE TABLE IF NOT EXISTS machine_talk_contracts (
    tb_id           TEXT PRIMARY KEY,
    stage_index     INTEGER,
    agent           TEXT NOT NULL UNIQUE,
    role            TEXT NOT NULL CHECK(role IN ('stage','kernel','router')),
    version         TEXT NOT NULL,
    body            TEXT NOT NULL,
    body_sha256     TEXT
);

-- ── Tool parameter schemas (JSON output_contract from agents/*.json) ─
CREATE TABLE IF NOT EXISTS tools (
    tool_name       TEXT PRIMARY KEY,
    tb_id           TEXT NOT NULL,
    output_contract TEXT NOT NULL,
    version         TEXT DEFAULT '1.0.0'
);

-- ── Routing ─────────────────────────────────────────────────────────
CREATE TABLE IF NOT EXISTS machine_talk_routing (
    edge_id      INTEGER PRIMARY KEY AUTOINCREMENT,
    kind         TEXT NOT NULL CHECK(kind IN ('FORWARD','GATE')),
    stage_index  INTEGER,
    from_agent   TEXT NOT NULL,
    to_agent     TEXT NOT NULL,
    handoff_type TEXT NOT NULL,
    condition    TEXT
);

-- ── Master Resume (ceiling) ─────────────────────────────────────────
CREATE TABLE IF NOT EXISTS master_resume (
    resume_id   INTEGER PRIMARY KEY CHECK (resume_id = 1),
    content     TEXT NOT NULL,
    loaded_at   TEXT DEFAULT (datetime('now'))
);

-- ── Routing seed (no deletes) ───────────────────────────────────────
INSERT OR IGNORE INTO machine_talk_routing (kind, stage_index, from_agent, to_agent, handoff_type, condition) VALUES
('FORWARD', 0, 'EXPERIENCE_DB', 'ATS_SCORER', 'DIRECT', NULL),
('GATE',    1, 'ATS_SCORER',    'TB-101',      'CONDITIONAL', 'baseline_score >= 35.0'),
('FORWARD', 2, 'TB-101',        'TB-100',      'DIRECT', NULL),
('FORWARD', 3, 'TB-100',        'TB-102',      'DIRECT', NULL),
('FORWARD', 4, 'TB-102',        'TB-103',      'DIRECT', NULL),
('FORWARD', 5, 'TB-103',        'TB-104',      'DIRECT', NULL),
('FORWARD', 6, 'TB-104',        'TB-105',      'DIRECT', NULL),
('FORWARD', 7, 'TB-105',        'ATS_SCORER',  'DIRECT', NULL),
('FORWARD', 8, 'ATS_SCORER',    'FINALIZER',   'DIRECT', NULL);

-- ── Views ───────────────────────────────────────────────────────────
CREATE VIEW IF NOT EXISTS job_summary AS
SELECT job_id, title, company, status, baseline_score, final_score, improvement
FROM jobs;

-- ═══════════════════════════════════════════════════════════════════
-- END OF TEMPLATE
-- Per-job init: copy this DB → jobs/<job_id>/resume.db
-- Then insert master_resume row + jobs row + JD node.
-- ═══════════════════════════════════════════════════════════════════
