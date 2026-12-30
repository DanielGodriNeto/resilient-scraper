"""Offline tests for Layer 5 optional repair: HTML reduction, CommandRepairer, throttling."""

import subprocess
import sys
from pathlib import Path

import pytest

from resilient_scraper.errors import RepairError, ValidationError
from resilient_scraper.models import FieldSpec, SiteConfig
from resilient_scraper.pipeline import run_pipeline
from resilient_scraper.repair import CommandRepairer, reduce_html, validate_selector_map
from resilient_scraper.state import load_repair_log, load_state, site_slug

_NEW_LAYOUT_HTML = """
<html><body>
  <section class="grid">
    <div class="tile"><span class="t">Widget A</span><em class="p">$10.00</em></div>
    <div class="tile"><span class="t">Widget B</span><em class="p">$20.00</em></div>
  </section>
</body></html>
"""

_BROKEN_HTML = """
<html><body>
  <div class="notice">Temporarily unavailable</div>
</body></html>
"""


def _config() -> SiteConfig:
    return SiteConfig(
        name="Repair Shop",
        url="https://repair-shop.example",
        item_selector="li.old-item",
        fields=(
            FieldSpec(name="name", selector="h3.old-name", type="text", key=True),
            FieldSpec(name="price", selector="span.old-price", type="currency"),
        ),
        min_items=2,
    )


def _write_fake_repair_script(path: Path, payload: dict[str, str]) -> Path:
    script = f"import json, sys\n_ = json.loads(sys.stdin.read())\nprint(json.dumps({payload!r}))\n"
    path.write_text(script, encoding="utf-8")
    return path


def test_reduce_html_prunes_noise_and_truncates() -> None:
    html = (
        "<html><head><style>.a{color:red}</style></head><body>"
        "<!-- secret comment -->"
        '<script>alert("x")</script>'
        '<svg><path d="M0 0"></path></svg>'
        '<div class="card" onclick="bad()" data-sku="123" style="margin:0">'
        '<a href="/item" title="ignored">  Hello   World  </a>'
        "</div></body></html>"
    )
    reduced = reduce_html(html, max_chars=500)
    assert "<script" not in reduced
    assert "<style" not in reduced
    assert "<svg" not in reduced
    assert "secret comment" not in reduced
    assert "onclick" not in reduced
    assert 'style="' not in reduced
    assert 'class="card"' in reduced
    assert 'data-sku="123"' in reduced
    assert 'href="/item"' in reduced
    assert "Hello World" in reduced

    truncated = reduce_html(html, max_chars=25)
    assert len(truncated) == 25


def test_command_repairer_recovers_and_persists_saved_selectors(tmp_path: Path) -> None:
    cfg = _config()
    state_dir = tmp_path / "state"
    script_path = _write_fake_repair_script(
        tmp_path / "repair_ok.py",
        {"item": "div.tile", "name": "span.t", "price": "em.p"},
    )
    repairer = CommandRepairer([sys.executable, str(script_path)])

    rows, report = run_pipeline(cfg, _NEW_LAYOUT_HTML, state_dir=state_dir, repairer=repairer)
    assert report.layer == "repair"
    assert report.llm_calls == 1
    assert report.repaired is True
    assert len(rows) == 2
    assert rows[0] == {"name": "Widget A", "price": 10.0}

    # Different HTML hash with the same new layout uses saved_selectors with 0 LLM calls.
    updated_html = _NEW_LAYOUT_HTML.replace("Widget A", "Widget C")
    rows2, report2 = run_pipeline(cfg, updated_html, state_dir=state_dir, repairer=repairer)
    assert report2.layer == "css"
    assert report2.llm_calls == 0
    assert rows2[0]["name"] == "Widget C"


def test_repair_runs_at_most_once_per_layout_signature_on_failure(tmp_path: Path) -> None:
    cfg = _config()
    state_dir = tmp_path / "state"
    calls = 0

    class _CountingBadRepairer:
        def suggest(self, reduced_html: str, config: SiteConfig) -> dict[str, str]:
            nonlocal calls
            del reduced_html, config
            calls += 1
            return {"item": "div.missing", "name": "span.x", "price": "span.y"}

    repairer = _CountingBadRepairer()

    with pytest.raises(ValidationError):
        run_pipeline(cfg, _BROKEN_HTML, state_dir=state_dir, repairer=repairer)
    assert calls == 1

    # Second run on the same broken layout must NOT invoke repairer again.
    with pytest.raises(ValidationError):
        run_pipeline(cfg, _BROKEN_HTML, state_dir=state_dir, repairer=repairer)
    assert calls == 1

    site_dir = state_dir / site_slug(cfg.name)
    log = load_repair_log(site_dir / "repair.json")
    assert len(log.attempted_signatures) == 1
    assert next(iter(log.attempted_signatures.values())) == "failed"
    assert load_state(site_dir / "state.json").last_good_count is None


def test_validate_selector_map_rejects_bad_payloads() -> None:
    cfg = _config()
    with pytest.raises(RepairError, match="JSON object"):
        validate_selector_map(["not", "a", "dict"], cfg)

    with pytest.raises(RepairError, match="keys mismatch"):
        validate_selector_map({"item": "div.tile", "name": "span.t"}, cfg)

    with pytest.raises(RepairError, match="must not be empty"):
        validate_selector_map({"item": "div.tile", "name": "  ", "price": "em.p"}, cfg)

    with pytest.raises(RepairError, match="max length"):
        validate_selector_map({"item": "a" * 257, "name": "span.t", "price": "em.p"}, cfg)


def test_command_repairer_uses_shell_false_and_handles_invalid_json(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    cfg = _config()
    seen_shell: list[object] = []

    def _fake_run(*args: object, **kwargs: object) -> subprocess.CompletedProcess[str]:
        seen_shell.append(kwargs.get("shell"))
        return subprocess.CompletedProcess(
            args=args[0],  # type: ignore[arg-type]
            returncode=0,
            stdout="not json",
            stderr="",
        )

    monkeypatch.setattr(subprocess, "run", _fake_run)
    repairer = CommandRepairer("fake-repair-cmd --flag")
    with pytest.raises(RepairError, match="invalid JSON"):
        repairer.suggest("<div></div>", cfg)
    assert seen_shell == [False]


def test_command_repairer_rejects_unclosed_quotes() -> None:
    with pytest.raises(RepairError, match="invalid repair command syntax"):
        CommandRepairer('python "unclosed')


def test_repair_records_failed_attempt_when_suggest_raises_repair_error(
    tmp_path: Path,
) -> None:
    cfg = _config()
    state_dir = tmp_path / "state"
    calls = 0

    class _ErrorRepairer:
        def suggest(self, reduced_html: str, config: SiteConfig) -> dict[str, str]:
            nonlocal calls
            del reduced_html, config
            calls += 1
            raise RepairError("repair command returned invalid JSON")

    repairer = _ErrorRepairer()
    with pytest.raises(ValidationError):
        run_pipeline(cfg, _BROKEN_HTML, state_dir=state_dir, repairer=repairer)
    assert calls == 1

    with pytest.raises(ValidationError):
        run_pipeline(cfg, _BROKEN_HTML, state_dir=state_dir, repairer=repairer)
    assert calls == 1

    log = load_repair_log(state_dir / site_slug(cfg.name) / "repair.json")
    assert list(log.attempted_signatures.values()) == ["failed"]


def test_repair_handles_invalid_css_selector_syntax_as_validation_error(
    tmp_path: Path,
) -> None:
    cfg = _config()
    state_dir = tmp_path / "state"

    class _InvalidCssRepairer:
        def suggest(self, reduced_html: str, config: SiteConfig) -> dict[str, str]:
            del reduced_html, config
            return {"item": "[broken", "name": "span.t", "price": "em.p"}

    with pytest.raises(ValidationError, match="invalid selector") as exc_info:
        run_pipeline(
            cfg,
            _BROKEN_HTML,
            state_dir=state_dir,
            repairer=_InvalidCssRepairer(),
        )
    assert exc_info.value.report is not None
    assert exc_info.value.report.layer == "none"
    assert exc_info.value.report.llm_calls == 1

    log = load_repair_log(state_dir / site_slug(cfg.name) / "repair.json")
    assert list(log.attempted_signatures.values()) == ["failed"]
