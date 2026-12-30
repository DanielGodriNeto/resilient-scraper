"""Layer 3 extraction: Scrapling adaptive relocation for minor page edits (0 token).

Measured limit (Scrapling 0.5.4): adaptive relocation returns only the first matched
element and only succeeds on minor edits. On a complete redesign, relocation scores
drop below the 40% minimum. Do NOT lower the percentage threshold.
"""

import re
from pathlib import Path

from scrapling.parser import Selector

from resilient_scraper.css_extract import extract_css
from resilient_scraper.models import SiteConfig

_CSS_IDENT_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_-]*$")
_ADAPTIVE_MIN_PERCENTAGE = 40


def _item_identifier(config: SiteConfig) -> str:
    return f"item:{config.name}"


def _field_identifier(config: SiteConfig, field_name: str) -> str:
    return f"field:{config.name}:{field_name}"


def _node_identity(element: Selector) -> object:
    if hasattr(element, "_root"):
        return element._root
    if hasattr(element, "_element"):
        return element._element
    return id(element)


def tree_position(element: Selector) -> tuple[int, ...]:
    """Return a unique DOM index path using underlying node identity."""
    indices: list[int] = []
    current: Selector | None = element
    while current is not None:
        parent = current.parent
        if parent is None:
            break
        current_id = _node_identity(current)
        pos = 0
        for sibling in parent.children:
            if _node_identity(sibling) is current_id:
                break
            pos += 1
        indices.append(pos)
        current = parent
    indices.reverse()
    return tuple(indices)


def _is_descendant_of(candidate: Selector, ancestor: Selector) -> bool:
    anc_pos = tree_position(ancestor)
    cand_pos = tree_position(candidate)
    return len(cand_pos) > len(anc_pos) and cand_pos[: len(anc_pos)] == anc_pos


def _segment_selector(element: Selector) -> str:
    tag = element.tag.lower()
    raw_classes = element.attrib.get("class")
    if isinstance(raw_classes, str) and raw_classes.strip():
        classes = [tok for tok in raw_classes.split() if _CSS_IDENT_RE.match(tok)]
        if classes:
            return f"{tag}." + ".".join(classes)
    for attr_name, attr_val in sorted(element.attrib.items()):
        if attr_name.startswith("data-") and isinstance(attr_val, str) and attr_val.strip():
            escaped = attr_val.replace('"', r"\"")
            return f'{tag}[{attr_name}="{escaped}"]'
    return tag


def _derive_relative_selector(root: Selector, target: Selector) -> str | None:
    root_pos = tree_position(root)
    parts: list[str] = []
    current: Selector | None = target
    while current is not None:
        if tree_position(current) == root_pos:
            break
        parts.append(_segment_selector(current))
        current = current.parent
    if current is None or not parts:
        return None
    parts.reverse()
    return " > ".join(parts)


def _derive_item_selector(items: list[Selector]) -> str | None:
    if not items:
        return None
    tags = {item.tag.lower() for item in items}
    if len(tags) != 1:
        return None
    tag = next(iter(tags))
    common_classes: set[str] | None = None
    for item in items:
        raw_classes = item.attrib.get("class")
        classes = (
            {tok for tok in raw_classes.split() if _CSS_IDENT_RE.match(tok)}
            if isinstance(raw_classes, str)
            else set()
        )
        common_classes = classes if common_classes is None else (common_classes & classes)
    if common_classes:
        return f"{tag}." + ".".join(sorted(common_classes))
    return tag


def save_fingerprints(
    html: str,
    config: SiteConfig,
    storage_file: Path,
    selectors: dict[str, str] | None = None,
) -> None:
    """Persist adaptive element fingerprints after a validated run."""
    storage_file.parent.mkdir(parents=True, exist_ok=True)
    document = Selector(
        html,
        url=config.url,
        adaptive=True,
        storage_args={"storage_file": str(storage_file), "url": config.url},
    )
    item_selector = (selectors.get("item") if selectors else None) or config.item_selector
    items = document.css(
        item_selector,
        identifier=_item_identifier(config),
        auto_save=True,
    )
    if not items:
        return
    first_item = items[0]
    for spec in config.fields:
        field_selector = (selectors.get(spec.name) if selectors else None) or spec.selector
        matches = first_item.css(field_selector)
        if matches:
            document.save(matches[0], _field_identifier(config, spec.name))


def extract_adaptive(
    html: str,
    config: SiteConfig,
    storage_file: Path,
) -> tuple[list[dict[str, str]], dict[str, str]]:
    """Attempt Layer 3 adaptive relocation at percentage=40 and return (rows, selectors)."""
    if not storage_file.is_file():
        return [], {}

    document = Selector(
        html,
        url=config.url,
        adaptive=True,
        storage_args={"storage_file": str(storage_file), "url": config.url},
    )
    item_data = document.retrieve(_item_identifier(config))
    if not item_data:
        return [], {}

    relocated_items = document.relocate(
        item_data,
        percentage=_ADAPTIVE_MIN_PERCENTAGE,
        selector_type=True,
    )
    if not relocated_items:
        return [], {}

    first_item = relocated_items[0]
    similar = first_item.find_similar(
        similarity_threshold=0.2,
        ignore_attributes=("href", "src"),
        match_text=False,
    )

    seen_positions: set[tuple[int, ...]] = set()
    items: list[Selector] = []
    for candidate in (first_item, *similar):
        pos = tree_position(candidate)
        if pos not in seen_positions:
            seen_positions.add(pos)
            items.append(candidate)
    items.sort(key=tree_position)

    item_selector = _derive_item_selector(items)
    if not item_selector:
        return [], {}

    deduced: dict[str, str] = {"item": item_selector}
    for spec in config.fields:
        field_data = document.retrieve(_field_identifier(config, spec.name))
        if not field_data:
            if spec.required:
                return [], {}
            continue
        relocated_fields = document.relocate(
            field_data,
            percentage=_ADAPTIVE_MIN_PERCENTAGE,
            selector_type=True,
        )
        matched_target: Selector | None = None
        for cand in relocated_fields:
            if _is_descendant_of(cand, first_item):
                matched_target = cand
                break
        if matched_target is None:
            if spec.required:
                return [], {}
            continue
        rel_sel = _derive_relative_selector(first_item, matched_target)
        if rel_sel is None:
            if spec.required:
                return [], {}
            continue
        deduced[spec.name] = rel_sel

    rows = extract_css(html, config, deduced)
    if not rows:
        return [], {}
    return rows, deduced
