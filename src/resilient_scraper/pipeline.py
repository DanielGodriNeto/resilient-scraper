"""Extraction pipeline orchestration (cache, L1-L4, optional L5 repair, validation)."""

from pathlib import Path

from resilient_scraper.adaptive import extract_adaptive, save_fingerprints
from resilient_scraper.anchor import extract_anchored
from resilient_scraper.clean import clean_rows
from resilient_scraper.css_extract import extract_css
from resilient_scraper.errors import RepairError, ValidationError
from resilient_scraper.jsonld import extract_jsonld
from resilient_scraper.models import DecimalSep, Layer, RepairLog, RunReport, RunState, SiteConfig
from resilient_scraper.repair import Repairer, reduce_html, validate_selector_map
from resilient_scraper.state import (
    cache_key,
    layout_signature,
    load_repair_log,
    load_state,
    save_repair_log,
    save_state,
    site_slug,
)
from resilient_scraper.validate import find_ambiguous_currency_errors, validate_rows


def _persist_success(
    *,
    config: SiteConfig,
    html: str,
    rows: list[dict[str, object]],
    saved_selectors: dict[str, str],
    state_dir: Path | None,
) -> None:
    if state_dir is None:
        return
    site_dir = state_dir / site_slug(config.name)
    state_path = site_dir / "state.json"
    fingerprints_path = site_dir / "fingerprints.db"
    save_fingerprints(
        html,
        config,
        fingerprints_path,
        selectors=saved_selectors or None,
    )
    save_state(
        state_path,
        RunState(
            last_hash=cache_key(html, config),
            last_good_count=len(rows),
            saved_selectors=saved_selectors,
            cached_rows=rows,
        ),
    )


def _try_candidate(
    raw_rows: list[dict[str, str]],
    config: SiteConfig,
    last_count: int | None,
    *,
    decimal_sep: DecimalSep | None = None,
    html_and_selectors: tuple[str, dict[str, str]] | None = None,
) -> tuple[list[dict[str, object]], tuple[str, ...]]:
    cleaned = clean_rows(raw_rows, config, decimal_sep=decimal_sep)
    result = validate_rows(cleaned, config, last_count=last_count)
    errors = list(result.errors)
    if html_and_selectors is not None:
        html, selectors = html_and_selectors
        errors.extend(find_ambiguous_currency_errors(html, config, selectors))
    if not errors:
        return cleaned, ()
    return [], tuple(errors)


def _record_repair_attempt(
    repair_log_path: Path | None,
    repair_log: RepairLog,
    signature: str,
    status: str,
) -> None:
    if repair_log_path is None:
        return
    updated = dict(repair_log.attempted_signatures)
    updated[signature] = status
    save_repair_log(repair_log_path, RepairLog(attempted_signatures=updated))


def run_pipeline(
    config: SiteConfig,
    html: str,
    *,
    state_dir: Path | None = None,
    repairer: Repairer | None = None,
) -> tuple[list[dict[str, object]], RunReport]:
    """Run cache -> L1 JSON-LD -> L2 CSS -> L3 Adaptive -> L4 Anchor -> optional L5 Repair."""
    warnings: list[str] = []
    llm_calls = 0
    state = RunState()
    fingerprints_path: Path | None = None
    repair_log_path: Path | None = None

    if state_dir is not None:
        site_dir = state_dir / site_slug(config.name)
        state = load_state(site_dir / "state.json")
        fingerprints_path = site_dir / "fingerprints.db"
        repair_log_path = site_dir / "repair.json"
        if state.last_hash == cache_key(html, config) and state.cached_rows:
            return state.cached_rows, RunReport(
                layer="cache",
                items=len(state.cached_rows),
                llm_calls=0,
                cache_hit=True,
            )

    last_count = state.last_good_count

    def accept(
        layer: Layer,
        rows: list[dict[str, object]],
        saved_selectors: dict[str, str],
        *,
        llm_calls: int = 0,
        repaired: bool = False,
    ) -> tuple[list[dict[str, object]], RunReport]:
        _persist_success(
            config=config,
            html=html,
            rows=rows,
            saved_selectors=saved_selectors,
            state_dir=state_dir,
        )
        return rows, RunReport(
            layer=layer,
            items=len(rows),
            llm_calls=llm_calls,
            cache_hit=False,
            repaired=repaired,
            warnings=tuple(warnings),
        )

    # Layer 1: JSON-LD structured data (0 token; schema.org uses '.' as decimal separator)
    jsonld_raw = extract_jsonld(html, config)
    if jsonld_raw:
        rows, errs = _try_candidate(jsonld_raw, config, last_count, decimal_sep=".")
        if not errs:
            return accept("jsonld", rows, state.saved_selectors)
        warnings.append(f"jsonld rejected: {'; '.join(errs)}")

    # Layer 2: Configured TOML CSS selectors (0 token)
    css_raw = extract_css(html, config)
    rows, css_errs = _try_candidate(css_raw, config, last_count)
    if not css_errs:
        return accept("css", rows, {})
    warnings.append(f"css rejected: {'; '.join(css_errs)}")

    # Layer 2b: Previously recovered saved_selectors (0 token)
    if state.saved_selectors:
        saved_raw = extract_css(html, config, state.saved_selectors)
        rows, saved_errs = _try_candidate(
            saved_raw,
            config,
            last_count,
            html_and_selectors=(html, state.saved_selectors),
        )
        if not saved_errs:
            return accept("css", rows, state.saved_selectors)
        warnings.append(f"saved_selectors rejected: {'; '.join(saved_errs)}")

    # Layer 3: Scrapling adaptive relocation, percentage=40 (0 token)
    if fingerprints_path is not None:
        adaptive_raw, adaptive_selectors = extract_adaptive(html, config, fingerprints_path)
        if adaptive_raw:
            rows, adaptive_errs = _try_candidate(
                adaptive_raw,
                config,
                last_count,
                html_and_selectors=(html, adaptive_selectors),
            )
            if not adaptive_errs:
                return accept("adaptive", rows, adaptive_selectors)
            warnings.append(f"adaptive rejected: {'; '.join(adaptive_errs)}")
        else:
            warnings.append("adaptive rejected: no matching elements at 40% minimum similarity")

    # Layer 4: Known-value anchoring for full redesigns (0 token)
    if state.cached_rows:
        anchor_raw, anchor_selectors = extract_anchored(html, config, state.cached_rows)
        if anchor_raw:
            rows, anchor_errs = _try_candidate(
                anchor_raw,
                config,
                last_count,
                html_and_selectors=(html, anchor_selectors),
            )
            if not anchor_errs:
                return accept("anchor", rows, anchor_selectors)
            warnings.append(f"anchor rejected: {'; '.join(anchor_errs)}")
        else:
            warnings.append("anchor rejected: could not anchor item roots or field selectors")

    # Layer 5: Optional command-based repair (disabled by default, max 1 call per layout signature)
    if repairer is not None:
        repair_log = (
            load_repair_log(repair_log_path) if repair_log_path is not None else RepairLog()
        )
        sig = layout_signature(html)
        if sig in repair_log.attempted_signatures:
            warnings.append("repair skipped: layout signature already attempted")
        else:
            reduced = reduce_html(html)
            llm_calls += 1
            try:
                repaired_raw_map = repairer.suggest(reduced, config)
                repaired_selectors = validate_selector_map(repaired_raw_map, config)
            except RepairError as exc:
                _record_repair_attempt(repair_log_path, repair_log, sig, "failed")
                warnings.append(f"repair failed: {exc}")
            else:
                _record_repair_attempt(repair_log_path, repair_log, sig, "failed")
                try:
                    repaired_raw = extract_css(html, config, repaired_selectors)
                    rows, repair_errs = _try_candidate(
                        repaired_raw,
                        config,
                        last_count,
                        html_and_selectors=(html, repaired_selectors),
                    )
                except Exception as exc:
                    warnings.append(f"repair failed: invalid selector: {exc}")
                else:
                    if not repair_errs:
                        _record_repair_attempt(repair_log_path, repair_log, sig, "ok")
                        return accept(
                            "repair",
                            rows,
                            repaired_selectors,
                            llm_calls=llm_calls,
                            repaired=True,
                        )
                    warnings.append(f"repair rejected: {'; '.join(repair_errs)}")

    failure_report = RunReport(
        layer="none",
        items=0,
        llm_calls=llm_calls,
        cache_hit=False,
        repaired=False,
        warnings=tuple(warnings),
    )
    all_errors = "; ".join(warnings) if warnings else "; ".join(css_errs)
    raise ValidationError(
        f"validation failed for site '{config.name}': {all_errors}",
        report=failure_report,
    )
