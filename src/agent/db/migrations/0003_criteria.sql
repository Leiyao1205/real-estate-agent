-- Market-specific criteria: shortlist category, type priority, and how the price range was judged.
ALTER TABLE screen_results ADD COLUMN category TEXT;        -- shortlist | outside_range | leasehold_research | rejected
ALTER TABLE screen_results ADD COLUMN priority INTEGER;     -- property type priority from the market config
ALTER TABLE screen_results ADD COLUMN asking_price REAL;    -- current asking price when known (never the assessed value)
ALTER TABLE screen_results ADD COLUMN price_basis TEXT;
ALTER TABLE screen_results ADD COLUMN range_status TEXT;    -- asking_in_range | asking_outside_range | assessed_in_range | assessed_outside_range
ALTER TABLE screen_results ADD COLUMN signal_keys TEXT;     -- JSON list
ALTER TABLE screen_results ADD COLUMN notes TEXT;           -- JSON list
