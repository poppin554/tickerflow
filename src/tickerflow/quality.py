"""Data-quality checks run between the load and the P&L report.

Each check looks at the latest quote per symbol — the snapshot the P&L query
reads — and compares it against a threshold. All checks run before raising, so
the log shows every failure in one pass instead of one per retry.
"""

import logging
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

import pandas as pd
from sqlalchemy import create_engine, text

logger = logging.getLogger(__name__)

DEFAULT_FRESHNESS_HOURS = 6


class QualityCheckError(RuntimeError):
    """Raised when one or more quality checks fail."""


@dataclass(frozen=True)
class CheckResult:
    check: str
    passed: bool
    detail: str


# The snapshot the P&L reads: newest row per symbol.
_SNAPSHOT = text(
    """
    SELECT DISTINCT ON (symbol) symbol, price, volume, fetched_at
    FROM raw_quotes
    ORDER BY symbol, fetched_at DESC
    """
)

_KEY_EXISTS = text(
    """
    SELECT 1 FROM raw_quotes WHERE symbol = :symbol AND fetched_at = :fetched_at LIMIT 1
    """
)


def _landed_keys(landed_files) -> list[tuple[str, datetime]]:
    keys = []
    for path in landed_files:
        df = pd.read_parquet(path)
        for record in df.to_dict("records"):
            keys.append(
                (record["symbol_requested"], pd.Timestamp(record["fetched_at"]).to_pydatetime())
            )
    return keys


def run_quality_checks(
    db_url: str,
    expected_symbols=None,
    freshness_hours: float = DEFAULT_FRESHNESS_HOURS,
    as_of: datetime | None = None,
    landed_files=None,
) -> list[CheckResult]:
    """Run the checks, log one line each, raise QualityCheckError if any failed."""
    as_of = as_of or datetime.now(timezone.utc)
    engine = create_engine(db_url)
    try:
        with engine.connect() as conn:
            snapshot = {row["symbol"]: row for row in conn.execute(_SNAPSHOT).mappings()}
            landed_keys = _landed_keys(landed_files) if landed_files else []
            missing_keys = [
                f"{symbol}@{fetched_at.isoformat()}"
                for symbol, fetched_at in landed_keys
                if not conn.execute(
                    _KEY_EXISTS, {"symbol": symbol, "fetched_at": fetched_at}
                ).first()
            ]
    finally:
        engine.dispose()

    results: list[CheckResult] = []

    bad_price = sorted(s for s, r in snapshot.items() if r["price"] <= 0)
    results.append(
        CheckResult(
            "price_positive",
            not bad_price,
            "all latest prices > 0" if not bad_price else f"non-positive price for {bad_price}",
        )
    )

    bad_volume = sorted(s for s, r in snapshot.items() if r["volume"] < 0)
    results.append(
        CheckResult(
            "volume_non_negative",
            not bad_volume,
            "all latest volumes >= 0" if not bad_volume else f"negative volume for {bad_volume}",
        )
    )

    stale = sorted(
        s
        for s, r in snapshot.items()
        if as_of - r["fetched_at"] > timedelta(hours=freshness_hours)
    )
    results.append(
        CheckResult(
            "freshness",
            not stale,
            f"all latest quotes within {freshness_hours}h of {as_of.isoformat()}"
            if not stale
            else f"stale quotes (older than {freshness_hours}h) for {stale}",
        )
    )

    if expected_symbols is not None:
        expected = set(expected_symbols)
        missing = sorted(expected - snapshot.keys())
        results.append(
            CheckResult(
                "symbol_coverage",
                not missing,
                "all expected symbols present" if not missing else f"missing symbols {missing}",
            )
        )
        unexpected = sorted(snapshot.keys() - expected)
        results.append(
            CheckResult(
                "symbol_known",
                not unexpected,
                "no unexpected symbols" if not unexpected else f"unexpected symbols {unexpected}",
            )
        )

    if landed_keys:
        results.append(
            CheckResult(
                "landed_vs_loaded",
                not missing_keys,
                f"all {len(landed_keys)} landed rows present in raw_quotes"
                if not missing_keys
                else f"{len(missing_keys)} landed rows missing from raw_quotes: {missing_keys[:5]}",
            )
        )

    for result in results:
        logger.info(
            "quality check %s: %s — %s",
            result.check,
            "PASS" if result.passed else "FAIL",
            result.detail,
        )

    failed = [r for r in results if not r.passed]
    if failed:
        raise QualityCheckError(
            "quality checks failed: " + "; ".join(f"{r.check} ({r.detail})" for r in failed)
        )
    return results
