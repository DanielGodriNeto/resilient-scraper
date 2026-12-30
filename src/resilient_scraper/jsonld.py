"""Layer 1 extraction: parse structured JSON-LD blocks from HTML."""

import json
import re

from resilient_scraper.models import SiteConfig

_JSONLD_SCRIPT_RE = re.compile(
    r"""<script\b[^>]*\btype\s*=\s*["']application/ld\+json["'][^>]*>(.*?)</script>""",
    re.IGNORECASE | re.DOTALL,
)


def _matches_type(node: dict[str, object], target_type: str) -> bool:
    raw_type = node.get("@type")
    if isinstance(raw_type, str):
        return raw_type.lower() == target_type.lower()
    if isinstance(raw_type, list):
        return any(isinstance(t, str) and t.lower() == target_type.lower() for t in raw_type)
    return False


def _collect_nodes(payload: object, target_type: str, out: list[dict[str, object]]) -> None:
    if isinstance(payload, list):
        for entry in payload:
            _collect_nodes(entry, target_type, out)
        return
    if not isinstance(payload, dict):
        return
    if _matches_type(payload, target_type):
        out.append(payload)
    graph = payload.get("@graph")
    if isinstance(graph, list):
        _collect_nodes(graph, target_type, out)
    elements = payload.get("itemListElement")
    if isinstance(elements, list):
        for element in elements:
            if isinstance(element, dict) and "item" in element:
                _collect_nodes(element["item"], target_type, out)
            else:
                _collect_nodes(element, target_type, out)


def _resolve_path(node: dict[str, object], path: str) -> object:
    current: object = node
    for segment in path.split("."):
        if isinstance(current, dict):
            current = current.get(segment)
        elif isinstance(current, list):
            if segment.isdigit():
                idx = int(segment)
                current = current[idx] if 0 <= idx < len(current) else None
            elif current and isinstance(current[0], dict):
                current = current[0].get(segment)
            else:
                return None
        else:
            return None
        if current is None:
            return None
    return current


def _scalar_to_str(value: object) -> str:
    if value is None:
        return ""
    if isinstance(value, bool):
        return str(value).lower()
    if isinstance(value, (str, int, float)):
        return str(value)
    return ""


def extract_jsonld(html: str, config: SiteConfig) -> list[dict[str, str]]:
    """Extract candidate rows from JSON-LD script blocks matching config.jsonld_type."""
    matched_nodes: list[dict[str, object]] = []
    for match in _JSONLD_SCRIPT_RE.finditer(html):
        raw_json = match.group(1).strip()
        if not raw_json:
            continue
        try:
            payload: object = json.loads(raw_json)
        except json.JSONDecodeError:
            continue
        _collect_nodes(payload, config.jsonld_type, matched_nodes)

    rows: list[dict[str, str]] = []
    for node in matched_nodes:
        row: dict[str, str] = {}
        has_value = False
        for spec in config.fields:
            path = spec.jsonld_path if spec.jsonld_path is not None else spec.name
            raw_val = _resolve_path(node, path)
            text = _scalar_to_str(raw_val)
            row[spec.name] = text
            if text.strip():
                has_value = True
        if has_value:
            rows.append(row)
    return rows
