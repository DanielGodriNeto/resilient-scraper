"""Regression tests for ambiguous currency rejection, failure reports, and CLI logging."""

import json
import logging
from pathlib import Path

import pytest

from resilient_scraper.adaptive import extract_adaptive
from resilient_scraper.cli import main
from resilient_scraper.errors import ValidationError
from resilient_scraper.models import FieldSpec, SiteConfig
from resilient_scraper.pipeline import run_pipeline
from resilient_scraper.state import load_state, site_slug
from resilient_scraper.validate import find_ambiguous_currency_errors


def _shop_config() -> SiteConfig:
    return SiteConfig(
        name="Demo Field Gear",
        url="https://demo-shop.example/catalog",
        item_selector="li.product",
        fields=(
            FieldSpec(name="name", selector="h3.name", type="text", required=True, key=True),
            FieldSpec(name="price", selector="span.price", type="currency", required=True),
            FieldSpec(name="sku", selector="span.sku", type="text", required=True),
        ),
        min_items=3,
        unique_by="sku",
    )


_BASELINE_V1_HTML = """
<html><body><ul class="catalog">
  <li class="product" data-role="item">
    <h3 class="name">Summit Daypack 20L</h3>
    <span class="price">$79.50</span>
    <span class="sku">DFG-101</span>
  </li>
  <li class="product" data-role="item">
    <h3 class="name">Insulated Trail Bottle</h3>
    <span class="price">$24.00</span>
    <span class="sku">DFG-102</span>
  </li>
  <li class="product" data-role="item">
    <h3 class="name">Compact Headlamp 400</h3>
    <span class="price">$34.95</span>
    <span class="sku">DFG-103</span>
  </li>
  <li class="product" data-role="item">
    <h3 class="name">Merino Camp Socks</h3>
    <span class="price">$16.50</span>
    <span class="sku">DFG-104</span>
  </li>
</ul></body></html>
"""


def _adaptive_dual_price_html(old_class: str) -> str:
    return f"""
<html><body><ul class="catalog">
  <li class="product-renamed" data-role="item">
    <h3 class="name">Summit Daypack 20L</h3>
    <span class="{old_class}">$79.50</span>
    <b class="now">$63.60</b>
    <span class="sku">DFG-101</span>
  </li>
  <li class="product-renamed" data-role="item">
    <h3 class="name">Insulated Trail Bottle</h3>
    <span class="{old_class}">$24.00</span>
    <b class="now">$19.20</b>
    <span class="sku">DFG-102</span>
  </li>
  <li class="product-renamed" data-role="item">
    <h3 class="name">Compact Headlamp 400</h3>
    <span class="{old_class}">$34.95</span>
    <b class="now">$27.96</b>
    <span class="sku">DFG-103</span>
  </li>
  <li class="product-renamed" data-role="item">
    <h3 class="name">Merino Camp Socks</h3>
    <span class="{old_class}">$16.50</span>
    <b class="now">$13.20</b>
    <span class="sku">DFG-104</span>
  </li>
</ul></body></html>
"""


def _redesign_dual_price_html(old_class: str, *, same_price: bool = False) -> str:
    if same_price:
        prices = [
            ("$79.50", "$79.50"),
            ("$24.00", "$24.00"),
            ("$34.95", "$34.95"),
            ("$16.50", "$16.50"),
        ]
    else:
        prices = [
            ("$79.50", "$63.60"),
            ("$24.00", "$19.20"),
            ("$34.95", "$27.96"),
            ("$16.50", "$13.20"),
        ]
    return f"""
<html><body><section class="grid-view">
  <article class="card">
    <h2 class="card-title">Summit Daypack 20L</h2>
    <span class="{old_class}">{prices[0][0]}</span>
    <b class="now">{prices[0][1]}</b>
    <em class="item-code">DFG-101</em>
  </article>
  <article class="card">
    <h2 class="card-title">Insulated Trail Bottle</h2>
    <span class="{old_class}">{prices[1][0]}</span>
    <b class="now">{prices[1][1]}</b>
    <em class="item-code">DFG-102</em>
  </article>
  <article class="card">
    <h2 class="card-title">Compact Headlamp 400</h2>
    <span class="{old_class}">{prices[2][0]}</span>
    <b class="now">{prices[2][1]}</b>
    <em class="item-code">DFG-103</em>
  </article>
  <article class="card">
    <h2 class="card-title">Merino Camp Socks</h2>
    <span class="{old_class}">{prices[3][0]}</span>
    <b class="now">{prices[3][1]}</b>
    <em class="item-code">DFG-104</em>
  </article>
</section></body></html>
"""


def _write_shop_toml(path: Path) -> Path:
    path.write_text(
        """
name = "Demo Field Gear"
url = "https://demo-shop.example/catalog"
item = "li.product"
min_items = 4
max_drop_ratio = 0.5
unique_by = "sku"
decimal_sep = "."

[[fields]]
name = "name"
selector = "h3.name"
type = "text"
required = true
key = true

[[fields]]
name = "price"
selector = "span.price"
type = "currency"
required = true

[[fields]]
name = "sku"
selector = "span.sku"
type = "text"
required = true
""",
        encoding="utf-8",
    )
    return path


@pytest.mark.parametrize("old_class", ["list-price", "rrp", "was-price"])
def test_adaptive_rejects_dual_price_and_keeps_state(tmp_path: Path, old_class: str) -> None:
    cfg = _shop_config()
    state_dir = tmp_path / "state"
    _, baseline_report = run_pipeline(cfg, _BASELINE_V1_HTML, state_dir=state_dir)
    assert baseline_report.layer == "css"

    site_dir = state_dir / site_slug(cfg.name)
    state_before = load_state(site_dir / "state.json")
    fp_path = site_dir / "fingerprints.db"

    html = _adaptive_dual_price_html(old_class)
    adaptive_rows, _ = extract_adaptive(html, cfg, fp_path)
    assert adaptive_rows

    with pytest.raises(ValidationError) as exc_info:
        run_pipeline(cfg, html, state_dir=state_dir)

    assert exc_info.value.report is not None
    assert exc_info.value.report.layer == "none"
    assert exc_info.value.report.items == 0
    assert any("ambiguous price" in w for w in exc_info.value.report.warnings)
    assert load_state(site_dir / "state.json") == state_before


@pytest.mark.parametrize("old_class", ["list-price", "rrp", "was-price"])
def test_anchor_rejects_dual_price_and_keeps_state(tmp_path: Path, old_class: str) -> None:
    cfg = _shop_config()
    state_dir = tmp_path / "state"
    run_pipeline(cfg, _BASELINE_V1_HTML, state_dir=state_dir)

    site_dir = state_dir / site_slug(cfg.name)
    state_before = load_state(site_dir / "state.json")

    html = _redesign_dual_price_html(old_class)
    with pytest.raises(ValidationError) as exc_info:
        run_pipeline(cfg, html, state_dir=state_dir)

    assert exc_info.value.report is not None
    assert exc_info.value.report.layer == "none"
    assert exc_info.value.report.items == 0
    if old_class != "was-price":
        assert any("ambiguous price" in w for w in exc_info.value.report.warnings)
    assert load_state(site_dir / "state.json") == state_before


def test_single_price_and_repeated_same_price_are_not_ambiguous() -> None:
    cfg = _shop_config()
    assert (
        find_ambiguous_currency_errors(
            _BASELINE_V1_HTML,
            cfg,
            {"item": "li.product", "name": "h3.name", "price": "span.price", "sku": "span.sku"},
        )
        == ()
    )

    same_price_html = _redesign_dual_price_html("list-price", same_price=True)
    assert (
        find_ambiguous_currency_errors(
            same_price_html,
            cfg,
            {
                "item": "article.card",
                "name": "h2.card-title",
                "price": "b.now",
                "sku": "em.item-code",
            },
        )
        == ()
    )


def test_repair_rejects_dual_price_and_reports_real_llm_calls(tmp_path: Path) -> None:
    cfg = _shop_config()
    state_dir = tmp_path / "state"

    class _DualPriceRepairer:
        def suggest(self, reduced_html: str, config: SiteConfig) -> dict[str, str]:
            del reduced_html, config
            return {
                "item": "article.card",
                "name": "h2.card-title",
                "price": "b.now",
                "sku": "em.item-code",
            }

    html = _redesign_dual_price_html("list-price")
    with pytest.raises(ValidationError) as exc_info:
        run_pipeline(cfg, html, state_dir=state_dir, repairer=_DualPriceRepairer())

    report = exc_info.value.report
    assert report is not None
    assert report.layer == "none"
    assert report.items == 0
    assert report.llm_calls == 1
    assert any("ambiguous price" in w for w in report.warnings)


def test_cli_writes_failure_report_and_preserves_previous_output(tmp_path: Path) -> None:
    cfg_path = _write_shop_toml(tmp_path / "shop.toml")
    v1_path = tmp_path / "v1.html"
    v1_path.write_text(_BASELINE_V1_HTML, encoding="utf-8")
    dual_path = tmp_path / "dual.html"
    dual_path.write_text(_redesign_dual_price_html("list-price"), encoding="utf-8")

    out_csv = tmp_path / "out.csv"
    state_dir = tmp_path / "state"
    r1_path = tmp_path / "r1.json"
    r2_path = tmp_path / "r2.json"

    assert (
        main(
            [
                "--config",
                str(cfg_path),
                "--input",
                str(v1_path),
                "--out",
                str(out_csv),
                "--state-dir",
                str(state_dir),
                "--report",
                str(r1_path),
            ]
        )
        == 0
    )
    csv_before = out_csv.read_text(encoding="utf-8")
    state_before = (state_dir / "demo-field-gear" / "state.json").read_text(encoding="utf-8")

    exit_code = main(
        [
            "--config",
            str(cfg_path),
            "--input",
            str(dual_path),
            "--out",
            str(out_csv),
            "--state-dir",
            str(state_dir),
            "--report",
            str(r2_path),
        ]
    )
    assert exit_code == 1
    assert out_csv.read_text(encoding="utf-8") == csv_before
    assert (state_dir / "demo-field-gear" / "state.json").read_text(
        encoding="utf-8"
    ) == state_before

    report_data = json.loads(r2_path.read_text(encoding="utf-8"))
    assert report_data["layer"] == "none"
    assert report_data["items"] == 0
    assert report_data["llm_calls"] == 0
    assert any("ambiguous price" in msg for msg in report_data["warnings"])

    scrapling_logger = logging.getLogger("scrapling")
    assert scrapling_logger.level == logging.CRITICAL
    assert scrapling_logger.propagate is False
