"""Quality checks against a real Postgres."""

from datetime import datetime, timedelta, timezone

import pandas as pd
import pytest
from sqlalchemy import text

from tickerflow.quality import QualityCheckError, run_quality_checks

AS_OF = datetime(2026, 12, 1, 12, tzinfo=timezone.utc)


def _db_url(engine) -> str:
    return engine.url.render_as_string(hide_password=False)


def _seed(engine, quotes) -> None:
    with engine.begin() as conn:
        conn.execute(text("DELETE FROM raw_quotes"))
        conn.execute(
            text(
                "INSERT INTO raw_quotes (symbol, price, volume, fetched_at) "
                "VALUES (:s, :p, :v, :f)"
            ),
            quotes,
        )


def _quote(symbol: str, hours_ago: float = 1, price: float = 100.0, volume: int = 10):
    return {
        "s": symbol,
        "p": price,
        "v": volume,
        "f": AS_OF - timedelta(hours=hours_ago),
    }


def test_clean_snapshot_passes_every_check(engine):
    _seed(engine, [_quote("AAPL"), _quote("MSFT")])

    results = run_quality_checks(
        _db_url(engine), expected_symbols=["AAPL", "MSFT"], as_of=AS_OF
    )

    assert all(r.passed for r in results)
    assert {r.check for r in results} == {
        "price_positive",
        "volume_non_negative",
        "freshness",
        "symbol_coverage",
        "symbol_known",
    }


def test_non_positive_price_fails(engine):
    _seed(engine, [_quote("AAPL", price=0.0), _quote("MSFT")])

    with pytest.raises(QualityCheckError, match="price_positive"):
        run_quality_checks(_db_url(engine), expected_symbols=["AAPL", "MSFT"], as_of=AS_OF)


def test_negative_volume_fails(engine):
    _seed(engine, [_quote("AAPL", volume=-5), _quote("MSFT")])

    with pytest.raises(QualityCheckError, match="volume_non_negative"):
        run_quality_checks(_db_url(engine), expected_symbols=["AAPL", "MSFT"], as_of=AS_OF)


def test_stale_latest_quote_fails(engine):
    # Smallest freshness window: the older AAPL row is past it even though a
    # newer MSFT row exists, so the check is per symbol, not on the max alone.
    _seed(engine, [_quote("AAPL", hours_ago=7), _quote("MSFT", hours_ago=1)])

    with pytest.raises(QualityCheckError, match="freshness"):
        run_quality_checks(_db_url(engine), expected_symbols=["AAPL", "MSFT"], as_of=AS_OF)


def test_missing_expected_symbol_fails(engine):
    _seed(engine, [_quote("AAPL")])

    with pytest.raises(QualityCheckError, match="symbol_coverage"):
        run_quality_checks(_db_url(engine), expected_symbols=["AAPL", "MSFT"], as_of=AS_OF)


def test_unexpected_symbol_fails(engine):
    _seed(engine, [_quote("AAPL"), _quote("TSLA")])

    with pytest.raises(QualityCheckError, match="symbol_known"):
        run_quality_checks(_db_url(engine), expected_symbols=["AAPL"], as_of=AS_OF)


def test_landed_file_rows_missing_from_db_fail(engine, tmp_path):
    _seed(engine, [_quote("AAPL")])

    present = AS_OF - timedelta(hours=1)
    missing = AS_OF - timedelta(hours=2)
    landed = tmp_path / "quotes.parquet"
    pd.DataFrame(
        [
            {
                "symbol_requested": "AAPL",
                "05. price": 100.0,
                "06. volume": 10.0,
                "fetched_at": present.isoformat(),
            },
            {
                "symbol_requested": "MSFT",
                "05. price": 200.0,
                "06. volume": 20.0,
                "fetched_at": missing.isoformat(),
            },
        ]
    ).to_parquet(landed)

    with pytest.raises(QualityCheckError, match="landed_vs_loaded"):
        run_quality_checks(
            _db_url(engine),
            expected_symbols=None,
            as_of=AS_OF,
            landed_files=[str(landed)],
        )

    # Seeding the missing key makes the reconciliation pass.
    _seed(engine, [_quote("AAPL"), _quote("MSFT", hours_ago=2)])
    results = run_quality_checks(
        _db_url(engine),
        expected_symbols=None,
        as_of=AS_OF,
        landed_files=[str(landed)],
    )
    assert all(r.passed for r in results)
