-- signal stack db schema
-- sqlite3 database.db < schema.sql  (or just run app, it creates automatically)

CREATE TABLE IF NOT EXISTS companies (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    website TEXT NOT NULL,
    research_json TEXT,
    profile_json TEXT,
    context_notes TEXT,
    interview_done INTEGER DEFAULT 0,
    created_at TEXT
);

CREATE TABLE IF NOT EXISTS interview (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    company_id INTEGER,
    q_no INTEGER,
    question TEXT,
    area TEXT,
    answer TEXT,
    skipped INTEGER DEFAULT 0,
    is_followup INTEGER DEFAULT 0,
    created_at TEXT,
    updated_at TEXT
);

CREATE TABLE IF NOT EXISTS competitors (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    company_id INTEGER,
    name TEXT,
    website TEXT,
    comp_type TEXT,  -- direct / substitute
    why_relevant TEXT,
    status TEXT DEFAULT 'active',
    created_at TEXT
);

CREATE TABLE IF NOT EXISTS sources (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    company_id INTEGER,
    category TEXT,      -- customers / competitors / market / internal
    name TEXT,
    url TEXT,
    source_type TEXT,   -- rss / webpage / reddit / news_search
    reason TEXT,
    credibility TEXT,   -- high / medium / low
    competitor_id INTEGER,
    status TEXT DEFAULT 'suggested',  -- suggested / approved / removed / flagged
    health TEXT DEFAULT 'unknown',    -- ok / dead / inactive / unknown
    added_by TEXT DEFAULT 'ai',
    fail_count INTEGER DEFAULT 0,
    last_checked TEXT,
    last_new_item TEXT,
    last_hash TEXT,
    flag_reason TEXT,
    created_at TEXT
);

CREATE TABLE IF NOT EXISTS crawl_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    source_id INTEGER,
    run_id INTEGER,
    checked_at TEXT,
    http_status INTEGER,
    new_items INTEGER,
    changed INTEGER,
    error TEXT
);

CREATE TABLE IF NOT EXISTS records (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    company_id INTEGER,
    source_id INTEGER,
    category TEXT,
    title TEXT,
    url TEXT,
    snippet TEXT,
    published_at TEXT,
    discovered_at TEXT,
    content_hash TEXT,
    competitor_name TEXT,
    is_duplicate INTEGER DEFAULT 0,
    analysed INTEGER DEFAULT 0,
    significant INTEGER DEFAULT 0,
    what_happened TEXT,
    why_matters TEXT,
    business_area TEXT,
    signal_type TEXT,     -- opportunity / threat / neutral
    verification TEXT,    -- verified / reported / unverified
    interpretation TEXT,
    suggested_action TEXT,
    customer_quote TEXT,
    relevance REAL DEFAULT 0,
    impact REAL DEFAULT 0,
    urgency REAL DEFAULT 0,
    source_reliability REAL DEFAULT 0,
    evidence_strength REAL DEFAULT 0,
    recency REAL DEFAULT 0,
    novelty REAL DEFAULT 0,
    score REAL DEFAULT 0,
    rank_reason TEXT
);

CREATE TABLE IF NOT EXISTS uploads (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    company_id INTEGER,
    filename TEXT,
    filetype TEXT,
    doc_kind TEXT,
    text_content TEXT,
    analysed INTEGER DEFAULT 0,
    uploaded_at TEXT
);

CREATE TABLE IF NOT EXISTS briefs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    company_id INTEGER,
    run_id INTEGER,
    created_at TEXT,
    period_start TEXT,
    period_end TEXT,
    brief_json TEXT,
    brief_md TEXT
);

CREATE TABLE IF NOT EXISTS actions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    brief_id INTEGER,
    company_id INTEGER,
    action TEXT,
    reason TEXT,
    owner TEXT,
    priority TEXT,
    status TEXT DEFAULT 'open'
);

CREATE TABLE IF NOT EXISTS runs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    company_id INTEGER,
    job_type TEXT,     -- weekly_brief / monthly_audit / crawl / manual_brief
    trigger TEXT,      -- scheduled / manual
    started_at TEXT,
    finished_at TEXT,
    status TEXT,       -- running / success / failed
    message TEXT
);

CREATE TABLE IF NOT EXISTS audits (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    company_id INTEGER,
    run_id INTEGER,
    created_at TEXT,
    report_json TEXT
);

CREATE TABLE IF NOT EXISTS stack_changes (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    company_id INTEGER,
    created_at TEXT,
    old_context TEXT,
    new_context TEXT,
    summary TEXT,
    details_json TEXT
);

CREATE TABLE IF NOT EXISTS settings (
    company_id INTEGER PRIMARY KEY,
    brief_day TEXT DEFAULT 'mon',
    brief_time TEXT DEFAULT '07:00',
    timezone TEXT DEFAULT 'Asia/Kolkata',
    monitor_freq TEXT DEFAULT 'weekly',
    source_refresh_days INTEGER DEFAULT 30,
    audit_day INTEGER DEFAULT 1,
    email_to TEXT
);
