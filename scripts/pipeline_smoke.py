"""Run the built image's real data path: Parquet -> Postgres -> P&L report.

CI has no Alpha Vantage key, so extraction is covered by mocked tests. This smoke
runs the code the image actually ships against a service Postgres, so a green build
means the load/transform spine works end to end rather than just that imports resolve.

It resets the holdings table to two known positions, so it asserts exact P&L numbers
instead of whatever the database happened to contain. Refuses to run outside a test
database unless ALLOW_SMOKE_ON_APP_DB=1 is set explicitly.

Set TICKERFLOW_TEST_DB_URL to a disposable database (CI uses the service container).
"""

import os
import sys
import tempfile
from datetime import datetime, timezone

from sqlalchemy import create_engine, text

from tickerflow.extract import save_to_parquet
from tickerflow.load import load_to_postgres
from tickerflow.transform import get_pnl_report


def _reset_holdings(db_url: str) -> None:
    engine = create_engine(db_url)
    try:
        with engine.begin() as conn:
            conn.execute(text("DELETE FROM holdings"))
            conn.execute(
                text(
                    "INSERT INTO holdings (symbol, quantity, avg_cost) VALUES "
                    "('AAPL', 10, 100.0), ('MSFT', 5, 200.0)"
                )
            )
    finally:
        engine.dispose()


def main() -> int:
    db_url = os.environ.get("TICKERFLOW_TEST_DB_URL")
    if not db_url:
        print("FAIL: set TICKERFLOW_TEST_DB_URL to a disposable database", file=sys.stderr)
        return 2

    db_name = db_url.rstrip("/").split("/")[-1]
    if "test" not in db_name and os.environ.get("ALLOW_SMOKE_ON_APP_DB") != "1":
        print(
            f"FAIL: refusing to run against '{db_name}'; "
            "point TICKERFLOW_TEST_DB_URL at a test database",
            file=sys.stderr,
        )
        return 2

    _reset_holdings(db_url)

    fetched_at = datetime.now(timezone.utc).isoformat()
    quotes = [
        {
            "01. symbol": "AAPL",
            "05. price": "110.0",
            "06. volume": "120",
            "symbol_requested": "AAPL",
            "fetched_at": fetched_at,
        },
        {
            "01. symbol": "MSFT",
            "05. price": "180.0",
            "06. volume": "60",
            "symbol_requested": "MSFT",
            "fetched_at": fetched_at,
        },
    ]

    with tempfile.TemporaryDirectory() as tmp_dir:
        path = save_to_parquet(quotes, output_dir=tmp_dir)
        loaded = load_to_postgres(path, db_url)

    if loaded != 2:
        print(f"FAIL: expected 2 rows loaded, got {loaded}", file=sys.stderr)
        return 1

    df = get_pnl_report(db_url)
    prices = dict(zip(df["symbol"], df["current_price"]))
    if prices != {"AAPL": 110.0, "MSFT": 180.0}:
        print(f"FAIL: unexpected latest prices {prices}", file=sys.stderr)
        return 1

    pnl = dict(zip(df["symbol"], df["unrealized_pnl"]))
    expected = {"AAPL": 100.0, "MSFT": -100.0}  # (110-100)*10, (180-200)*5
    if pnl != expected:
        print(f"FAIL: unexpected P&L {pnl}, expected {expected}", file=sys.stderr)
        return 1

    print(f"OK: saved and loaded {loaded} rows; P&L positions={len(df)}")
    print(df.to_string(index=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())