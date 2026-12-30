"""Persistent site state, content/config hashing, layout signatures, and atomic JSON I/O."""

import hashlib
import json
import os
import re
import tempfile
from dataclasses import asdict
from html.parser import HTMLParser
from pathlib import Path

from resilient_scraper.errors import ConfigError
from resilient_scraper.models import RepairLog, RunState, SiteConfig

_SLUG_RE = re.compile(r"[^a-z0-9]+")
_IGNORED_TAGS = frozenset({"script", "style", "svg", "noscript"})


def site_slug(name: str) -> str:
    """Convert a site name into a safe filesystem directory slug."""
    cleaned = _SLUG_RE.sub("-", name.strip().lower()).strip("-")
    return cleaned or "site"


def content_hash(html: str) -> str:
    """Return the SHA-256 hex digest of UTF-8 HTML content."""
    return hashlib.sha256(html.encode("utf-8")).hexdigest()


def config_hash(config: SiteConfig) -> str:
    """Return the SHA-256 hex digest of a canonical SiteConfig representation."""
    payload = asdict(config)
    encoded = json.dumps(payload, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def cache_key(html: str, config: SiteConfig) -> str:
    """Combine HTML and config hashes so config changes never serve stale cached rows."""
    combined = f"{content_hash(html)}:{config_hash(config)}"
    return hashlib.sha256(combined.encode("utf-8")).hexdigest()


class _LayoutSignatureParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=False)
        self.tokens: list[str] = []
        self._skip_depth = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        tag_lower = tag.lower()
        if tag_lower in _IGNORED_TAGS:
            self._skip_depth += 1
            return
        if self._skip_depth > 0:
            return
        classes: list[str] = []
        for attr_name, attr_val in attrs:
            if attr_name.lower() == "class" and attr_val:
                classes = sorted(tok for tok in attr_val.split() if tok)
                break
        if classes:
            self.tokens.append(f"<{tag_lower}.{'.'.join(classes)}>")
        else:
            self.tokens.append(f"<{tag_lower}>")

    def handle_endtag(self, tag: str) -> None:
        tag_lower = tag.lower()
        if tag_lower in _IGNORED_TAGS and self._skip_depth > 0:
            self._skip_depth -= 1
            return
        if self._skip_depth > 0:
            return
        self.tokens.append(f"</{tag_lower}>")


def layout_signature(html: str) -> str:
    """Return a SHA-256 structural signature ignoring text and dynamic attribute values."""
    parser = _LayoutSignatureParser()
    parser.feed(html)
    parser.close()
    raw = "|".join(parser.tokens)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _atomic_write_json(path: Path, payload: dict[str, object]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=path.parent)
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
            json.dump(payload, handle, indent=2, ensure_ascii=False)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_path, path)
    except Exception:
        if tmp_path.exists():
            tmp_path.unlink(missing_ok=True)
        raise


def _read_json_dict(path: Path, label: str) -> dict[str, object] | None:
    try:
        raw_text = path.read_text(encoding="utf-8")
        data: object = json.loads(raw_text)
    except (OSError, json.JSONDecodeError) as exc:
        raise ConfigError(f"failed to read {label} '{path}': {exc}") from exc
    if not isinstance(data, dict):
        return None
    return data


def load_state(path: Path) -> RunState:
    """Load persisted RunState from JSON, returning an empty RunState if absent."""
    if not path.is_file():
        return RunState()
    data = _read_json_dict(path, "state file")
    if data is None:
        return RunState()

    raw_hash = data.get("last_hash")
    last_hash = raw_hash if isinstance(raw_hash, str) and raw_hash else None

    raw_count = data.get("last_good_count")
    last_good_count = (
        raw_count if isinstance(raw_count, int) and not isinstance(raw_count, bool) else None
    )

    saved_selectors: dict[str, str] = {}
    raw_selectors = data.get("saved_selectors")
    if isinstance(raw_selectors, dict):
        for k, v in raw_selectors.items():
            if isinstance(k, str) and isinstance(v, str) and v.strip():
                saved_selectors[k] = v

    cached_rows: list[dict[str, object]] = []
    raw_rows = data.get("cached_rows")
    if isinstance(raw_rows, list):
        for entry in raw_rows:
            if isinstance(entry, dict):
                cached_rows.append({str(k): v for k, v in entry.items()})

    return RunState(
        last_hash=last_hash,
        last_good_count=last_good_count,
        saved_selectors=saved_selectors,
        cached_rows=cached_rows,
    )


def save_state(path: Path, state: RunState) -> None:
    """Atomically persist RunState as UTF-8 JSON."""
    payload: dict[str, object] = {
        "last_hash": state.last_hash,
        "last_good_count": state.last_good_count,
        "saved_selectors": state.saved_selectors,
        "cached_rows": state.cached_rows,
    }
    _atomic_write_json(path, payload)


def load_repair_log(path: Path) -> RepairLog:
    """Load persisted RepairLog from JSON, returning an empty RepairLog if absent."""
    if not path.is_file():
        return RepairLog()
    data = _read_json_dict(path, "repair log")
    if data is None:
        return RepairLog()

    attempted: dict[str, str] = {}
    raw_map = data.get("attempted_signatures")
    if isinstance(raw_map, dict):
        for k, v in raw_map.items():
            if isinstance(k, str) and isinstance(v, str):
                attempted[k] = v
    return RepairLog(attempted_signatures=attempted)


def save_repair_log(path: Path, log: RepairLog) -> None:
    """Atomically persist RepairLog as UTF-8 JSON."""
    payload: dict[str, object] = {"attempted_signatures": log.attempted_signatures}
    _atomic_write_json(path, payload)
