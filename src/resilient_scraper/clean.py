"""Data cleaning: whitespace normalization, numeric/currency parsing, deduplication."""

import re

from resilient_scraper.models import DecimalSep, FieldSpec, SiteConfig

_CURRENCY_TOKEN_RE = re.compile(
    r"(?:US\$|R\$|BRL|USD|EUR|GBP|CAD|AUD|[$€£¥])",
    re.IGNORECASE,
)
_ALLOWED_NUMERIC_RE = re.compile(r"^\s*[+-]?\s*[\d.,\s]+$")
_NUMERIC_KEEP_RE = re.compile(r"[^\d.,-]")
_CANONICAL_NUMBER_RE = re.compile(r"^-?\d+(?:\.\d+)?$")
_GROUPED_DOT_RE = re.compile(r"^-?\d{1,3}(?:,\d{3})+(?:\.\d+)?$")
_GROUPED_COMMA_RE = re.compile(r"^-?\d{1,3}(?:\.\d{3})+(?:,\d+)?$")


def normalize_whitespace(text: str) -> str:
    """Collapse internal whitespace runs and trim leading/trailing space."""
    return " ".join(text.replace("\u00a0", " ").split())


def parse_number(raw: str, decimal_sep: DecimalSep) -> float | str | None:
    """Parse a localized number or currency string.

    Returns None for blank values, float on success, or the cleaned string when
    unparseable so validation can report the offending value.
    """
    cleaned = normalize_whitespace(raw)
    if not cleaned:
        return None
    without_currency = _CURRENCY_TOKEN_RE.sub("", cleaned)
    if not _ALLOWED_NUMERIC_RE.match(without_currency):
        return cleaned
    stripped = _NUMERIC_KEEP_RE.sub("", without_currency)
    if not stripped:
        return cleaned

    thousands_sep = "," if decimal_sep == "." else "."
    if thousands_sep in stripped:
        grouped_re = _GROUPED_DOT_RE if decimal_sep == "." else _GROUPED_COMMA_RE
        if not grouped_re.match(stripped):
            return cleaned
        normalized = stripped.replace(thousands_sep, "")
    else:
        normalized = stripped
    if decimal_sep == ",":
        normalized = normalized.replace(",", ".")

    if not _CANONICAL_NUMBER_RE.match(normalized):
        return cleaned
    return float(normalized)


def parse_currency_with_symbol(raw: str, decimal_sep: DecimalSep) -> float | None:
    """Parse a value only when it contains an explicit currency symbol or code."""
    cleaned = normalize_whitespace(raw)
    if not cleaned or not _CURRENCY_TOKEN_RE.search(cleaned):
        return None
    parsed = parse_number(cleaned, decimal_sep)
    if isinstance(parsed, (int, float)) and not isinstance(parsed, bool):
        return float(parsed)
    return None


def _clean_value(raw: str, spec: FieldSpec, decimal_sep: DecimalSep) -> object:
    text = normalize_whitespace(raw)
    if spec.type in ("currency", "number"):
        return parse_number(text, decimal_sep)
    if not text:
        return None
    return text


def clean_rows(
    rows: list[dict[str, str]],
    config: SiteConfig,
    *,
    decimal_sep: DecimalSep | None = None,
) -> list[dict[str, object]]:
    """Clean extracted rows and deduplicate by config.unique_by when configured."""
    effective_sep = config.decimal_sep if decimal_sep is None else decimal_sep
    cleaned_rows: list[dict[str, object]] = []
    seen_keys: set[object] = set()

    for raw_row in rows:
        row: dict[str, object] = {}
        for spec in config.fields:
            raw_val = raw_row.get(spec.name, "")
            row[spec.name] = _clean_value(raw_val, spec, effective_sep)

        if config.unique_by is not None:
            key_val = row.get(config.unique_by)
            if key_val is not None:
                if key_val in seen_keys:
                    continue
                seen_keys.add(key_val)

        cleaned_rows.append(row)
    return cleaned_rows
