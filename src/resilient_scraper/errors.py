"""Typed exception hierarchy for resilient_scraper."""

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from resilient_scraper.models import RunReport


class ScraperError(Exception):
    """Base error mapped to a non-zero CLI exit code."""


class ConfigError(ScraperError):
    """Raised when a site TOML configuration is missing or invalid."""


class FetchError(ScraperError):
    """Raised when fetching a page fails or is disallowed."""


class ValidationError(ScraperError):
    """Raised when extracted rows fail schema, count, or drift validation."""

    def __init__(self, message: str, *, report: RunReport | None = None) -> None:
        super().__init__(message)
        self.report = report


class RepairError(ScraperError):
    """Raised when an optional repair command fails or returns invalid selectors."""
