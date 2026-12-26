-- Last sale = latest sale not marked non-market (arms_length = 0); unknown-validity sales are shown labeled.
-- 0008: clearer labels after the City validity codes (2026-12-26).
DROP VIEW IF EXISTS property_price_fields;
CREATE VIEW property_price_fields AS
SELECT p.property_id, p.parcel_id,
  (SELECT CAST(value AS REAL) FROM current_facts f WHERE f.property_id = p.property_id AND f.field = 'assessed_land') AS assessed_land_value,
  (SELECT CAST(value AS REAL) FROM current_facts f WHERE f.property_id = p.property_id AND f.field = 'assessed_building') AS assessed_improvement_value,
  (SELECT CAST(value AS REAL) FROM current_facts f WHERE f.property_id = p.property_id AND f.field = 'assessed_total') AS total_assessed_value,
  (SELECT effective_date FROM current_facts f WHERE f.property_id = p.property_id AND f.field = 'assessed_land') AS assessment_tax_year,
  (SELECT price FROM transactions t WHERE t.property_id = p.property_id AND COALESCE(t.arms_length, -1) != 0 ORDER BY sale_date DESC LIMIT 1) AS last_sale_price,
  (SELECT sale_date FROM transactions t WHERE t.property_id = p.property_id AND COALESCE(t.arms_length, -1) != 0 ORDER BY sale_date DESC LIMIT 1) AS last_sale_date,
  (SELECT CASE WHEN arms_length = 1 AND arms_length_reason LIKE 'City:%' THEN 'City: valid sale' WHEN arms_length = 1 THEN 'passes price checks' ELSE 'unknown (validity not coded)' END || CASE WHEN instrument IN ('lease', 'as_on_lease') OR sale_type IN ('leasehold', 'lease_fee') THEN '; leasehold or lease-fee sale, not a fee-simple price' ELSE '' END FROM transactions t WHERE t.property_id = p.property_id AND COALESCE(t.arms_length, -1) != 0 ORDER BY sale_date DESC LIMIT 1) AS last_sale_arms_length,
  (SELECT price FROM listings l WHERE l.property_id = p.property_id ORDER BY observed_at DESC LIMIT 1) AS current_asking_price,
  (SELECT status FROM listings l WHERE l.property_id = p.property_id ORDER BY observed_at DESC LIMIT 1) AS listing_status,
  (SELECT observed_at FROM listings l WHERE l.property_id = p.property_id ORDER BY observed_at DESC LIMIT 1) AS listing_observed_at,
  (SELECT amount FROM valuations v WHERE v.property_id = p.property_id AND v.value_type = 'as_is_market_value' AND v.superseded = 0) AS estimated_as_is_value,
  (SELECT amount FROM valuations v WHERE v.property_id = p.property_id AND v.value_type = 'after_repair_value' AND v.superseded = 0) AS estimated_arv,
  (SELECT amount FROM valuations v WHERE v.property_id = p.property_id AND v.value_type = 'renovation_cost_estimate' AND v.superseded = 0) AS estimated_renovation_cost,
  (SELECT amount FROM valuations v WHERE v.property_id = p.property_id AND v.value_type = 'maximum_allowable_offer' AND v.superseded = 0) AS maximum_allowable_offer,
  (SELECT amount FROM valuations v WHERE v.property_id = p.property_id AND v.value_type = 'negotiated_purchase_price' AND v.superseded = 0) AS negotiated_purchase_price
FROM properties p;
