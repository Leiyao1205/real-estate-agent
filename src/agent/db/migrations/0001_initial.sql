-- 0001: core tables for Phase 2 (ingestion, screening, decisions, reporting).
-- Later phases add valuation, underwriting, risk, buyers, pipeline tables.

CREATE TABLE markets (
  market_id TEXT PRIMARY KEY,
  name TEXT NOT NULL,
  timezone TEXT NOT NULL,
  config_hash TEXT
);

CREATE TABLE sources (
  source_id TEXT PRIMARY KEY,
  name TEXT NOT NULL,
  url TEXT,
  terms TEXT,
  cost_per_call REAL NOT NULL DEFAULT 0,
  approved INTEGER NOT NULL DEFAULT 0,
  last_health_check TEXT
);

CREATE TABLE source_records (
  record_id INTEGER PRIMARY KEY,
  source_id TEXT NOT NULL REFERENCES sources(source_id),
  retrieved_at TEXT NOT NULL,
  sha256 TEXT NOT NULL UNIQUE,
  file_path TEXT,
  row_count INTEGER,
  is_demo INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE properties (
  property_id INTEGER PRIMARY KEY,
  market_id TEXT NOT NULL REFERENCES markets(market_id),
  parcel_id TEXT NOT NULL,            -- Oahu: 12-digit TMK (zone..CPR), island implied
  address TEXT,
  address_key TEXT,                   -- normalized for matching
  is_demo INTEGER NOT NULL DEFAULT 0,
  created_at TEXT NOT NULL,
  UNIQUE (market_id, parcel_id)
);
CREATE INDEX idx_properties_address_key ON properties(market_id, address_key);

CREATE TABLE property_aliases (
  alias_id INTEGER PRIMARY KEY,
  market_id TEXT NOT NULL,
  alias TEXT NOT NULL,
  property_id INTEGER NOT NULL REFERENCES properties(property_id),
  UNIQUE (market_id, alias)
);

-- Every field value over time, with provenance.
CREATE TABLE observations (
  observation_id INTEGER PRIMARY KEY,
  property_id INTEGER NOT NULL REFERENCES properties(property_id),
  field TEXT NOT NULL,
  value TEXT,
  kind TEXT NOT NULL CHECK (kind IN ('verified','estimate','calculated','assumption','unknown')),
  record_id INTEGER REFERENCES source_records(record_id),
  effective_date TEXT,
  retrieved_at TEXT NOT NULL,
  confidence TEXT CHECK (confidence IN ('high','medium','low')),
  superseded INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX idx_obs_current ON observations(property_id, field, superseded);

CREATE TABLE listings (
  listing_id INTEGER PRIMARY KEY,
  property_id INTEGER NOT NULL REFERENCES properties(property_id),
  status TEXT,
  price REAL,
  days_on_market INTEGER,
  url TEXT,
  notes TEXT,
  observed_at TEXT NOT NULL,
  record_id INTEGER REFERENCES source_records(record_id),
  UNIQUE (property_id, observed_at, price)
);
CREATE INDEX idx_listings_prop ON listings(property_id, observed_at);

CREATE TABLE transactions (
  transaction_id INTEGER PRIMARY KEY,
  property_id INTEGER NOT NULL REFERENCES properties(property_id),
  sale_date TEXT NOT NULL,
  price REAL NOT NULL,
  deed_ref TEXT,
  arms_length INTEGER,               -- 1 yes, 0 no, NULL unknown
  arms_length_reason TEXT,
  record_id INTEGER REFERENCES source_records(record_id),
  UNIQUE (property_id, sale_date, price)
);

CREATE TABLE screen_results (
  result_id INTEGER PRIMARY KEY,
  run_id INTEGER NOT NULL REFERENCES jobs(job_id),
  property_id INTEGER NOT NULL REFERENCES properties(property_id),
  passed INTEGER NOT NULL,
  failed_rules TEXT,                 -- JSON list
  signals TEXT,                      -- JSON list
  missing TEXT,                      -- JSON list
  signal_count INTEGER NOT NULL DEFAULT 0,
  config_hash TEXT,
  UNIQUE (run_id, property_id)
);

CREATE TABLE human_decisions (
  decision_id INTEGER PRIMARY KEY,
  target_type TEXT NOT NULL,         -- property | config | outreach_unlock | ...
  target_id TEXT NOT NULL,
  decision TEXT NOT NULL CHECK (decision IN ('approve','reject','investigate','watch')),
  reason TEXT,
  decided_by TEXT NOT NULL DEFAULT 'owner',
  decided_at TEXT NOT NULL
);
CREATE INDEX idx_decisions_target ON human_decisions(target_type, target_id);

CREATE TABLE jobs (
  job_id INTEGER PRIMARY KEY,
  job_type TEXT NOT NULL,
  status TEXT NOT NULL CHECK (status IN ('running','succeeded','failed','partial','skipped')),
  started_at TEXT NOT NULL,
  finished_at TEXT,
  checkpoint TEXT,
  error_report TEXT
);

CREATE TABLE api_usage (
  usage_id INTEGER PRIMARY KEY,
  job_id INTEGER REFERENCES jobs(job_id),
  provider TEXT NOT NULL,
  endpoint TEXT,
  tokens_in INTEGER,
  tokens_out INTEGER,
  est_cost REAL NOT NULL DEFAULT 0,
  actual_cost REAL,
  cache_hit INTEGER NOT NULL DEFAULT 0,
  created_at TEXT NOT NULL
);

CREATE TABLE expenses (
  expense_id INTEGER PRIMARY KEY,
  category TEXT NOT NULL CHECK (category IN ('software','legal','inspection','title','marketing','earnest','other')),
  amount REAL NOT NULL,
  description TEXT,
  incurred_on TEXT NOT NULL
);

CREATE TABLE config_versions (
  version_id INTEGER PRIMARY KEY,
  file TEXT NOT NULL,
  sha256 TEXT NOT NULL,
  approved_by TEXT,
  approved_at TEXT,
  UNIQUE (file, sha256)
);

-- Current value per field: latest non-superseded observation.
CREATE VIEW current_facts AS
SELECT o.property_id, o.field, o.value, o.kind, o.confidence, o.effective_date,
       o.retrieved_at, sr.source_id, sr.is_demo
FROM observations o
LEFT JOIN source_records sr ON sr.record_id = o.record_id
WHERE o.superseded = 0;
