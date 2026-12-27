"""Serper search wrapper that keeps queries valid and retries blocked patterns.

Serper free accounts reject some query patterns with HTTP 400
"Query pattern not allowed for free accounts." Quoted phrases, quoted
domains, and some operator combinations are the usual triggers. This
wrapper sanitises the query, caps result count, and retries a simplified
query so research does not silently drop the search.
"""

from __future__ import annotations

import logging
import re
import time
from typing import Any

from crewai_tools import SerperDevTool
from pydantic import Field
from requests.exceptions import HTTPError, RequestException

from leads_analyzer.pages_read import pages

logger = logging.getLogger(__name__)

MAX_SERPER_RESULTS = 10
RETRY_AFTER = 2  # Seconds.
QUOTE_RE = re.compile(r"[\"“”„‟]")
SITE_RE = re.compile(r"\bsite:([^\s]+)", re.IGNORECASE)
OPERATOR_RE = re.compile(r"\b(?:OR|AND)\b", re.IGNORECASE)
WHITESPACE_RE = re.compile(r"\s+")
BLOCKED_PATTERN_HINTS = (
    "query pattern not allowed",
    "not allowed for free accounts",
)


def sanitize_search_query(query: str) -> str:
    """Normalise a search query without dropping the distinctive terms."""
    text = WHITESPACE_RE.sub(" ", (query or "").strip())
    if not text:
        return ""
    # Keep site:host, but drop a trailing slash or protocol the API may reject.
    def _clean_site(match: re.Match[str]) -> str:
        host = match.group(1).strip().strip("/")
        host = re.sub(r"^https?://", "", host, flags=re.IGNORECASE)
        return f"site:{host}" if host else ""

    text = SITE_RE.sub(_clean_site, text)
    return WHITESPACE_RE.sub(" ", text).strip()


def simplify_blocked_query(query: str) -> str:
    """Drop quotes and boolean operators that free Serper accounts reject."""
    text = sanitize_search_query(query)
    text = QUOTE_RE.sub(" ", text)
    text = OPERATOR_RE.sub(" ", text)
    return WHITESPACE_RE.sub(" ", text).strip()


def query_looks_malformed(query: str) -> bool:
    text = (query or "").strip()
    if not text:
        return True
    if text in {'"', "''", "site:", "OR", "AND"}:
        return True
    return False


def _error_text(exc: BaseException) -> str:
    parts = [str(exc)]
    response = getattr(exc, "response", None)
    if response is not None:
        try:
            parts.append(response.text or "")
        except Exception:
            pass
    return " ".join(parts).lower()


def is_blocked_query_error(exc: BaseException) -> bool:
    text = _error_text(exc)
    if any(hint in text for hint in BLOCKED_PATTERN_HINTS):
        return True
    response = getattr(exc, "response", None)
    status = getattr(response, "status_code", None)
    return status == 400 or "400 client error" in text


class GuardedSerperTool(SerperDevTool):
    """Serper search that sanitises queries and retries a simplified form."""

    n_results: int = Field(default=MAX_SERPER_RESULTS)

    def _run(self, **kwargs: Any) -> Any:
        found = self._try(**kwargs)
        query = str(kwargs.get("search_query") or kwargs.get("query") or "")
        if not query_looks_malformed(query):
            pages.searches.append((query, not (isinstance(found, dict) and found.get("error"))))
            pages.record_search(query, found)
        return found

    def _try(self, **kwargs: Any) -> Any:
        raw_query = kwargs.get("search_query") or kwargs.get("query") or ""
        search_type = kwargs.get("search_type", self.search_type)
        if query_looks_malformed(str(raw_query)):
            return {
                "error": "Search query was empty or malformed; no request was sent.",
                "organic": [],
                "searchParameters": {"q": str(raw_query), "type": search_type},
            }

        cleaned = sanitize_search_query(str(raw_query))
        try:
            try:
                return self._search(cleaned, search_type, kwargs)
            except RequestException as exc:
                if is_blocked_query_error(exc):
                    raise
                time.sleep(RETRY_AFTER)  # A dropped connection often works the second time.
                return self._search(cleaned, search_type, kwargs)
        except (HTTPError, RequestException, ValueError) as exc:
            if not is_blocked_query_error(exc):
                logger.warning("Serper search failed for %r: %s", cleaned, exc)
                return {
                    "error": f"Search failed: {exc}",
                    "organic": [],
                    "searchParameters": {"q": cleaned, "type": search_type},
                }
            simplified = simplify_blocked_query(cleaned)
            if not simplified or simplified == cleaned:
                logger.warning("Serper rejected query %r: %s", cleaned, exc)
                return {
                    "error": (
                        "Search was rejected as a blocked query pattern. "
                        "Retry with simpler unquoted terms."
                    ),
                    "organic": [],
                    "searchParameters": {"q": cleaned, "type": search_type},
                }
            logger.warning(
                "Serper rejected query %r; retrying simplified query %r",
                cleaned,
                simplified,
            )
            try:
                result = self._search(simplified, search_type, kwargs)
                if isinstance(result, dict):
                    result["retried_query"] = simplified
                    result["original_query"] = cleaned
                return result
            except (HTTPError, RequestException, ValueError) as retry_exc:
                logger.warning(
                    "Simplified Serper query %r also failed: %s",
                    simplified,
                    retry_exc,
                )
                return {
                    "error": (
                        "Search failed after simplifying a blocked query. "
                        f"Original: {cleaned}. Retry: {simplified}."
                    ),
                    "organic": [],
                    "searchParameters": {"q": simplified, "type": search_type},
                }

    def _search(self, query: str, search_type: str, kwargs: dict[str, Any]) -> Any:
        n_results = min(int(self.n_results or MAX_SERPER_RESULTS), MAX_SERPER_RESULTS)
        previous = self.n_results
        self.n_results = n_results
        try:
            payload = dict(kwargs)
            payload["search_query"] = query
            payload["search_type"] = search_type
            found = super()._run(**payload)
            pages.add_results(found)
            return found
        finally:
            self.n_results = previous
