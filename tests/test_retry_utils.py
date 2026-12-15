"""Tests for retry logic with exponential backoff."""
import time
from unittest.mock import MagicMock, patch

import pytest
import requests

from pipelines.retry_utils import _should_retry, retry_http_request


class TestShouldRetry:
    """Test the retry condition logic."""

    def test_retries_on_timeout(self):
        exc = requests.Timeout("Connection timed out")
        assert _should_retry(exc) is True

    def test_retries_on_connection_error(self):
        exc = requests.ConnectionError("Failed to connect")
        assert _should_retry(exc) is True

    def test_retries_on_429_rate_limit(self):
        response = MagicMock(status_code=429)
        exc = requests.HTTPError(response=response)
        assert _should_retry(exc) is True

    def test_no_retry_on_403(self):
        response = MagicMock(status_code=403)
        exc = requests.HTTPError(response=response)
        assert _should_retry(exc) is False

    def test_no_retry_on_404(self):
        response = MagicMock(status_code=404)
        exc = requests.HTTPError(response=response)
        assert _should_retry(exc) is False

    def test_no_retry_on_500(self):
        response = MagicMock(status_code=500)
        exc = requests.HTTPError(response=response)
        assert _should_retry(exc) is False

    def test_no_retry_on_value_error(self):
        exc = ValueError("Invalid input")
        assert _should_retry(exc) is False


class TestRetryDecorator:
    """Test the retry decorator behavior."""

    def test_succeeds_on_first_attempt(self):
        @retry_http_request
        def fetch():
            return "success"

        result = fetch()
        assert result == "success"

    def test_retries_on_timeout_then_succeeds(self):
        call_count = 0

        @retry_http_request
        def fetch():
            nonlocal call_count
            call_count += 1
            if call_count < 3:
                raise requests.Timeout("Timeout")
            return "success"

        result = fetch()
        assert result == "success"
        assert call_count == 3

    def test_retries_on_connection_error_then_succeeds(self):
        call_count = 0

        @retry_http_request
        def fetch():
            nonlocal call_count
            call_count += 1
            if call_count < 2:
                raise requests.ConnectionError("Connection failed")
            return "success"

        result = fetch()
        assert result == "success"
        assert call_count == 2

    def test_retries_on_429_then_succeeds(self):
        call_count = 0

        @retry_http_request
        def fetch():
            nonlocal call_count
            call_count += 1
            if call_count < 2:
                response = MagicMock(status_code=429)
                raise requests.HTTPError(response=response)
            return "success"

        result = fetch()
        assert result == "success"
        assert call_count == 2

    def test_exhausts_retries_after_3_attempts(self):
        call_count = 0

        @retry_http_request
        def fetch():
            nonlocal call_count
            call_count += 1
            raise requests.Timeout("Persistent timeout")

        with pytest.raises(requests.Timeout):
            fetch()

        assert call_count == 3

    def test_no_retry_on_non_retryable_error(self):
        call_count = 0

        @retry_http_request
        def fetch():
            nonlocal call_count
            call_count += 1
            response = MagicMock(status_code=404)
            raise requests.HTTPError(response=response)

        with pytest.raises(requests.HTTPError):
            fetch()

        assert call_count == 1  # No retry

    def test_exponential_backoff_timing(self):
        """Verify exponential backoff delays: 2s, 4s, 8s (capped at 30s)."""
        call_times = []

        @retry_http_request
        def fetch():
            call_times.append(time.time())
            raise requests.Timeout("Timeout")

        with pytest.raises(requests.Timeout):
            fetch()

        # Should have 3 attempts
        assert len(call_times) == 3

        # Check delays between attempts (with 0.5s tolerance for test overhead)
        if len(call_times) >= 2:
            delay1 = call_times[1] - call_times[0]
            assert 1.5 < delay1 < 2.5, f"First retry delay should be ~2s, got {delay1:.2f}s"

        if len(call_times) >= 3:
            delay2 = call_times[2] - call_times[1]
            assert 3.5 < delay2 < 4.5, f"Second retry delay should be ~4s, got {delay2:.2f}s"

    def test_logs_retry_attempts(self, caplog):
        """Verify that retry attempts are logged."""
        call_count = 0

        @retry_http_request
        def fetch():
            nonlocal call_count
            call_count += 1
            if call_count < 2:
                raise requests.Timeout("Timeout")
            return "success"

        with caplog.at_level("WARNING"):
            fetch()

        # Should log the retry attempt
        assert any("Retrying" in record.message for record in caplog.records)


class TestRetryIntegration:
    """Integration tests with mocked requests."""

    def test_ieso_csv_fetch_with_retry(self):
        """Test that IESO CSV fetch uses retry logic."""
        from pipelines.ieso.source import _fetch_csv

        call_count = 0

        def mock_get(url, timeout):
            nonlocal call_count
            call_count += 1
            if call_count < 2:
                raise requests.Timeout("Timeout")
            response = MagicMock(status_code=200, text="Date,Hour,Nuclear\n2024-01-01,1,10000")
            response.raise_for_status = lambda: None
            return response

        with patch("pipelines.ieso.source.requests.get", side_effect=mock_get):
            result = _fetch_csv("http://fake-url", timeout=30)
            assert result.status_code == 200
            assert call_count == 2

    def test_oeb_fetch_with_retry(self):
        """Test that OEB fetch uses retry logic."""
        from pipelines.oeb.source import _fetch_oeb_page

        call_count = 0

        def mock_get(url, headers, timeout):
            nonlocal call_count
            call_count += 1
            if call_count < 2:
                raise requests.ConnectionError("Connection failed")
            response = MagicMock(status_code=200, content=b"<html></html>")
            response.raise_for_status = lambda: None
            return response

        with patch("pipelines.oeb.source.requests.get", side_effect=mock_get):
            result = _fetch_oeb_page("http://fake-url", {}, timeout=30)
            assert result.status_code == 200
            assert call_count == 2

    def test_ieso_excel_fetch_with_retry(self):
        """Test that IESO Excel fetch uses retry logic."""
        from pipelines.ieso.source import _fetch_excel

        call_count = 0

        def mock_get(url, timeout):
            nonlocal call_count
            call_count += 1
            if call_count < 3:
                response = MagicMock(status_code=429)
                raise requests.HTTPError(response=response)
            response = MagicMock(status_code=200, content=b"excel data")
            response.raise_for_status = lambda: None
            return response

        with patch("pipelines.ieso.source.requests.get", side_effect=mock_get):
            result = _fetch_excel("http://fake-url", timeout=180)
            assert result.status_code == 200
            assert call_count == 3
