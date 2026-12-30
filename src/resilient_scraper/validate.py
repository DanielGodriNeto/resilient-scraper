"""Row validation: required fields, numeric types, minimum count, drift, and price ambiguity."""

import math

from scrapling.parser import Selector

from resilient_scraper.clean import normalize_whitespace, parse_currency_with_symbol, parse_number
from resilient_scraper.models import SiteConfig, ValidationResult

_NOISE_TAGS = frozenset({"script", "style", "noscript", "template", "svg", "head", "meta", "link"})


def _is_missing(value: object) -> bool:
    return value is None or (isinstance(value, str) and not value.strip())


def _is_valid_number(value: object) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def _has_distinct_currency_leaf(
    item: Selector,
    chosen_value: float,
    decimal_sep: str,
) -> bool:
    sep = "," if decimal_sep == "," else "."
    for elem in item.below_elements:
        if elem.tag.lower() in _NOISE_TAGS:
            continue
        if list(elem.below_elements):
            continue
        candidate = parse_currency_with_symbol(str(elem.get_all_text()), sep)
        if candidate is not None and not math.isclose(candidate, chosen_value, abs_tol=1e-6):
            return True
    return False


def find_ambiguous_currency_errors(
    html: str,
    config: SiteConfig,
    selectors: dict[str, str],
) -> tuple[str, ...]:
    """Reject currency fields when most items contain another distinct currency leaf value."""
    currency_specs = [spec for spec in config.fields if spec.type == "currency"]
    if not currency_specs:
        return ()

    document = Selector(html)
    item_selector = selectors.get("item", config.item_selector)
    items = document.css(item_selector)
    if not items:
        return ()

    errors: list[str] = []
    for spec in currency_specs:
        field_selector = selectors.get(spec.name, spec.selector)
        ambiguous_count = 0
        for item in items:
            matches = item.css(field_selector)
            if not matches:
                continue
            chosen_raw = normalize_whitespace(str(matches[0].get_all_text()))
            chosen_val = parse_number(chosen_raw, config.decimal_sep)
            if not _is_valid_number(chosen_val):
                continue
            if _has_distinct_currency_leaf(item, float(chosen_val), config.decimal_sep):
                ambiguous_count += 1
        if ambiguous_count * 2 > len(items):
            errors.append(
                f"ambiguous price for field '{spec.name}': multiple distinct currency values "
                f"found in {ambiguous_count}/{len(items)} items"
            )
    return tuple(errors)


def validate_rows(
    rows: list[dict[str, object]],
    config: SiteConfig,
    last_count: int | None = None,
) -> ValidationResult:
    """Validate cleaned rows against schema, minimum count, and last good count."""
    errors: list[str] = []

    if len(rows) < config.min_items:
        errors.append(f"found {len(rows)} items, minimum required is {config.min_items}")

    if last_count is not None and last_count > 0:
        drop_ratio = (last_count - len(rows)) / last_count
        if drop_ratio > config.max_drop_ratio:
            errors.append(
                f"item count dropped from {last_count} to {len(rows)} "
                f"({drop_ratio:.1%} > max {config.max_drop_ratio:.1%})"
            )

    for row_idx, row in enumerate(rows, start=1):
        for spec in config.fields:
            value = row.get(spec.name)
            if _is_missing(value):
                if spec.required:
                    errors.append(f"row {row_idx}: missing required field '{spec.name}'")
                continue
            if spec.type in ("currency", "number") and not _is_valid_number(value):
                errors.append(
                    f"row {row_idx}: field '{spec.name}' expected {spec.type}, got {value!r}"
                )

    return ValidationResult(ok=len(errors) == 0, errors=tuple(errors))
