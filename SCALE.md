# Tickerflow — scale measurements

Measured 30 Dec 2026 on the local dev machine: AMD Ryzen 5 7600 (12 logical cores, 31 GB RAM),
Windows 11, Docker Desktop Postgres 16 container, loopback connection. Synthetic quotes, not API
data — the fetch stage is excluded on purpose so the numbers isolate the Postgres path.

Reproduce (db container up):

```
docker compose up -d db
venv/Scripts/python.exe scripts/bench_scale.py
```

## Method

`scripts/bench_scale.py` creates a throwaway `tickerflow_bench` database from `db/init.sql`,
seeds one holding per symbol, writes a Parquet file of N synthetic quotes (same columns the
extract stage writes), then times three stages:

1. `load_to_postgres` — one batch upsert of N rows
2. `run_quality_checks` — snapshot checks + landed-key reconciliation
3. `get_pnl_report` — latest-per-symbol join and P&L

Each size runs three times; the table shows the median. Peak memory is the Python heap peak
(`tracemalloc`) across those three stages.

## Load → quality → P&L per run

| symbols | rows | load s | rows/s | quality s | pnl s | peak MB |
| --- | --- | --- | --- | --- | --- | --- |
| 3 | 3 | 0.0387 | 78 | 0.0361 | 0.0594 | 0.09 |
| 25 | 25 | 0.0400 | 625 | 0.0489 | 0.0396 | 0.12 |
| 100 | 100 | 0.0581 | 1722 | 0.0617 | 0.0465 | 0.23 |

Reading: one run costs ~0.14–0.17 s at every size. The fixed cost is connection setup per
stage (~35–40 ms), not the rows; the rows/s column climbs because that cost is amortised over
more rows. 100 rows is still small.

## Row-by-row vs batch upsert (10,000 rows, one transaction, localhost)

| approach | wall time | rows/s |
| --- | --- | --- |
| one `execute()` per row | 1.22 s | 8,168 |
| one `executemany` upsert of all rows | 0.94 s | 10,637 |

1.3× on loopback. The gap is modest because a local round-trip is ~0.1 ms; the same row-by-row
loop against a database 1 ms away would add ~10 s of round-trips. The loader uses one batch
upsert for that reason.

## What breaks first

1. Provider quota, not compute. Alpha Vantage's free tier allows 25 requests/day. A 3-symbol
   run costs 3 requests, so ~8 runs/day before it must lean on the yfinance fallback. A
   100-symbol run would exhaust the daily quota on its first run, with 75 symbols served by
   yfinance.
2. The fetch loop's rate-limit sleep: `fetchquotes` sleeps 12 s between symbols (5 req/min),
   so 3 symbols ≈ 36 s, 25 ≈ 5 min, 100 ≈ 20 min per run — sequential by design.
3. Postgres is not the bottleneck at these sizes. If this grew, the first changes would be
   partitioning `raw_quotes` by time and/or fetching symbols in parallel.

## Caveats

- Synthetic data; not production. Numbers are for this machine only and will differ on another
  host or over a network.
- API fetch time is not measured — quota-bound, so a live 100-symbol run would not be
  repeatable.
- `tracemalloc` measures the Python heap only, not Postgres memory or container overhead.
