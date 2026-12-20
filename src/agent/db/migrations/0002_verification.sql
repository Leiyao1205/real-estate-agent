-- 0002: human verification of agent data against official sources.
CREATE TABLE verification_checks (
  check_id INTEGER PRIMARY KEY,
  property_id INTEGER NOT NULL REFERENCES properties(property_id),
  field TEXT NOT NULL,
  agent_value TEXT,
  matches INTEGER NOT NULL,          -- 1 matched the official page, 0 did not
  note TEXT,
  checked_at TEXT NOT NULL,
  sample_file TEXT,
  UNIQUE (property_id, field, sample_file)
);
