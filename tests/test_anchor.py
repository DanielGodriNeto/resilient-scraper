"""Tests for Layer 4 known-value anchoring."""

from resilient_scraper.anchor import extract_anchored
from resilient_scraper.clean import clean_rows
from resilient_scraper.models import FieldSpec, SiteConfig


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


def _known_rows() -> list[dict[str, object]]:
    return [
        {"name": "Summit Daypack 20L", "price": 79.50, "sku": "DFG-101"},
        {"name": "Insulated Trail Bottle", "price": 24.00, "sku": "DFG-102"},
        {"name": "Compact Headlamp 400", "price": 34.95, "sku": "DFG-103"},
        {"name": "Merino Camp Socks", "price": 16.50, "sku": "DFG-104"},
    ]


def test_anchor_recovers_v2_with_changed_price_and_new_product() -> None:
    config = _shop_config()
    html = """
<html><body><section class="grid-view">
  <article class="card">
    <h2 class="card-title">Summit Daypack 20L</h2>
    <strong class="amount">$79.50</strong>
    <em class="item-code">DFG-101</em>
  </article>
  <article class="card">
    <h2 class="card-title">Insulated Trail Bottle</h2>
    <strong class="amount">$29.00</strong>
    <em class="item-code">DFG-102</em>
  </article>
  <article class="card">
    <h2 class="card-title">Compact Headlamp 400</h2>
    <strong class="amount">$34.95</strong>
    <em class="item-code">DFG-103</em>
  </article>
  <article class="card">
    <h2 class="card-title">Merino Camp Socks</h2>
    <strong class="amount">$16.50</strong>
    <em class="item-code">DFG-104</em>
  </article>
  <article class="card">
    <h2 class="card-title">Titanium Camp Mug</h2>
    <strong class="amount">$19.99</strong>
    <em class="item-code">DFG-105</em>
  </article>
</section></body></html>
"""
    raw_rows, deduced = extract_anchored(html, config, _known_rows())
    assert deduced["item"] == "article.card"
    cleaned = clean_rows(raw_rows, config)
    assert len(cleaned) == 5
    by_sku = {row["sku"]: row for row in cleaned}
    assert by_sku["DFG-102"]["price"] == 29.00
    assert by_sku["DFG-105"] == {
        "name": "Titanium Camp Mug",
        "price": 19.99,
        "sku": "DFG-105",
    }


def test_anchor_refuses_when_too_few_known_values_match() -> None:
    config = _shop_config()
    html = """
<html><body><section class="grid-view">
  <article class="card">
    <h2 class="card-title">Summit Daypack 20L</h2>
    <strong class="amount">$79.50</strong>
    <em class="item-code">DFG-101</em>
  </article>
  <article class="card">
    <h2 class="card-title">Brand New Tent</h2>
    <strong class="amount">$199.00</strong>
    <em class="item-code">DFG-201</em>
  </article>
</section></body></html>
"""
    rows, deduced = extract_anchored(html, config, _known_rows())
    assert rows == []
    assert deduced == {}


def test_anchor_ignores_repeated_key_in_footer_and_nav() -> None:
    config = _shop_config()
    html = """
<html><body>
  <nav class="menu"><a class="nav-link" href="/pack">Summit Daypack 20L</a></nav>
  <section class="grid-view">
    <article class="card">
      <h2 class="card-title">Summit Daypack 20L</h2>
      <strong class="amount">$79.50</strong>
      <em class="item-code">DFG-101</em>
    </article>
    <article class="card">
      <h2 class="card-title">Insulated Trail Bottle</h2>
      <strong class="amount">$24.00</strong>
      <em class="item-code">DFG-102</em>
    </article>
    <article class="card">
      <h2 class="card-title">Compact Headlamp 400</h2>
      <strong class="amount">$34.95</strong>
      <em class="item-code">DFG-103</em>
    </article>
    <article class="card">
      <h2 class="card-title">Merino Camp Socks</h2>
      <strong class="amount">$16.50</strong>
      <em class="item-code">DFG-104</em>
    </article>
  </section>
  <footer class="site-footer">
    <span class="highlight">Summit Daypack 20L</span>
  </footer>
</body></html>
"""
    raw_rows, deduced = extract_anchored(html, config, _known_rows())
    assert deduced["item"] == "article.card"
    cleaned = clean_rows(raw_rows, config)
    assert len(cleaned) == 4


def test_anchor_refuses_strikethrough_old_price_beside_new_price() -> None:
    config = _shop_config()
    html = """
<html><body><section class="grid-view">
  <article class="card">
    <h2 class="card-title">Summit Daypack 20L</h2>
    <del class="was-price">$79.50</del>
    <strong class="amount">$89.00</strong>
    <em class="item-code">DFG-101</em>
  </article>
  <article class="card">
    <h2 class="card-title">Insulated Trail Bottle</h2>
    <del class="was-price">$24.00</del>
    <strong class="amount">$28.00</strong>
    <em class="item-code">DFG-102</em>
  </article>
  <article class="card">
    <h2 class="card-title">Compact Headlamp 400</h2>
    <del class="was-price">$34.95</del>
    <strong class="amount">$39.00</strong>
    <em class="item-code">DFG-103</em>
  </article>
  <article class="card">
    <h2 class="card-title">Merino Camp Socks</h2>
    <del class="was-price">$16.50</del>
    <strong class="amount">$19.00</strong>
    <em class="item-code">DFG-104</em>
  </article>
</section></body></html>
"""
    rows, deduced = extract_anchored(html, config, _known_rows())
    assert rows == []
    assert deduced == {}


def test_anchor_refuses_tied_field_selectors() -> None:
    config = _shop_config()
    html = """
<html><body><section class="grid-view">
  <article class="card">
    <h2 class="card-title">Summit Daypack 20L</h2>
    <span class="p-a">$79.50</span>
    <span class="p-b">$79.50</span>
    <em class="item-code">DFG-101</em>
  </article>
  <article class="card">
    <h2 class="card-title">Insulated Trail Bottle</h2>
    <span class="p-a">$24.00</span>
    <span class="p-b">$24.00</span>
    <em class="item-code">DFG-102</em>
  </article>
  <article class="card">
    <h2 class="card-title">Compact Headlamp 400</h2>
    <span class="p-a">$34.95</span>
    <span class="p-b">$34.95</span>
    <em class="item-code">DFG-103</em>
  </article>
  <article class="card">
    <h2 class="card-title">Merino Camp Socks</h2>
    <span class="p-a">$16.50</span>
    <span class="p-b">$16.50</span>
    <em class="item-code">DFG-104</em>
  </article>
</section></body></html>
"""
    rows, deduced = extract_anchored(html, config, _known_rows())
    assert rows == []
    assert deduced == {}


def test_anchor_groups_cards_with_extra_modifier_classes() -> None:
    config = _shop_config()
    html = """
<html><body><section class="grid-view">
  <article class="card">
    <h2 class="card-title">Summit Daypack 20L</h2>
    <strong class="amount">$79.50</strong>
    <em class="item-code">DFG-101</em>
  </article>
  <article class="card featured">
    <h2 class="card-title">Insulated Trail Bottle</h2>
    <strong class="amount">$24.00</strong>
    <em class="item-code">DFG-102</em>
  </article>
  <article class="card">
    <h2 class="card-title">Compact Headlamp 400</h2>
    <strong class="amount">$34.95</strong>
    <em class="item-code">DFG-103</em>
  </article>
  <article class="card featured">
    <h2 class="card-title">Merino Camp Socks</h2>
    <strong class="amount">$16.50</strong>
    <em class="item-code">DFG-104</em>
  </article>
</section></body></html>
"""
    raw_rows, deduced = extract_anchored(html, config, _known_rows())
    assert deduced["item"] == "article.card"
    cleaned = clean_rows(raw_rows, config)
    assert len(cleaned) == 4


def test_tree_position_distinguishes_identical_siblings() -> None:
    from scrapling.parser import Selector

    from resilient_scraper.adaptive import tree_position

    doc = Selector('<html><body><div class="spacer"></div><div class="spacer"></div></body></html>')
    spacers = doc.css("div.spacer")
    assert len(spacers) == 2
    assert tree_position(spacers[0]) != tree_position(spacers[1])
