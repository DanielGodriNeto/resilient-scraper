"""Tests for cleaning, localized number parsing, deduplication, and validation."""

import pytest

from resilient_scraper.clean import clean_rows, parse_number
from resilient_scraper.errors import ValidationError
from resilient_scraper.models import DecimalSep, FieldSpec, SiteConfig
from resilient_scraper.pipeline import run_pipeline
from resilient_scraper.validate import validate_rows


@pytest.mark.parametrize(
    ("raw", "sep", "expected"),
    [
        ("$1,299.50", ".", 1299.5),
        ("1,299", ".", 1299.0),
        ("R$ 19,90", ",", 19.9),
        ("1.299", ",", 1299.0),
        ("1.299,50", ",", 1299.5),
        ("  -12.50  ", ".", -12.5),
        ("   ", ".", None),
    ],
)
def test_parse_number_localized(raw: str, sep: DecimalSep, expected: float | None) -> None:
    result = parse_number(raw, sep)
    if expected is None:
        assert result is None
    else:
        assert isinstance(result, float)
        assert result == pytest.approx(expected)


def test_clean_rows_whitespace_and_deduplicate() -> None:
    cfg = SiteConfig(
        name="Shop",
        url="https://shop.example",
        item_selector="li",
        fields=(
            FieldSpec(name="name", selector="h3", type="text"),
            FieldSpec(name="price", selector="span", type="currency"),
        ),
        unique_by="name",
        decimal_sep=".",
    )
    raw = [
        {"name": "  Camp\u00a0  Mug  ", "price": "$12.00"},
        {"name": "Camp Mug", "price": "$99.00"},
        {"name": "Steel Pot", "price": "$45.50"},
    ]
    cleaned = clean_rows(raw, cfg)
    assert cleaned == [
        {"name": "Camp Mug", "price": 12.0},
        {"name": "Steel Pot", "price": 45.5},
    ]


def test_validate_rejects_missing_required_and_bad_number() -> None:
    cfg = SiteConfig(
        name="Shop",
        url="https://shop.example",
        item_selector="li",
        fields=(
            FieldSpec(name="name", selector="h3", type="text", required=True),
            FieldSpec(name="price", selector="span", type="currency", required=True),
        ),
        min_items=1,
    )
    rows: list[dict[str, object]] = [{"name": None, "price": "N/A"}]
    result = validate_rows(rows, cfg)
    assert not result.ok
    assert any("missing required field 'name'" in err for err in result.errors)
    assert any("expected currency" in err for err in result.errors)


def test_validate_rejects_min_items_and_excessive_drop() -> None:
    cfg = SiteConfig(
        name="Shop",
        url="https://shop.example",
        item_selector="li",
        fields=(FieldSpec(name="name", selector="h3"),),
        min_items=3,
        max_drop_ratio=0.5,
    )
    rows: list[dict[str, object]] = [{"name": "Item 1"}, {"name": "Item 2"}]
    result = validate_rows(rows, cfg, last_count=10)
    assert not result.ok
    assert any("minimum required is 3" in err for err in result.errors)
    assert any("dropped from 10 to 2" in err for err in result.errors)


@pytest.mark.parametrize(
    "raw",
    ["DFG-101", "SKU 42", "10px", "R$ DFG-101", "10+5", "$10+$2"],
)
def test_parse_number_rejects_alphanumeric_text(raw: str) -> None:
    assert parse_number(raw, ".") == raw


def test_jsonld_uses_dot_decimal_even_when_config_uses_comma() -> None:
    cfg = SiteConfig(
        name="BR Shop",
        url="https://br-shop.example",
        item_selector="li.product",
        fields=(
            FieldSpec(name="name", selector="h3.name", type="text", key=True),
            FieldSpec(
                name="price",
                selector="span.price",
                type="currency",
                jsonld_path="offers.price",
            ),
        ),
        min_items=1,
        decimal_sep=",",
    )
    html = """
<html><head><script type="application/ld+json">
{"@type": "Product", "name": "Caneca", "offers": {"price": 19.90}}
</script></head><body></body></html>
"""
    rows, report = run_pipeline(cfg, html)
    assert report.layer == "jsonld"
    assert rows == [{"name": "Caneca", "price": 19.9}]


@pytest.mark.parametrize(
    ("raw", "sep"),
    [
        ("19.90", ","),
        ("19,90", "."),
        ("1,23", "."),
        ("1,2345", "."),
        ("12,34,567", "."),
        ("1.23", ","),
    ],
)
def test_parse_number_rejects_malformed_thousands_separator(
    raw: str,
    sep: DecimalSep,
) -> None:
    assert parse_number(raw, sep) == raw


def test_jsonld_rejects_comma_decimal_string_instead_of_100x_error() -> None:
    cfg = SiteConfig(
        name="BR Shop",
        url="https://br-shop.example",
        item_selector="li.product",
        fields=(
            FieldSpec(name="name", selector="h3.name", type="text", key=True),
            FieldSpec(
                name="price",
                selector="span.price",
                type="currency",
                jsonld_path="offers.price",
            ),
        ),
        min_items=1,
        decimal_sep=".",
    )
    html = """
<html><head><script type="application/ld+json">
{"@type": "Product", "name": "Caneca", "offers": {"price": "19,90"}}
</script></head><body></body></html>
"""
    with pytest.raises(ValidationError, match="jsonld rejected"):
        run_pipeline(cfg, html)
