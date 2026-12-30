"""Tests for M2 adaptive relocation (L3), full v1->v2->v3 demo, and fail-closed CLI."""

import csv
import json
from pathlib import Path

import pytest

from resilient_scraper.cli import main
from resilient_scraper.config import load_config
from resilient_scraper.errors import ValidationError
from resilient_scraper.pipeline import run_pipeline
from resilient_scraper.state import load_state, site_slug

EXAMPLES_DIR = Path(__file__).resolve().parent.parent / "examples"


def test_demo_v1_v2_recovers_via_anchor_with_identical_rows_and_zero_llm(
    tmp_path: Path,
) -> None:
    config = load_config(EXAMPLES_DIR / "shop.toml")
    v1_html = (EXAMPLES_DIR / "shop_v1.html").read_text(encoding="utf-8")
    v2_html = (EXAMPLES_DIR / "shop_v2.html").read_text(encoding="utf-8")
    state_dir = tmp_path / "state"

    rows_v1, report_v1 = run_pipeline(config, v1_html, state_dir=state_dir)
    assert report_v1.layer == "css"
    assert report_v1.llm_calls == 0
    assert len(rows_v1) == 4

    # Full redesign fails L2 and L3 (percentage=40), recovers via Layer 4 (anchor).
    rows_v2, report_v2 = run_pipeline(config, v2_html, state_dir=state_dir)
    assert report_v2.layer == "anchor"
    assert report_v2.llm_calls == 0
    assert rows_v2 == rows_v1

    # Persisted saved_selectors allow subsequent runs on v2 without re-running anchoring.
    persisted = load_state(state_dir / site_slug(config.name) / "state.json")
    assert persisted.last_good_count == 4
    assert persisted.saved_selectors.get("item") == "article.card"


def test_demo_v3_broken_fails_closed_and_preserves_state_and_csv(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    cfg_path = EXAMPLES_DIR / "shop.toml"
    v1_path = EXAMPLES_DIR / "shop_v1.html"
    v3_path = EXAMPLES_DIR / "shop_v3_broken.html"
    state_dir = tmp_path / "state"
    out_csv = tmp_path / "catalog.csv"
    report_path = tmp_path / "report.json"

    exit_v1 = main(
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
            str(report_path),
        ]
    )
    assert exit_v1 == 0
    good_csv_bytes = out_csv.read_bytes()
    good_report = json.loads(report_path.read_text(encoding="utf-8"))
    assert good_report["layer"] == "css"
    assert good_report["items"] == 4

    with out_csv.open("r", encoding="utf-8", newline="") as handle:
        assert len(list(csv.DictReader(handle))) == 4

    exit_v3 = main(
        [
            "--config",
            str(cfg_path),
            "--input",
            str(v3_path),
            "--out",
            str(out_csv),
            "--state-dir",
            str(state_dir),
        ]
    )
    assert exit_v3 == 1
    assert out_csv.read_bytes() == good_csv_bytes
    captured = capsys.readouterr()
    assert "validation failed" in captured.err

    config = load_config(cfg_path)
    persisted = load_state(state_dir / site_slug(config.name) / "state.json")
    assert persisted.last_good_count == 4


def test_adaptive_layer_recovers_minor_edit_with_zero_llm(tmp_path: Path) -> None:
    config = load_config(EXAMPLES_DIR / "shop.toml")
    v1_html = (EXAMPLES_DIR / "shop_v1.html").read_text(encoding="utf-8")
    # Minor edit: item class renamed from "product" to "product-item", keeping structure and text.
    minor_html = v1_html.replace('class="product"', 'class="product-item"')
    state_dir = tmp_path / "state"

    rows_v1, report_v1 = run_pipeline(config, v1_html, state_dir=state_dir)
    assert report_v1.layer == "css"

    rows_minor, report_minor = run_pipeline(config, minor_html, state_dir=state_dir)
    assert report_minor.layer == "adaptive"
    assert report_minor.llm_calls == 0
    assert rows_minor == rows_v1


def test_fingerprints_not_saved_on_validation_failure(tmp_path: Path) -> None:
    config = load_config(EXAMPLES_DIR / "shop.toml")
    broken_html = (EXAMPLES_DIR / "shop_v3_broken.html").read_text(encoding="utf-8")
    state_dir = tmp_path / "state"

    with pytest.raises(ValidationError):
        run_pipeline(config, broken_html, state_dir=state_dir)

    site_dir = state_dir / site_slug(config.name)
    assert not (site_dir / "fingerprints.db").exists()
    assert not (site_dir / "state.json").exists()


def test_fingerprints_updated_after_anchor_recovery(tmp_path: Path) -> None:
    config = load_config(EXAMPLES_DIR / "shop.toml")
    v1_html = (EXAMPLES_DIR / "shop_v1.html").read_text(encoding="utf-8")
    v2_html = (EXAMPLES_DIR / "shop_v2.html").read_text(encoding="utf-8")
    # Minor edit after v2 redesign: breaks saved_selectors so L3 must use v2 fingerprints.
    v2_minor_html = v2_html.replace('class="card"', 'class="card-item"')
    state_dir = tmp_path / "state"

    rows_v1, report_v1 = run_pipeline(config, v1_html, state_dir=state_dir)
    assert report_v1.layer == "css"

    rows_v2, report_v2 = run_pipeline(config, v2_html, state_dir=state_dir)
    assert report_v2.layer == "anchor"
    assert rows_v2 == rows_v1

    rows_minor, report_minor = run_pipeline(config, v2_minor_html, state_dir=state_dir)
    assert report_minor.layer == "adaptive"
    assert report_minor.llm_calls == 0
    assert rows_minor == rows_v1


def test_saved_selectors_reject_ambiguous_currency(tmp_path: Path) -> None:
    config = load_config(EXAMPLES_DIR / "shop.toml")
    v1_html = (EXAMPLES_DIR / "shop_v1.html").read_text(encoding="utf-8")
    v2_html = (EXAMPLES_DIR / "shop_v2.html").read_text(encoding="utf-8")
    state_dir = tmp_path / "state"

    run_pipeline(config, v1_html, state_dir=state_dir)
    _, report_v2 = run_pipeline(config, v2_html, state_dir=state_dir)
    assert report_v2.layer == "anchor"

    # Second run on v2 where every card now shows a second distinct price.
    ambiguous_v2 = v2_html.replace(
        "</article>",
        '<span class="old-price">$999.00</span></article>',
    )
    with pytest.raises(ValidationError, match="ambiguous price"):
        run_pipeline(config, ambiguous_v2, state_dir=state_dir)
