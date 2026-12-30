"""Tests for TOML site configuration loading and validation."""

from pathlib import Path

import pytest

from resilient_scraper.config import load_config
from resilient_scraper.errors import ConfigError


def _write_toml(tmp_path: Path, content: str) -> Path:
    path = tmp_path / "site.toml"
    path.write_text(content, encoding="utf-8")
    return path


def test_load_valid_config(tmp_path: Path) -> None:
    cfg_path = _write_toml(
        tmp_path,
        """
name = "Demo Shop"
url = "https://shop.example/catalog"
item = "li.product"
min_items = 2
max_drop_ratio = 0.4
unique_by = "name"
decimal_sep = ","
jsonld_type = "Product"

[[fields]]
name = "name"
selector = "h3.name"
type = "text"
required = true
key = true
jsonld_path = "name"

[[fields]]
name = "price"
selector = "span.price"
type = "currency"
required = true
jsonld_path = "offers.price"

[[fields]]
name = "link"
selector = "a.detail"
type = "url"
required = false
""",
    )
    cfg = load_config(cfg_path)
    assert cfg.name == "Demo Shop"
    assert cfg.url == "https://shop.example/catalog"
    assert cfg.item_selector == "li.product"
    assert cfg.min_items == 2
    assert cfg.max_drop_ratio == pytest.approx(0.4)
    assert cfg.unique_by == "name"
    assert cfg.decimal_sep == ","
    assert len(cfg.fields) == 3
    assert cfg.fields[0].key is True
    assert cfg.fields[1].jsonld_path == "offers.price"
    assert cfg.fields[2].required is False


def test_missing_file_raises(tmp_path: Path) -> None:
    with pytest.raises(ConfigError, match="not found"):
        load_config(tmp_path / "missing.toml")


@pytest.mark.parametrize(
    "missing_key",
    ["name", "url", "item", "fields"],
)
def test_missing_required_keys(tmp_path: Path, missing_key: str) -> None:
    lines = {
        "name": 'name = "Shop"',
        "url": 'url = "https://shop.example"',
        "item": 'item = "li.product"',
        "fields": '[[fields]]\nname = "title"\nselector = "h2"',
    }
    body = "\n".join(val for key, val in lines.items() if key != missing_key)
    with pytest.raises(ConfigError):
        load_config(_write_toml(tmp_path, body))


def test_invalid_field_type_raises(tmp_path: Path) -> None:
    cfg_path = _write_toml(
        tmp_path,
        """
name = "Shop"
url = "https://shop.example"
item = "li"

[[fields]]
name = "price"
selector = ".price"
type = "boolean"
""",
    )
    with pytest.raises(ConfigError, match="invalid type"):
        load_config(cfg_path)


def test_invalid_decimal_sep_raises(tmp_path: Path) -> None:
    cfg_path = _write_toml(
        tmp_path,
        """
name = "Shop"
url = "https://shop.example"
item = "li"
decimal_sep = ";"

[[fields]]
name = "price"
selector = ".price"
type = "currency"
""",
    )
    with pytest.raises(ConfigError, match="decimal_sep"):
        load_config(cfg_path)


def test_multiple_key_fields_raises(tmp_path: Path) -> None:
    cfg_path = _write_toml(
        tmp_path,
        """
name = "Shop"
url = "https://shop.example"
item = "li"

[[fields]]
name = "sku"
selector = ".sku"
key = true

[[fields]]
name = "name"
selector = ".name"
key = true
""",
    )
    with pytest.raises(ConfigError, match="at most one field"):
        load_config(cfg_path)


def test_unknown_unique_by_raises(tmp_path: Path) -> None:
    cfg_path = _write_toml(
        tmp_path,
        """
name = "Shop"
url = "https://shop.example"
item = "li"
unique_by = "sku"

[[fields]]
name = "name"
selector = ".name"
""",
    )
    with pytest.raises(ConfigError, match="unique_by"):
        load_config(cfg_path)


def test_invalid_bounds_raise(tmp_path: Path) -> None:
    bad_min = _write_toml(
        tmp_path,
        """
name = "Shop"
url = "https://shop.example"
item = "li"
min_items = -1

[[fields]]
name = "name"
selector = ".name"
""",
    )
    with pytest.raises(ConfigError, match="min_items"):
        load_config(bad_min)

    bad_drop = _write_toml(
        tmp_path,
        """
name = "Shop"
url = "https://shop.example"
item = "li"
max_drop_ratio = 1.5

[[fields]]
name = "name"
selector = ".name"
""",
    )
    with pytest.raises(ConfigError, match="max_drop_ratio"):
        load_config(bad_drop)
