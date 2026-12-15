"""Retry logic with exponential backoff for HTTP requests.

Provides a decorator for wrapping requests.get() calls to handle transient
network failures, timeouts, and rate limits with exponential backoff.

Configuration:
- 3 attempts maximum
- Exponential backoff: 2s → 4s → 8s (capped at 30s)
- Retry on: Timeout, ConnectionError, 429 Too Many Requests
- Log each retry with backoff duration
"""
import logging

import requests
from tenacity import (
    before_sleep_log,
    retry,
    retry_if_exception,
    stop_after_attempt,
    wait_exponential,
)

logger = logging.getLogger(__name__)


def _should_retry(exception: BaseException) -> bool:
    """Determine if the exception is retryable.

    Retry on:
    - requests.Timeout
    - requests.ConnectionError
    - requests.HTTPError with status 429 (rate limit)
    """
    if isinstance(exception, (requests.Timeout, requests.ConnectionError)):
        return True
    if isinstance(exception, requests.HTTPError):
        if hasattr(exception, "response") and exception.response is not None:
            return exception.response.status_code == 429
    return False


def retry_http_request(func):
    """Decorator to apply exponential backoff retry to HTTP request functions.

    Example:
        @retry_http_request
        def fetch_data(url: str, **kwargs) -> requests.Response:
            return requests.get(url, **kwargs)
    """
    return retry(
        stop=stop_after_attempt(3),
        wait=wait_exponential(multiplier=2, min=2, max=30),
        retry=retry_if_exception(_should_retry),
        before_sleep=before_sleep_log(logger, logging.WARNING),
        reraise=True,
    )(func)
