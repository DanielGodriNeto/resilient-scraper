"""Command-line entrypoint for resilient_scraper."""

import argparse
import json
import logging
import sys
from dataclasses import asdict
from pathlib import Path

from resilient_scraper.config import load_config
from resilient_scraper.errors import ConfigError, ScraperError, ValidationError
from resilient_scraper.export import export_csv, export_xlsx
from resilient_scraper.fetch import fetch_html
from resilient_scraper.models import RunReport
from resilient_scraper.pipeline import run_pipeline
from resilient_scraper.repair import CommandRepairer


def _quiet_scrapling_logger() -> None:
    logger = logging.getLogger("scrapling")
    logger.setLevel(logging.CRITICAL)
    logger.propagate = False


def _write_report(path: Path, report: RunReport) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(asdict(report), indent=2, ensure_ascii=False),
        encoding="utf-8",
    )


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="resilient-scraper",
        description="Extract structured data from web pages using a zero-token-first cascade.",
    )
    parser.add_argument("--config", type=Path, required=True, help="Path to TOML site config.")

    source_group = parser.add_mutually_exclusive_group(required=True)
    source_group.add_argument("--input", type=Path, help="Path to local UTF-8 HTML file.")
    source_group.add_argument("--url", type=str, help="HTTP/HTTPS URL to fetch politely.")

    parser.add_argument("--out", type=Path, required=True, help="Output file path.")
    parser.add_argument(
        "--format",
        dest="output_format",
        choices=("csv", "xlsx"),
        default="csv",
        help="Output spreadsheet format (default: csv).",
    )
    parser.add_argument(
        "--state-dir",
        type=Path,
        default=None,
        help="Directory for persisted cache, state, fingerprints, and repair logs.",
    )
    parser.add_argument("--report", type=Path, default=None, help="Optional JSON report path.")
    parser.add_argument(
        "--repair-cmd",
        type=str,
        default=None,
        help="Optional command (stdin/stdout JSON, no shell) for Layer 5 selector repair.",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    """Run the CLI and return a process exit code."""
    _quiet_scrapling_logger()
    parser = _build_parser()
    args = parser.parse_args(argv)

    try:
        config = load_config(args.config)
        if args.input is not None:
            if not args.input.is_file():
                raise ConfigError(f"input HTML file not found: {args.input}")
            html = args.input.read_text(encoding="utf-8")
        else:
            fetch_state_dir = args.state_dir if args.state_dir is not None else Path(".state")
            html = fetch_html(
                args.url,
                state_dir=fetch_state_dir,
                min_delay_s=config.min_delay_s,
            )

        repairer = CommandRepairer(args.repair_cmd) if args.repair_cmd else None
        rows, report = run_pipeline(
            config,
            html,
            state_dir=args.state_dir,
            repairer=repairer,
        )

        fieldnames = [spec.name for spec in config.fields]
        if args.output_format == "xlsx":
            export_xlsx(rows, fieldnames, args.out)
        else:
            export_csv(rows, fieldnames, args.out)

        if args.report is not None:
            _write_report(args.report, report)
    except ScraperError as exc:
        if args.report is not None:
            failure_report = (
                exc.report
                if isinstance(exc, ValidationError) and exc.report is not None
                else RunReport(layer="none", items=0, llm_calls=0, warnings=(str(exc),))
            )
            _write_report(args.report, failure_report)
        print(f"error: {exc}", file=sys.stderr)
        return 1

    print(f"ok: layer={report.layer} items={report.items} llm_calls={report.llm_calls}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
