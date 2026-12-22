import logging

import pandas as pd
from sqlalchemy import create_engine, text

logger = logging.getLogger(__name__)  # module level logger so logs identify which module generated what.

# Business key is (symbol, fetched_at): one row per fetch event. Re-loading the same
# landed file conflicts on every row, so the load upserts instead of appending. A
# corrected value for an existing event overwrites it; a new fetch has a new
# fetched_at and inserts normally.
_UPSERT = text(
    """
    INSERT INTO raw_quotes (symbol, price, volume, fetched_at)
    VALUES (:symbol, :price, :volume, :fetched_at)
    ON CONFLICT ON CONSTRAINT raw_quotes_symbol_fetched_at_key
    DO UPDATE SET price = EXCLUDED.price,
                  volume = EXCLUDED.volume
    """
)

# Per-symbol watermark: the newest fetched_at already stored for each symbol.
# Per symbol rather than table-wide, so a late or retried fetch for one symbol is
# not dropped just because another symbol has already advanced the global maximum.
_WATERMARK = text(
    "SELECT symbol, MAX(fetched_at) FROM raw_quotes GROUP BY symbol"
)


def _as_int(value) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        pass
    try:
        # yfinance returns volume as "123.0"; int() alone would drop it to 0
        return int(float(value))
    except (TypeError, ValueError):
        return 0


def load_to_postgres(filepath: str, db_url: str, table_name: str = "raw_quotes", force: bool = False):
    """Upsert a landed Parquet file into raw_quotes.

    Incremental by default: rows at or before the stored MAX(fetched_at) for their
    symbol are skipped, so re-running the same 6-hourly window is a no-op. Pass
    force=True to reprocess a file wholesale (backfill or a corrected value).
    """
    df = pd.read_parquet(filepath)
    rows = [
        {
            "symbol": record["symbol_requested"],
            "price": float(record["05. price"]),
            "volume": _as_int(record["06. volume"]),
            "fetched_at": pd.Timestamp(record["fetched_at"]).to_pydatetime(),
        }
        for record in df.to_dict("records")
    ]

    engine = create_engine(db_url)
    try:
        with engine.begin() as conn:
            if not force:
                watermarks = dict(conn.execute(_WATERMARK).all())
                before = len(rows)
                rows = [
                    r for r in rows
                    if r["symbol"] not in watermarks or r["fetched_at"] > watermarks[r["symbol"]]
                ]
                if before != len(rows):
                    logger.info("Watermark skipped %d row(s) at or before the stored max", before - len(rows))
            if rows:
                conn.execute(_UPSERT, rows)
            logger.info("Loaded %d rows into %s (upsert)", len(rows), table_name)
            return len(rows)
    except Exception:
        logger.exception("Failed to load %s into %s", filepath, table_name)
        raise
    finally:
        engine.dispose()
