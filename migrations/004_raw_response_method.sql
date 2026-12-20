-- POST requests (CTIS search) are archived too; the JSON body is part of the request key.
ALTER TABLE raw_response ADD COLUMN IF NOT EXISTS method text NOT NULL DEFAULT 'GET';
ALTER TABLE raw_response ADD COLUMN IF NOT EXISTS request_body jsonb;
