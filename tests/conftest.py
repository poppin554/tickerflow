"""Shared fixtures: a real Postgres with the app schema, re-created per test."""

import os
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

import pytest
from sqlalchemy import create_engine, text

ROOT = Path(__file__).resolve().parents[1]
INIT_SQL = ROOT / "db" / "init.sql"


def _test_db_url() -> str:
    override = os.environ.get("TICKERFLOW_TEST_DB_URL")
    if override:
        return override
    # Fall back to the application's own URL, pointed at a throwaway database
    # so tests never touch the data the pipeline writes.
    from tickerflow.config import load_settings

    parts = urlsplit(load_settings().db_url)
    return urlunsplit(parts._replace(path="/tickerflow_test"))


def _ensure_database(url: str) -> None:
    parts = urlsplit(url)
    dbname = (parts.path or "/postgres").lstrip("/")
    admin_url = urlunsplit(parts._replace(path="/postgres"))
    engine = create_engine(admin_url, isolation_level="AUTOCOMMIT")
    try:
        with engine.connect() as conn:
            exists = conn.execute(
                text("SELECT 1 FROM pg_database WHERE datname = :name"),
                {"name": dbname},
            ).scalar()
            if not exists:
                conn.execute(text(f'CREATE DATABASE "{dbname}"'))
    finally:
        engine.dispose()


@pytest.fixture(scope="session")
def db_url() -> str:
    url = _test_db_url()
    _ensure_database(url)
    return url


@pytest.fixture
def engine(db_url: str):
    """Fresh schema per test: drop, recreate from db/init.sql, empty the tables."""
    eng = create_engine(db_url)
    try:
        with eng.begin() as conn:
            conn.execute(text("DROP TABLE IF EXISTS raw_quotes"))
            conn.execute(text("DROP TABLE IF EXISTS holdings"))
            conn.execute(text(INIT_SQL.read_text(encoding="utf-8")))
            # init.sql seeds the holdings portfolio; tests that need their own
            # rows delete them first (see _seed in test_transform.py).
        yield eng
    finally:
        eng.dispose()
