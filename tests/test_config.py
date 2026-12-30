"""Symbol configuration parsing."""

from tickerflow.config import DEFAULT_SYMBOLS, load_settings, parse_symbols


def test_parse_symbols_trims_and_uppercases():
    assert parse_symbols("aapl, msft ,AMD") == ["AAPL", "MSFT", "AMD"]


def test_parse_symbols_drops_blank_entries():
    assert parse_symbols("AAPL,, MSFT,") == ["AAPL", "MSFT"]
    assert parse_symbols("") == []


def test_load_settings_defaults_to_three_symbols(monkeypatch):
    monkeypatch.setenv("MARKET_API_KEY", "x")
    monkeypatch.delenv("TICKERFLOW_SYMBOLS", raising=False)
    assert load_settings().symbols == parse_symbols(DEFAULT_SYMBOLS)


def test_load_settings_reads_symbols_from_env(monkeypatch):
    monkeypatch.setenv("MARKET_API_KEY", "x")
    monkeypatch.setenv("TICKERFLOW_SYMBOLS", "NVDA, tsla")
    assert load_settings().symbols == ["NVDA", "TSLA"]
