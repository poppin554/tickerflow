CREATE TABLE holdings(
    id INT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    symbol VARCHAR(10) NOT NULL,
    quantity NUMERIC(12,4) NOT NULL DEFAULT 0.0000,
    avg_cost NUMERIC(12,4) NOT NULL DEFAULT 0.0000
);

CREATE TABLE raw_quotes(
    id INT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    symbol VARCHAR(10) NOT NULL,
    price NUMERIC(12,4) NOT NULL DEFAULT 0.0000,
    volume INT NOT NULL DEFAULT 0,
    fetched_at TIMESTAMPTZ NOT NULL,
    CONSTRAINT raw_quotes_symbol_fetched_at_key UNIQUE (symbol, fetched_at)
);

CREATE INDEX IF NOT EXISTS raw_quotes_symbol_fetched_at_idx
    ON raw_quotes (symbol, fetched_at DESC);

INSERT INTO holdings (symbol, quantity, avg_cost) VALUES ('AMD', 23.7, 465.93);
INSERT INTO holdings (symbol, quantity, avg_cost) VALUES ('AAPL', 15, 320.00);
INSERT INTO holdings (symbol, quantity, avg_cost) VALUES ('MSFT', 30, 390.54);
