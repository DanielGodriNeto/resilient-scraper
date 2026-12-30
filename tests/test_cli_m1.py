"""Tests for the M1 local CLI and formula-safe CSV export."""

import csv
import json
from pathlib import Path

import pytest

from resilient_scraper.cli import main
from resilient_scraper.export import sanitize_cell


def _write_shop_toml(tmp_path: Path, min_items: int = 2) -> Path:
    path = tmp_path / "shop.toml"
    path.write_text(
        f"""
name = "Demo Shop"
url = "https://shop.example"
item = "li.product"
min_items = {min_items}

[[fields]]
name = "name"
selector = "h3.name"
type = "text"
key = true

[[fields]]
name = "price"
selector = "span.price"
type = "currency"
""",
        encoding="utf-8",
    )
    return path


def test_sanitize_cell_neutralizes_strings_only() -> None:
    assert sanitize_cell("=CMD('calc')") == "'=CMD('calc')"
    assert sanitize_cell("+1+1") == "'+1+1"
    assert sanitize_cell("-2+3") == "'-2+3"
    assert sanitize_cell("@SUM(A1)") == "'@SUM(A1)"
    assert sanitize_cell("\t=1") == "'\t=1"
    assert sanitize_cell("\r=1") == "'\r=1"
    assert sanitize_cell(-12.5) == -12.5
    assert sanitize_cell(42) == 42
    assert sanitize_cell("Normal text") == "Normal text"


def test_cli_exports_clean_formula_safe_csv_and_report(tmp_path: Path) -> None:
    cfg = _write_shop_toml(tmp_path, min_items=2)
    html = tmp_path / "shop.html"
    html.write_text(
        """
<html><body><ul>
  <li class="product"><h3 class="name">=CMD('x')</h3><span class="price">$10.50</span></li>
  <li class="product"><h3 class="name">Trail Pack</h3><span class="price">-$2.50</span></li>
</ul></body></html>
""",
        encoding="utf-8",
    )
    out_csv = tmp_path / "out.csv"
    report_path = tmp_path / "report.json"

    exit_code = main(
        [
            "--config",
            str(cfg),
            "--input",
            str(html),
            "--out",
            str(out_csv),
            "--report",
            str(report_path),
        ]
    )
    assert exit_code == 0
    assert out_csv.is_file()

    with out_csv.open("r", encoding="utf-8", newline="") as handle:
        rows = list(csv.DictReader(handle))
    assert rows == [
        {"name": "'=CMD('x')", "price": "10.5"},
        {"name": "Trail Pack", "price": "-2.5"},
    ]

    report = json.loads(report_path.read_text(encoding="utf-8"))
    assert report["layer"] == "css"
    assert report["items"] == 2
    assert report["llm_calls"] == 0


def test_cli_validation_failure_writes_no_csv(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    cfg = _write_shop_toml(tmp_path, min_items=3)
    html = tmp_path / "broken.html"
    html.write_text("<html><body><p>Empty catalog</p></body></html>", encoding="utf-8")
    out_csv = tmp_path / "out.csv"

    exit_code = main(
        [
            "--config",
            str(cfg),
            "--input",
            str(html),
            "--out",
            str(out_csv),
        ]
    )
    assert exit_code == 1
    assert not out_csv.exists()
    captured = capsys.readouterr()
    assert "validation failed" in captured.err
