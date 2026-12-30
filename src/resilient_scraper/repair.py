"""Layer 5 optional selector repair: HTML reducer, Repairer Protocol, and CommandRepairer."""

import json
import os
import shlex
import subprocess
from collections.abc import Sequence
from html.parser import HTMLParser
from typing import Protocol

from resilient_scraper.errors import RepairError
from resilient_scraper.models import SiteConfig

_PRUNED_TAGS = frozenset({"script", "style", "svg", "noscript"})
_KEPT_ATTRS = frozenset({"id", "class", "href"})
_MAX_SELECTOR_LEN = 256
_MAX_TEXT_LEN = 80


class Repairer(Protocol):
    """Protocol implemented by optional external selector repairers."""

    def suggest(self, reduced_html: str, config: SiteConfig) -> dict[str, str]:
        """Return a mapping of {'item': ..., field_name: ...} CSS selectors."""


class _HtmlReducer(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self._skip_depth = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        tag_lower = tag.lower()
        if tag_lower in _PRUNED_TAGS:
            self._skip_depth += 1
            return
        if self._skip_depth > 0:
            return
        kept: list[str] = []
        for attr_name, attr_val in attrs:
            key = attr_name.lower()
            if attr_val is None:
                continue
            if key in _KEPT_ATTRS or key.startswith("data-"):
                cleaned_val = " ".join(attr_val.split())
                if cleaned_val:
                    kept.append(f'{key}="{cleaned_val}"')
        if kept:
            self.parts.append(f"<{tag_lower} {' '.join(kept)}>")
        else:
            self.parts.append(f"<{tag_lower}>")

    def handle_endtag(self, tag: str) -> None:
        tag_lower = tag.lower()
        if tag_lower in _PRUNED_TAGS and self._skip_depth > 0:
            self._skip_depth -= 1
            return
        if self._skip_depth > 0:
            return
        self.parts.append(f"</{tag_lower}>")

    def handle_data(self, data: str) -> None:
        if self._skip_depth > 0:
            return
        text = " ".join(data.split())
        if not text:
            return
        if len(text) > _MAX_TEXT_LEN:
            text = text[:_MAX_TEXT_LEN].rstrip() + "..."
        self.parts.append(text)


def reduce_html(html: str, max_chars: int = 8000) -> str:
    """Prune scripts, styles, SVGs, comments, and noise attributes before truncation."""
    if max_chars <= 0:
        return ""
    parser = _HtmlReducer()
    parser.feed(html)
    parser.close()
    reduced = "".join(parser.parts)
    return reduced[:max_chars]


def _split_command(command: str | Sequence[str]) -> list[str]:
    if isinstance(command, str):
        raw = command.strip()
        if not raw:
            raise RepairError("repair command must not be empty")
        is_windows = os.name == "nt"
        try:
            parts = shlex.split(raw, posix=not is_windows)
        except ValueError as exc:
            raise RepairError(f"invalid repair command syntax: {exc}") from exc
        if is_windows:
            cleaned: list[str] = []
            for part in parts:
                if len(part) >= 2 and part[0] == part[-1] and part[0] in ('"', "'"):
                    cleaned.append(part[1:-1])
                else:
                    cleaned.append(part)
            parts = cleaned
    else:
        parts = [str(token) for token in command if str(token)]
    if not parts:
        raise RepairError("repair command must not be empty")
    return parts


def validate_selector_map(raw: object, config: SiteConfig) -> dict[str, str]:
    """Validate that a repair response has the exact expected selector keys and bounds."""
    if not isinstance(raw, dict):
        raise RepairError("repair response must be a JSON object mapping field names to selectors")

    expected_keys = {"item", *(spec.name for spec in config.fields)}
    actual_keys = set(raw.keys())
    if actual_keys != expected_keys:
        missing = sorted(expected_keys - actual_keys)
        extra = sorted(str(k) for k in actual_keys - expected_keys)
        raise RepairError(f"repair response keys mismatch (missing={missing}, extra={extra})")

    validated: dict[str, str] = {}
    for key in sorted(expected_keys):
        value = raw[key]
        if not isinstance(value, str):
            raise RepairError(f"repair selector for '{key}' must be a string")
        selector = value.strip()
        if not selector:
            raise RepairError(f"repair selector for '{key}' must not be empty")
        if len(selector) > _MAX_SELECTOR_LEN:
            raise RepairError(
                f"repair selector for '{key}' exceeds max length of {_MAX_SELECTOR_LEN}"
            )
        validated[key] = selector
    return validated


class CommandRepairer:
    """Repairer that invokes a user-configured command via stdin/stdout without a shell."""

    def __init__(
        self,
        command: str | Sequence[str],
        *,
        timeout_s: int = 30,
    ) -> None:
        self._argv = _split_command(command)
        self._timeout_s = timeout_s

    def suggest(self, reduced_html: str, config: SiteConfig) -> dict[str, str]:
        """Send reduced HTML and field specs as JSON on stdin; parse selector map from stdout."""
        request_payload = {
            "site": config.name,
            "url": config.url,
            "item": config.item_selector,
            "fields": [
                {
                    "name": spec.name,
                    "selector": spec.selector,
                    "type": spec.type,
                    "required": spec.required,
                    "key": spec.key,
                }
                for spec in config.fields
            ],
            "html": reduced_html,
        }
        stdin_text = json.dumps(request_payload, ensure_ascii=False)
        try:
            proc = subprocess.run(
                self._argv,
                input=stdin_text,
                capture_output=True,
                text=True,
                encoding="utf-8",
                shell=False,
                timeout=self._timeout_s,
                check=False,
            )
        except subprocess.TimeoutExpired as exc:
            raise RepairError(f"repair command timed out after {self._timeout_s}s") from exc
        except OSError as exc:
            raise RepairError(f"failed to execute repair command: {exc}") from exc

        if proc.returncode != 0:
            stderr_msg = proc.stderr.strip() or f"exit code {proc.returncode}"
            raise RepairError(f"repair command failed: {stderr_msg}")

        try:
            parsed: object = json.loads(proc.stdout)
        except json.JSONDecodeError as exc:
            raise RepairError(f"repair command returned invalid JSON: {exc}") from exc

        return validate_selector_map(parsed, config)
