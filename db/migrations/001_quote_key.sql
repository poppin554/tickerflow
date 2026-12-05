-- 001_quote_key.sql — idempotent: safe to run more than once.
-- Guarded because re-running the naive->aware cast would shift every timestamp
-- by the server's UTC offset.
BEGIN;

DO $$
BEGIN
  IF EXISTS (
    SELECT 1 FROM information_schema.columns
    WHERE table_schema = 'public'
      AND table_name = 'raw_quotes'
      AND column_name = 'fetched_at'
      AND data_type = 'timestamp without time zone'
  ) THEN
    ALTER TABLE public.raw_quotes
      ALTER COLUMN fetched_at TYPE timestamptz USING fetched_at AT TIME ZONE 'UTC';
  END IF;
END $$;

ALTER TABLE public.raw_quotes ALTER COLUMN fetched_at SET NOT NULL;
ALTER TABLE public.raw_quotes ALTER COLUMN volume SET DEFAULT 0;
ALTER TABLE public.raw_quotes DROP CONSTRAINT IF EXISTS raw_quotes_symbol_fetched_at_key;
ALTER TABLE public.raw_quotes
  ADD CONSTRAINT raw_quotes_symbol_fetched_at_key UNIQUE (symbol, fetched_at);

CREATE INDEX IF NOT EXISTS raw_quotes_symbol_fetched_at_idx
  ON public.raw_quotes (symbol, fetched_at DESC);

COMMIT;