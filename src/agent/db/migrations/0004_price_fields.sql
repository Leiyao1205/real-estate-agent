-- Separate, never-interchanged price fields (owner requirement 2026-12-23).
--   Assessed land / improvement / total : observations (assessed_land, assessed_building, assessed_total)
--   Historical transaction price         : transactions.price
--   Current asking price + status        : listings.price, listings.status
--   Estimated as-is value, ARV, renovation cost, MAO, negotiated purchase price : valuations (below)
-- Each valuation states its kind and method, so an estimate can never pass as a verified figure.
CREATE TABLE valuations (
  valuation_id INTEGER PRIMARY KEY,
  property_id INTEGER NOT NULL REFERENCES properties(property_id),
  value_type TEXT NOT NULL CHECK (value_type IN
      ('as_is_market_value', 'after_repair_value', 'maximum_allowable_offer', 'negotiated_purchase_price',
       'renovation_cost_estimate')),
  amount REAL NOT NULL CHECK (amount > 0),
  kind TEXT NOT NULL CHECK (kind IN ('verified', 'estimate', 'calculated', 'assumption')),
  method TEXT NOT NULL,              -- e.g. 'comps v1: 5 sales within 0.5 mi, 12 months', 'signed PSA'
  inputs_json TEXT,                  -- the figures and comp ids the value was derived from
  confidence TEXT CHECK (confidence IN ('low', 'medium', 'high')),
  as_of TEXT NOT NULL,
  created_at TEXT NOT NULL,
  superseded INTEGER NOT NULL DEFAULT 0,
  is_demo INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX idx_valuations_prop ON valuations(property_id, value_type, superseded);

CREATE TABLE scores (
  score_id INTEGER PRIMARY KEY,
  run_id INTEGER NOT NULL REFERENCES jobs(job_id),
  property_id INTEGER NOT NULL REFERENCES properties(property_id),
  research_priority REAL,            -- 0-100, from evidence available now
  research_components TEXT,          -- JSON: component -> points and reason
  investment_score REAL,             -- 0-100, NULL until every required input is reliable
  investment_missing TEXT,           -- JSON: inputs still missing or not reliable enough
  config_hash TEXT
);
CREATE INDEX idx_scores_run ON scores(run_id, property_id);

-- One row per property with every price field in its own column.
CREATE VIEW property_price_fields AS
SELECT p.property_id, p.parcel_id,
  (SELECT CAST(value AS REAL) FROM current_facts f WHERE f.property_id = p.property_id AND f.field = 'assessed_land') AS assessed_land_value,
  (SELECT CAST(value AS REAL) FROM current_facts f WHERE f.property_id = p.property_id AND f.field = 'assessed_building') AS assessed_improvement_value,
  (SELECT CAST(value AS REAL) FROM current_facts f WHERE f.property_id = p.property_id AND f.field = 'assessed_total') AS total_assessed_value,
  (SELECT effective_date FROM current_facts f WHERE f.property_id = p.property_id AND f.field = 'assessed_land') AS assessment_tax_year,
  (SELECT price FROM transactions t WHERE t.property_id = p.property_id AND t.arms_length = 1 ORDER BY sale_date DESC LIMIT 1) AS last_sale_price,
  (SELECT sale_date FROM transactions t WHERE t.property_id = p.property_id AND t.arms_length = 1 ORDER BY sale_date DESC LIMIT 1) AS last_sale_date,
  (SELECT price FROM listings l WHERE l.property_id = p.property_id ORDER BY observed_at DESC LIMIT 1) AS current_asking_price,
  (SELECT status FROM listings l WHERE l.property_id = p.property_id ORDER BY observed_at DESC LIMIT 1) AS listing_status,
  (SELECT observed_at FROM listings l WHERE l.property_id = p.property_id ORDER BY observed_at DESC LIMIT 1) AS listing_observed_at,
  (SELECT amount FROM valuations v WHERE v.property_id = p.property_id AND v.value_type = 'as_is_market_value' AND v.superseded = 0) AS estimated_as_is_value,
  (SELECT amount FROM valuations v WHERE v.property_id = p.property_id AND v.value_type = 'after_repair_value' AND v.superseded = 0) AS estimated_arv,
  (SELECT amount FROM valuations v WHERE v.property_id = p.property_id AND v.value_type = 'renovation_cost_estimate' AND v.superseded = 0) AS estimated_renovation_cost,
  (SELECT amount FROM valuations v WHERE v.property_id = p.property_id AND v.value_type = 'maximum_allowable_offer' AND v.superseded = 0) AS maximum_allowable_offer,
  (SELECT amount FROM valuations v WHERE v.property_id = p.property_id AND v.value_type = 'negotiated_purchase_price' AND v.superseded = 0) AS negotiated_purchase_price
FROM properties p;
