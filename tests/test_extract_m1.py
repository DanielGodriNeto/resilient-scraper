"""Tests for Layer 1 (JSON-LD) and Layer 2 (CSS) extraction."""

from resilient_scraper.clean import clean_rows
from resilient_scraper.css_extract import extract_css
from resilient_scraper.jsonld import extract_jsonld
from resilient_scraper.models import FieldSpec, SiteConfig
from resilient_scraper.pipeline import run_pipeline
from resilient_scraper.validate import validate_rows


def _sample_config() -> SiteConfig:
    return SiteConfig(
        name="Shop",
        url="https://shop.example",
        item_selector="li.product",
        fields=(
            FieldSpec(name="name", selector="h3.name", type="text", key=True, jsonld_path="name"),
            FieldSpec(
                name="price",
                selector="span.price",
                type="currency",
                jsonld_path="offers.price",
            ),
            FieldSpec(
                name="link",
                selector="a.link",
                type="url",
                required=False,
                jsonld_path="url",
            ),
        ),
        min_items=1,
    )


def test_jsonld_single_object_nested_path() -> None:
    html = """
<html><head>
<script type="application/ld+json">
{
  "@context": "https://schema.org",
  "@type": "Product",
  "name": "Trail Kettle",
  "url": "https://shop.example/p/kettle",
  "offers": {"@type": "Offer", "price": "49.90"}
}
</script>
</head><body></body></html>
"""
    cfg = _sample_config()
    raw = extract_jsonld(html, cfg)
    cleaned = clean_rows(raw, cfg)
    assert validate_rows(cleaned, cfg).ok
    assert cleaned == [
        {"name": "Trail Kettle", "price": 49.9, "link": "https://shop.example/p/kettle"}
    ]


def test_jsonld_list_and_graph() -> None:
    html = """
<html><head>
<script type="application/ld+json">
[
  {"@type": "Product", "name": "Mug", "offers": {"price": "12.00"}},
  {"@type": "Organization", "name": "Ignore Me"}
]
</script>
<script type="application/ld+json">
{
  "@graph": [
    {"@type": "Product", "name": "Flask", "offers": [{"price": "28.50"}]}
  ]
}
</script>
</head><body></body></html>
"""
    cfg = _sample_config()
    rows = clean_rows(extract_jsonld(html, cfg), cfg)
    assert rows == [
        {"name": "Mug", "price": 12.0, "link": None},
        {"name": "Flask", "price": 28.5, "link": None},
    ]


def test_malformed_jsonld_falls_back_to_css() -> None:
    html = """
<html><head>
<script type="application/ld+json">{bad json</script>
</head><body>
<ul>
  <li class="product">
    <h3 class="name">Lantern</h3>
    <span class="price">$35.00</span>
    <a class="link" href="/p/lantern">View</a>
  </li>
</ul>
</body></html>
"""
    cfg = _sample_config()
    rows, report = run_pipeline(cfg, html)
    assert report.layer == "css"
    assert report.llm_calls == 0
    assert rows == [{"name": "Lantern", "price": 35.0, "link": "/p/lantern"}]


def test_invalid_jsonld_falls_back_to_css_with_warning() -> None:
    html = """
<html><head>
<script type="application/ld+json">
{"@type": "Product", "name": "Incomplete"}
</script>
</head><body>
<ul>
  <li class="product">
    <h3 class="name">Complete Item</h3>
    <span class="price">$19.95</span>
  </li>
</ul>
</body></html>
"""
    cfg = _sample_config()
    rows, report = run_pipeline(cfg, html)
    assert report.layer == "css"
    assert report.warnings
    assert "jsonld rejected" in report.warnings[0]
    assert rows == [{"name": "Complete Item", "price": 19.95, "link": None}]


def test_css_saved_selectors_override_and_optional_field() -> None:
    html = """
<html><body>
<div class="card">
  <h2 class="title">Compass</h2>
  <strong class="amt">$14.25</strong>
</div>
</body></html>
"""
    cfg = _sample_config()
    overrides = {"item": "div.card", "name": "h2.title", "price": "strong.amt"}
    rows = clean_rows(extract_css(html, cfg, selectors=overrides), cfg)
    assert rows == [{"name": "Compass", "price": 14.25, "link": None}]


def test_css_url_field_prefers_href_over_text() -> None:
    html = """
<html><body>
<ul>
  <li class="product">
    <h3 class="name">Tarp</h3>
    <span class="price">$40.00</span>
    <a class="link" href="/p/tarp">Read more</a>
  </li>
  <li class="product">
    <h3 class="name">Pegs</h3>
    <span class="price">$9.00</span>
    <a class="link" href="   ">https://shop.example/p/pegs</a>
  </li>
</ul>
</body></html>
"""
    cfg = _sample_config()
    rows = clean_rows(extract_css(html, cfg), cfg)
    assert rows == [
        {"name": "Tarp", "price": 40.0, "link": "/p/tarp"},
        {"name": "Pegs", "price": 9.0, "link": "https://shop.example/p/pegs"},
    ]
