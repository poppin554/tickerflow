"""Load-path tests: watermark, upsert on the business key, volume coercion."""

import pandas as pd
from sqlalchemy import text

from tickerflow.load import load_to_postgres


def _record(symbol, price, volume, fetched_at):
    return {
        "05. price": str(price),
        "06. volume": str(volume),
        "symbol_requested": symbol,
        "fetched_at": fetched_at,
    }


def _write_parquet(path, records):
    pd.DataFrame(records).to_parquet(path, index=False)
    return str(path)


def _counts(engine):
    with engine.connect() as conn:
        return conn.execute(
            text("SELECT count(*), count(DISTINCT (symbol, fetched_at)) FROM raw_quotes")
        ).one()


def _db_url(engine) -> str:
    # str(engine.url) masks the password in SQLAlchemy 2.x, which would hand
    # psycopg2 a dead DSN; render it explicitly instead.
    return engine.url.render_as_string(hide_password=False)


def test_load_inserts_and_watermark_skips_the_same_file(engine, tmp_path):
    path = _write_parquet(
        tmp_path / "quotes.parquet",
        [_record("AAPL", 110.0, 120, "2026-12-01T02:00:00+00:00")],
    )

    assert load_to_postgres(path, _db_url(engine)) == 1
    assert tuple(_counts(engine)) == (1, 1)

    # Re-running the identical 6-hourly window must be a no-op, not a duplicate.
    assert load_to_postgres(path, _db_url(engine)) == 0
    assert tuple(_counts(engine)) == (1, 1)


def test_load_force_updates_the_same_business_key(engine, tmp_path):
    first = _write_parquet(
        tmp_path / "first.parquet",
        [_record("AAPL", 110.0, 120, "2026-12-01T02:00:00+00:00")],
    )
    load_to_postgres(first, _db_url(engine))

    corrected = _write_parquet(
        tmp_path / "corrected.parquet",
        [_record("AAPL", 999.0, 7, "2026-12-01T02:00:00+00:00")],
    )
    assert load_to_postgres(corrected, _db_url(engine), force=True) == 1

    with engine.connect() as conn:
        price, volume = conn.execute(
            text("SELECT price, volume FROM raw_quotes WHERE symbol = 'AAPL'")
        ).one()

    assert (price, volume) == (999.0, 7)
    assert _counts(engine)[0] == 1  # updated, not duplicated


def test_load_coerces_volume_to_integer(engine, tmp_path):
    path = _write_parquet(
        tmp_path / "quotes.parquet",
        [_record("MSFT", 180.0, "123.0", "2026-12-01T03:00:00+00:00")],
    )

    load_to_postgres(path, _db_url(engine))

    with engine.connect() as conn:
        volume = conn.execute(
            text("SELECT volume, pg_typeof(volume) FROM raw_quotes WHERE symbol = 'MSFT'")
        ).one()

    assert volume[0] == 123
    assert volume[1] == "integer"


def test_load_then_report_end_to_end(engine, tmp_path):
    """The pipeline's real spine: land a file, load it, read the P&L back."""
    from tickerflow.transform import get_pnl_report

    path = _write_parquet(
        tmp_path / "quotes.parquet",
        [
            _record("AAPL", 110.0, 120, "2026-12-01T02:00:00+00:00"),
            _record("MSFT", 180.0, 60, "2026-12-01T02:00:00+00:00"),
        ],
    )

    assert load_to_postgres(path, _db_url(engine)) == 2

    df = get_pnl_report(_db_url(engine))

    # init.sql seeds AMD/AAPL/MSFT; AMD has no quotes, so it must not appear.
    assert set(df["symbol"]) == {"AAPL", "MSFT"}
    prices = dict(zip(df["symbol"], df["current_price"]))
    assert prices == {"AAPL": 110.0, "MSFT": 180.0}
    assert tuple(_counts(engine)) == (2, 2)
