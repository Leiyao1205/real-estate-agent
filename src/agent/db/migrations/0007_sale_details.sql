-- City sales records carry sale type, instrument and the City's validity code.
ALTER TABLE transactions ADD COLUMN sale_type TEXT;      -- land_only | land_and_building | lease_fee | leasehold | building_only | code
ALTER TABLE transactions ADD COLUMN instrument TEXT;     -- fee_conveyance | lease | as_on_fee | as_on_lease
ALTER TABLE transactions ADD COLUMN validity_code TEXT;  -- raw City code, e.g. '0', '4', '7B', 'CV'
