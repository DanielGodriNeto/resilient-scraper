"""Offline tests for XLSX export: native numeric types and formula-injection protection."""

from pathlib import Path

from openpyxl import load_workbook

from resilient_scraper.cli import main
from resilient_scraper.export import export_xlsx

EXAMPLES_DIR = Path(__file__).resolve().parent.parent / "examples"


def test_export_xlsx_preserves_numbers_and_neutralizes_formulas(tmp_path: Path) -> None:
    out_xlsx = tmp_path / "out.xlsx"
    rows: list[dict[str, object]] = [
        {"name": "=CMD('calc')", "price": -12.5, "qty": 3, "note": "+SUM(A1)"},
        {"name": "@ALERT(1)", "price": 49.95, "qty": 0, "note": "-raw"},
        {"name": "\t=1+1", "price": 10.0, "qty": 1, "note": "\r=2+2"},
    ]
    export_xlsx(rows, ["name", "price", "qty", "note"], out_xlsx)

    workbook = load_workbook(out_xlsx, data_only=False)
    sheet = workbook.active
    assert sheet is not None

    assert sheet["A1"].value == "name"
    assert sheet["A2"].value == "'=CMD('calc')"
    assert sheet["A2"].data_type == "s"

    assert sheet["B2"].value == -12.5
    assert sheet["B2"].data_type == "n"
    assert sheet["C2"].value == 3
    assert sheet["C2"].data_type == "n"

    assert sheet["D2"].value == "'+SUM(A1)"
    assert sheet["D2"].data_type == "s"

    assert sheet["A3"].value == "'@ALERT(1)"
    assert sheet["A3"].data_type == "s"
    assert sheet["D3"].value == "'-raw"
    assert sheet["D3"].data_type == "s"

    assert sheet["A4"].value == "'\t=1+1"
    assert sheet["A4"].data_type == "s"
    assert sheet["D4"].value == "'\r=2+2"
    assert sheet["D4"].data_type == "s"


def test_cli_format_xlsx_exports_valid_workbook(tmp_path: Path) -> None:
    out_xlsx = tmp_path / "catalog.xlsx"
    exit_code = main(
        [
            "--config",
            str(EXAMPLES_DIR / "shop.toml"),
            "--input",
            str(EXAMPLES_DIR / "shop_v1.html"),
            "--out",
            str(out_xlsx),
            "--format",
            "xlsx",
            "--state-dir",
            str(tmp_path / "state"),
        ]
    )
    assert exit_code == 0
    assert out_xlsx.is_file()

    workbook = load_workbook(out_xlsx)
    sheet = workbook.active
    assert sheet is not None
    assert sheet.max_row == 5  # 1 header + 4 products
    assert sheet["B2"].data_type == "n"
