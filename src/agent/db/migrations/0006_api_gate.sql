-- Every paid-API attempt is recorded BEFORE it is sent, so failures and retries count too.
ALTER TABLE api_usage ADD COLUMN status TEXT;        -- reserved | ok | error | blocked
ALTER TABLE api_usage ADD COLUMN http_status INTEGER;
ALTER TABLE api_usage ADD COLUMN request_params TEXT; -- JSON, never contains the key
CREATE INDEX idx_api_usage_provider ON api_usage(provider, created_at);
