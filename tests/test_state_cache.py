"""Tests for persistent state, content+config cache keying, isolation, and layout signatures."""

import os
from dataclasses import replace
from pathlib import Path

import pytest

from resilient_scraper.errors import ConfigError
from resilient_scraper.models import FieldSpec, RepairLog, RunState, SiteConfig
from resilient_scraper.pipeline import run_pipeline
from resilient_scraper.state import (
    cache_key,
    layout_signature,
    load_repair_log,
    load_state,
    save_repair_log,
    save_state,
    site_slug,
)

_SAMPLE_HTML = """
<html><body><ul>
  <li class="product"><h3 class="name">Item One</h3><span class="price">$10.00</span></li>
  <li class="product"><h3 class="name">Item Two</h3><span class="price">$20.00</span></li>
</ul></body></html>
"""


def _config(name: str = "Cache Shop") -> SiteConfig:
    return SiteConfig(
        name=name,
        url="https://cache-shop.example",
        item_selector="li.product",
        fields=(
            FieldSpec(name="name", selector="h3.name", type="text", key=True),
            FieldSpec(name="price", selector="span.price", type="currency"),
        ),
        min_items=2,
    )


def test_cache_hit_and_invalidation_on_config_change(tmp_path: Path) -> None:
    cfg = _config()
    state_dir = tmp_path / "state"

    rows1, report1 = run_pipeline(cfg, _SAMPLE_HTML, state_dir=state_dir)
    assert report1.layer == "css"
    assert report1.cache_hit is False

    rows2, report2 = run_pipeline(cfg, _SAMPLE_HTML, state_dir=state_dir)
    assert report2.layer == "cache"
    assert report2.cache_hit is True
    assert report2.llm_calls == 0
    assert rows2 == rows1

    # Same HTML with modified config must NOT return cached rows.
    cfg_modified = replace(
        cfg,
        fields=(*cfg.fields, FieldSpec(name="badge", selector="span.badge", required=False)),
    )
    assert cache_key(_SAMPLE_HTML, cfg) != cache_key(_SAMPLE_HTML, cfg_modified)
    rows3, report3 = run_pipeline(cfg_modified, _SAMPLE_HTML, state_dir=state_dir)
    assert report3.layer == "css"
    assert report3.cache_hit is False
    assert "badge" in rows3[0]


def test_two_configs_isolated_by_site_slug(tmp_path: Path) -> None:
    state_dir = tmp_path / "state"
    cfg_a = _config("Shop Alpha")
    cfg_b = _config("Shop Beta")

    assert site_slug(cfg_a.name) != site_slug(cfg_b.name)
    run_pipeline(cfg_a, _SAMPLE_HTML, state_dir=state_dir)
    run_pipeline(cfg_b, _SAMPLE_HTML, state_dir=state_dir)

    assert (state_dir / "shop-alpha" / "state.json").is_file()
    assert (state_dir / "shop-beta" / "state.json").is_file()


def test_state_and_repair_log_roundtrip_utf8(tmp_path: Path) -> None:
    state_path = tmp_path / "site" / "state.json"
    original = RunState(
        last_hash="abc123",
        last_good_count=2,
        saved_selectors={"item": "article.card"},
        cached_rows=[{"name": "Café Mug", "price": 12.5}],
    )
    save_state(state_path, original)
    loaded = load_state(state_path)
    assert loaded == original

    repair_path = tmp_path / "site" / "repair.json"
    log = RepairLog(attempted_signatures={"sig1": "failed"})
    save_repair_log(repair_path, log)
    assert load_repair_log(repair_path) == log


def test_layout_signature_ignores_text_and_dynamic_attrs() -> None:
    html_a = '<html><body><div class="card" data-id="1">Hello</div></body></html>'
    html_b = '<html><body><div class="card" data-id="999">World</div></body></html>'
    html_c = '<html><body><article class="card">World</article></body></html>'

    assert layout_signature(html_a) == layout_signature(html_b)
    assert layout_signature(html_a) != layout_signature(html_c)


def test_corrupted_state_and_repair_log_raise_config_error(tmp_path: Path) -> None:
    state_path = tmp_path / "state.json"
    state_path.write_text("{broken json", encoding="utf-8")
    with pytest.raises(ConfigError, match="state file"):
        load_state(state_path)

    repair_path = tmp_path / "repair.json"
    repair_path.write_text("{broken json", encoding="utf-8")
    with pytest.raises(ConfigError, match="repair log"):
        load_repair_log(repair_path)


def test_save_state_preserves_previous_file_on_replace_failure(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    state_path = tmp_path / "site" / "state.json"
    original = RunState(last_hash="good", last_good_count=2)
    save_state(state_path, original)

    def _boom(src: object, dst: object) -> None:
        del src, dst
        raise OSError("disk full")

    monkeypatch.setattr(os, "replace", _boom)
    with pytest.raises(OSError, match="disk full"):
        save_state(state_path, RunState(last_hash="bad", last_good_count=99))

    assert load_state(state_path) == original


def test_export_csv_and_xlsx_preserve_existing_on_replace_failure(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from resilient_scraper.export import export_csv, export_xlsx

    csv_path = tmp_path / "catalog.csv"
    export_csv([{"name": "Old", "price": 1.0}], ("name", "price"), csv_path)
    original_csv = csv_path.read_text(encoding="utf-8")

    xlsx_path = tmp_path / "catalog.xlsx"
    export_xlsx([{"name": "Old", "price": 1.0}], ("name", "price"), xlsx_path)
    original_xlsx = xlsx_path.read_bytes()

    def _boom(src: object, dst: object) -> None:
        del src, dst
        raise OSError("disk full")

    monkeypatch.setattr(os, "replace", _boom)
    with pytest.raises(OSError, match="disk full"):
        export_csv([{"name": "New", "price": 2.0}], ("name", "price"), csv_path)
    with pytest.raises(OSError, match="disk full"):
        export_xlsx([{"name": "New", "price": 2.0}], ("name", "price"), xlsx_path)

    assert csv_path.read_text(encoding="utf-8") == original_csv
    assert xlsx_path.read_bytes() == original_xlsx
