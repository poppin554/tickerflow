from unittest.mock import Mock, patch

import pandas as pd
import pytest
import requests

from tickerflow.extract import (
    RateLimitError,
    fetch_quote,
    fetch_quote_with_fallback,
    fetchquotes,
    save_to_parquet,
)


def test_fetch_quote_success():
    fake_response = Mock()
    fake_response.status_code = 200
    fake_response.json.return_value = {
        "Global Quote": {"01. symbol": "AMD", "05. price": "494.95"}
    }
    fake_response.raise_for_status = Mock()

    with patch("tickerflow.extract.requests.get", return_value=fake_response):
        result = fetch_quote("AMD", api_key="fake_key_for_testing")

    assert result["01. symbol"] == "AMD"
    assert result["05. price"] == "494.95"


def test_fetch_quote_raises_on_rate_limit():
    fake_response = Mock()
    fake_response.status_code = 200
    fake_response.json.return_value = {"Information": "rate limit exceeded"}
    fake_response.raise_for_status = Mock()

    with patch("tickerflow.extract.requests.get", return_value=fake_response):
        with pytest.raises(RateLimitError):
            fetch_quote("AMD", api_key="fake_key_for_testing")


def test_fallback_to_yfinance_on_rate_limit():
    with patch("tickerflow.extract.fetch_quote", side_effect=RateLimitError("rate limit hit")):
        with patch(
            "tickerflow.extract.fetch_quote_yfinance",
            return_value={"01. symbol": "AMD", "05. price": "500.00"},
        ) as mock_yf:
            result = fetch_quote_with_fallback("AMD", api_key="fake_key")

    mock_yf.assert_called_once_with("AMD")
    assert result["01. symbol"] == "AMD"


def test_fetch_quote_does_not_retry_or_fall_back_on_client_error():
    """A 4xx is permanent: retrying won't fix it and yfinance won't have the key either."""
    bad_response = Mock()
    bad_response.status_code = 401
    bad_response.raise_for_status.side_effect = requests.exceptions.HTTPError("401 unauthorized")

    with patch("tickerflow.extract.requests.get", return_value=bad_response) as mock_get, patch(
        "tickerflow.extract.fetch_quote_yfinance"
    ) as mock_yf:
        result = fetch_quote_with_fallback("AAPL", api_key="bad_key")

    assert result == {}
    assert mock_get.call_count == 1  # no retry
    mock_yf.assert_not_called()  # no silent fallback on a rejected key


def test_fetch_quote_retries_then_succeeds():
    success = Mock()
    success.status_code = 200
    success.json.return_value = {"Global Quote": {"01. symbol": "AAPL", "05. price": "231.50"}}
    success.raise_for_status = Mock()

    with patch(
        "tickerflow.extract.requests.get",
        side_effect=[requests.exceptions.Timeout("boom"), success],
    ) as mock_get, patch("tickerflow.extract.sleep", return_value=None):
        result = fetch_quote("AAPL", api_key="fake_key", max_retries=3)

    assert result["05. price"] == "231.50"
    assert mock_get.call_count == 2


def test_save_to_parquet_writes_a_file_the_loader_can_read(tmp_path):
    quotes = [
        {
            "01. symbol": "AAPL",
            "05. price": "110.0",
            "06. volume": "120",
            "symbol_requested": "AAPL",
        }
    ]

    path = save_to_parquet(quotes, output_dir=str(tmp_path))

    assert path
    df = pd.read_parquet(path)
    assert len(df) == 1
    assert df.iloc[0]["05. price"] == "110.0"


def test_fetchquotes_skips_failed_symbols_and_stamps_the_rest():
    quotes = {"AAPL": {"05. price": "110.0", "06. volume": "120"}}

    def fake_fetch(symbol, api_key):
        return quotes.get(symbol, {})

    with patch(
        "tickerflow.extract.fetch_quote_with_fallback", side_effect=fake_fetch
    ), patch("tickerflow.extract.sleep", return_value=None):
        results = fetchquotes(["AAPL", "MSFT"], api_key="fake_key")

    assert len(results) == 1
    assert results[0]["symbol_requested"] == "AAPL"
    assert results[0]["05. price"] == "110.0"
    assert results[0]["fetched_at"]