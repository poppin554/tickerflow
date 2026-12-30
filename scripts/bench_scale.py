"""Measure load -> quality -> P&L at 3, 25 and 100 symbols on a real Postgres.

Synthetic quotes (no API calls) so the numbers isolate the Postgres path from
provider rate limits. Run from the repo root with the db container up:

    venv/Scripts/python.exe scripts/bench_scale.py
"""

import statistics
import tempfile
import time
import tracemalloc
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

import pandas as pd
from sqlalchemy import create_engine, text

from tickerflow.config import load_settings
from tickerflow.load import _UPSERT, load_to_postgres
from tickerflow.quality import run_quality_checks
from tickerflow.transform import get_pnl_report

ROOT = Path(__file__).resolve().parents[1]
INIT_SQL = ROOT / "db" / "init.sql"
BENCH_DB = "tickerflow_bench"
SIZES = (3, 25, 100)


def bench_url() -> str:
    parts = urlsplit(load_settings().db_url)
    return urlunsplit(parts._replace(path=f"/{BENCH_DB}"))


def ensure_database(url: str) -> None:
    parts = urlsplit(url)
    admin_url = urlunsplit(parts._replace(path="/postgres"))
    engine = create_engine(admin_url, isolation_level="AUTOCOMMIT")
    try:
        with engine.connect() as conn:
            exists = conn.execute(
                text("SELECT 1 FROM pg_database WHERE datname = :name"),
                {"name": BENCH_DB},
            ).scalar()
            if not exists:
                conn.execute(text(f'CREATE DATABASE "{BENCH_DB}"'))
    finally:
        engine.dispose()


def reset_schema(url: str, symbols: list[str]) -> None:
    """Drop, rebuild from db/init.sql, then seed one holding per symbol."""
    engine = create_engine(url)
    try:
        with engine.begin() as conn:
            conn.execute(text("DROP TABLE IF EXISTS raw_quotes"))
            conn.execute(text("DROP TABLE IF EXISTS holdings"))
            conn.execute(text(INIT_SQL.read_text(encoding="utf-8")))
            conn.execute(text("DELETE FROM holdings"))
            conn.execute(
                text("INSERT INTO holdings (symbol, quantity, avg_cost) VALUES (:s, 10, 100)"),
                [{"s": s} for s in symbols],
            )
    finally:
        engine.dispose()


def landed_file(symbols: list[str], tmp: Path) -> str:
    """A Parquet file in the shape the extract stage writes."""
    fetched_at = datetime.now(timezone.utc).isoformat()
    df = pd.DataFrame(
        [
            {
                "01. symbol": s,
                "symbol_requested": s,
                "05. price": f"{100 + (i % 50)}.25",
                "06. volume": "12345",
                "fetched_at": fetched_at,
            }
            for i, s in enumerate(symbols)
        ]
    )
    path = tmp / f"bench_{len(symbols)}.parquet"
    df.to_parquet(path, index=False)
    return str(path)


def measure_batch(n: int, tmp: Path, repeats: int) -> dict:
    symbols = [f"SYM{i:03d}" for i in range(n)]
    url = bench_url()
    path = landed_file(symbols, tmp)
    samples = []
    for _ in range(repeats):
        reset_schema(url, symbols)
        tracemalloc.start()
        t0 = time.perf_counter()
        loaded = load_to_postgres(path, url)
        t1 = time.perf_counter()
        run_quality_checks(url, expected_symbols=symbols, landed_files=[path])
        t2 = time.perf_counter()
        pnl = get_pnl_report(url)
        t3 = time.perf_counter()
        _, peak = tracemalloc.get_traced_memory()
        tracemalloc.stop()
        assert loaded == n and len(pnl) == n
        samples.append((t1 - t0, t2 - t1, t3 - t2, peak / 1024 / 1024))
    load_s, quality_s, pnl_s, peak_mb = (
        statistics.median(col) for col in zip(*samples)
    )
    return {
        "symbols": n,
        "rows": n,
        "load_s": load_s,
        "rows_per_s": n / load_s if load_s else float("nan"),
        "quality_s": quality_s,
        "pnl_s": pnl_s,
        "peak_mb": peak_mb,
    }


def compare_row_by_row(url: str, rows: int = 10_000) -> dict:
    """Same 10k-row upsert done one execute() per row versus one executemany."""
    reset_schema(url, ["BENCH"])
    start = datetime.now(timezone.utc)
    data = [
        {
            "symbol": "BENCH",
            "price": 100.0 + (i % 100),
            "volume": 1000,
            "fetched_at": start + timedelta(seconds=i),
        }
        for i in range(rows)
    ]
    engine = create_engine(url)
    try:
        with engine.begin() as conn:
            t0 = time.perf_counter()
            for row in data:
                conn.execute(_UPSERT, row)
            row_by_row_s = time.perf_counter() - t0

        reset_schema(url, ["BENCH"])
        with engine.begin() as conn:
            t0 = time.perf_counter()
            conn.execute(_UPSERT, data)
            batch_s = time.perf_counter() - t0
    finally:
        engine.dispose()
    return {
        "rows": rows,
        "row_by_row_s": row_by_row_s,
        "batch_s": batch_s,
        "row_by_row_per_s": rows / row_by_row_s,
        "batch_per_s": rows / batch_s,
    }


def main() -> None:
    url = bench_url()
    ensure_database(url)
    with tempfile.TemporaryDirectory() as tmp:
        print("| symbols | rows | load s | rows/s | quality s | pnl s | peak MB |")
        print("| --- | --- | --- | --- | --- | --- | --- |")
        for n in SIZES:
            r = measure_batch(n, Path(tmp), repeats=3)
            print(
                f"| {r['symbols']} | {r['rows']} | {r['load_s']:.4f} | "
                f"{r['rows_per_s']:.0f} | {r['quality_s']:.4f} | "
                f"{r['pnl_s']:.4f} | {r['peak_mb']:.2f} |"
            )
    c = compare_row_by_row(url)
    print()
    print(
        f"10k-row upsert: row-by-row {c['row_by_row_s']:.2f}s "
        f"({c['row_by_row_per_s']:.0f} rows/s) vs batch {c['batch_s']:.3f}s "
        f"({c['batch_per_s']:.0f} rows/s), {c['row_by_row_s'] / c['batch_s']:.0f}x"
    )


if __name__ == "__main__":
    main()
