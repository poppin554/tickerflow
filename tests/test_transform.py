"""SQL-level tests for the P&L report against a real Postgres."""

from datetime import datetime, timezone

from sqlalchemy import text

from tickerflow.transform import get_pnl_report


def _db_url(engine) -> str:
    # str(engine.url) masks the password in SQLAlchemy 2.x; render it explicitly.
    return engine.url.render_as_string(hide_password=False)


def _ts(hour: int) -> datetime:
    return datetime(2026, 12, 1, hour, tzinfo=timezone.utc)


def _seed(engine, holdings, quotes) -> None:
    with engine.begin() as conn:
        conn.execute(text("DELETE FROM holdings"))
        conn.execute(text("DELETE FROM raw_quotes"))
        conn.execute(
            text("INSERT INTO holdings (symbol, quantity, avg_cost) VALUES (:s, :q, :c)"),
            holdings,
        )
        conn.execute(
            text("INSERT INTO raw_quotes (symbol, price, volume, fetched_at) VALUES (:s, :p, :v, :f)"),
            quotes,
        )


def test_latest_quote_per_symbol_and_pnl_math(engine):
    _seed(
        engine,
        [
            {"s": "AAPL", "q": 10, "c": 100.0},
            {"s": "MSFT", "q": 5, "c": 200.0},
        ],
        [
            {"s": "AAPL", "p": 90.0, "v": 100, "f": _ts(1)},
            {"s": "AAPL", "p": 110.0, "v": 120, "f": _ts(2)},
            {"s": "MSFT", "p": 200.0, "v": 50, "f": _ts(1)},
            {"s": "MSFT", "p": 180.0, "v": 60, "f": _ts(2)},
        ],
    )

    df = get_pnl_report(_db_url(engine))

    assert list(df["symbol"]) == ["AAPL", "MSFT"]  # ordered by unrealized_pnl DESC

    aapl = df[df["symbol"] == "AAPL"].iloc[0]
    assert aapl["current_price"] == 110.0  # newest fetch, not the first
    assert aapl["price_as_of"] == _ts(2)
    assert aapl["unrealized_pnl"] == 100.0
    assert aapl["pnl_percent"] == 10.0

    msft = df[df["symbol"] == "MSFT"].iloc[0]
    assert msft["unrealized_pnl"] == -100.0
    assert msft["pnl_percent"] == -10.0


def test_holding_without_quotes_is_excluded(engine):
    _seed(
        engine,
        [
            {"s": "AAPL", "q": 10, "c": 100.0},
            {"s": "AMD", "q": 1, "c": 10.0},  # no quotes at all
        ],
        [{"s": "AAPL", "p": 110.0, "v": 1, "f": _ts(1)}],
    )

    df = get_pnl_report(_db_url(engine))

    assert list(df["symbol"]) == ["AAPL"]  # INNER JOIN, no fabricated quote


def test_percent_is_rounded_to_two_decimals(engine):
    _seed(
        engine,
        [{"s": "AAPL", "q": 3, "c": 100.0}],
        [{"s": "AAPL", "p": 101.0, "v": 1, "f": _ts(1)}],
    )

    df = get_pnl_report(_db_url(engine))

    # (101 - 100) / 100 * 100 = 1.000 -> 1.0, and a non-round case rounds
    _seed(
        engine,
        [{"s": "MSFT", "q": 1, "c": 333.0}],
        [{"s": "MSFT", "p": 400.0, "v": 1, "f": _ts(3)}],
    )
    df = get_pnl_report(_db_url(engine))
    msft = df[df["symbol"] == "MSFT"].iloc[0]
    assert msft["pnl_percent"] == round((400.0 - 333.0) / 333.0 * 100, 2)
