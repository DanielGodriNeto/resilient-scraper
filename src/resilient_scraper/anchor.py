"""Layer 4 extraction: known-value anchoring for full redesigns (0 token)."""

import math
import re
from collections import Counter

from scrapling.parser import Selector

from resilient_scraper.adaptive import tree_position
from resilient_scraper.clean import normalize_whitespace, parse_number
from resilient_scraper.css_extract import extract_css
from resilient_scraper.models import DecimalSep, FieldSpec, SiteConfig

_CSS_IDENT_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_-]*$")
_NOISE_TAGS = frozenset({"script", "style", "noscript", "template", "svg", "head", "meta", "link"})
_STRIKE_TAGS = frozenset({"del", "s", "strike"})
_OLD_PRICE_CLASS_TOKENS = frozenset({"old", "was", "strike", "strikethrough", "compare", "orig"})


def _find_key_spec(config: SiteConfig) -> FieldSpec | None:
    for spec in config.fields:
        if spec.key:
            return spec
    return None


def _node_classes(element: Selector) -> set[str]:
    raw_classes = element.attrib.get("class")
    if not isinstance(raw_classes, str):
        return set()
    return {tok for tok in raw_classes.split() if _CSS_IDENT_RE.match(tok)}


def _is_strikethrough(element: Selector, root: Selector) -> bool:
    root_pos = tree_position(root)
    current: Selector | None = element
    while current is not None:
        tag = current.tag.lower()
        if tag in _STRIKE_TAGS:
            return True
        classes = {cls.lower() for cls in _node_classes(current)}
        for token in classes:
            parts = set(re.split(r"[-_]", token))
            if parts & _OLD_PRICE_CLASS_TOKENS:
                return True
        style = current.attrib.get("style")
        if isinstance(style, str) and "line-through" in style.lower():
            return True
        if tree_position(current) == root_pos:
            break
        current = current.parent
    return False


def _element_raw_value(element: Selector, spec: FieldSpec) -> str:
    if spec.type == "url":
        href = element.attrib.get("href")
        if isinstance(href, str) and href.strip():
            return href
    return str(element.get_all_text())


def _value_matches(
    element: Selector,
    spec: FieldSpec,
    known_value: object,
    decimal_sep: DecimalSep,
) -> bool:
    if known_value is None:
        return False
    raw = _element_raw_value(element, spec)
    if spec.type in ("currency", "number"):
        if not isinstance(known_value, (int, float)) or isinstance(known_value, bool):
            return False
        parsed = parse_number(raw, decimal_sep)
        if not isinstance(parsed, (int, float)) or isinstance(parsed, bool):
            return False
        return math.isclose(float(parsed), float(known_value), abs_tol=1e-6)
    return normalize_whitespace(raw) == normalize_whitespace(str(known_value))


def _relative_selector(root: Selector, target: Selector) -> str | None:
    root_pos = tree_position(root)
    parts: list[str] = []
    current: Selector | None = target
    while current is not None:
        if tree_position(current) == root_pos:
            break
        tag = current.tag.lower()
        classes = sorted(_node_classes(current))
        if classes:
            parts.append(f"{tag}." + ".".join(classes))
        else:
            parts.append(tag)
        current = current.parent
    if current is None or not parts:
        return None
    parts.reverse()
    return " > ".join(parts)


def _find_key_anchors(
    document: Selector,
    known_keys: set[str],
) -> list[tuple[Selector, str]]:
    anchors: list[tuple[Selector, str]] = []
    for element in document.below_elements:
        if element.tag.lower() in _NOISE_TAGS:
            continue
        text = normalize_whitespace(str(element.get_all_text()))
        if text not in known_keys:
            continue
        has_matching_child = any(
            child.tag.lower() not in _NOISE_TAGS
            and normalize_whitespace(str(child.get_all_text())) == text
            for child in element.below_elements
        )
        if not has_matching_child:
            anchors.append((element, text))
    return anchors


def _highest_single_key_ancestor(
    anchor: Selector,
    anchor_key: str,
    keys_by_pos: dict[tuple[int, ...], set[str]],
) -> Selector:
    best = anchor
    for ancestor in anchor.iterancestors():
        if ancestor.tag.lower() in ("html", "body"):
            break
        pos = tree_position(ancestor)
        contained = keys_by_pos.get(pos, set())
        if len(contained) == 1 and anchor_key in contained:
            best = ancestor
        else:
            break
    return best


def _common_classes(roots: list[Selector]) -> set[str]:
    common: set[str] | None = None
    for root in roots:
        classes = _node_classes(root)
        common = classes if common is None else (common & classes)
    return common or set()


def _select_item_roots(
    anchors: list[tuple[Selector, str]],
    min_matches: int,
) -> tuple[list[tuple[Selector, str]], str] | None:
    keys_by_pos: dict[tuple[int, ...], set[str]] = {}
    for element, key_val in anchors:
        pos = tree_position(element)
        keys_by_pos.setdefault(pos, set()).add(key_val)
        for ancestor in element.iterancestors():
            anc_pos = tree_position(ancestor)
            keys_by_pos.setdefault(anc_pos, set()).add(key_val)

    raw_candidates: list[tuple[Selector, str, tuple[int, ...]]] = []
    for anchor, key_val in anchors:
        root = _highest_single_key_ancestor(anchor, key_val, keys_by_pos)
        raw_candidates.append((root, key_val, tree_position(root)))

    # Group by (tag, frozenset(classes)) and also by (tag, single_class) so cards with
    # extra modifier classes (e.g. "card" + "card featured") stay grouped together.
    groups: dict[
        tuple[str, frozenset[str]] | tuple[str, str],
        list[tuple[Selector, str, tuple[int, ...]]],
    ] = {}
    for root, key_val, pos in raw_candidates:
        tag_lower = root.tag.lower()
        classes = _node_classes(root)
        exact_sig = (tag_lower, frozenset(classes))
        groups.setdefault(exact_sig, []).append((root, key_val, pos))
        for cls in classes:
            groups.setdefault((tag_lower, cls), []).append((root, key_val, pos))

    if not groups:
        return None

    best_group: list[tuple[Selector, str, tuple[int, ...]]] = []
    best_score = (-1, -1)
    for candidates in groups.values():
        unique_by_pos: dict[tuple[int, ...], tuple[Selector, str, tuple[int, ...]]] = {}
        for entry in candidates:
            unique_by_pos.setdefault(entry[2], entry)
        deduped = list(unique_by_pos.values())
        distinct_keys = {entry[1] for entry in deduped}
        shared_count = len(_common_classes([entry[0] for entry in deduped]))
        score = (len(distinct_keys), shared_count)
        if score > best_score:
            best_score = score
            best_group = deduped

    if best_score[0] < min_matches:
        return None

    # Deduplicate so each known key maps to one root in DOM order.
    best_group.sort(key=lambda entry: entry[2])
    chosen: list[tuple[Selector, str]] = []
    seen_keys: set[str] = set()
    for root, key_val, _ in best_group:
        if key_val not in seen_keys:
            seen_keys.add(key_val)
            chosen.append((root, key_val))

    roots = [root for root, _ in chosen]
    tags = {root.tag.lower() for root in roots}
    if len(tags) != 1:
        return None
    tag = next(iter(tags))

    common_classes = _common_classes(roots)
    item_selector = f"{tag}." + ".".join(sorted(common_classes)) if common_classes else tag
    return chosen, item_selector


def _vote_field_selector(
    roots_with_keys: list[tuple[Selector, str]],
    known_by_key: dict[str, dict[str, object]],
    spec: FieldSpec,
    decimal_sep: DecimalSep,
) -> str | None:
    votes: Counter[str] = Counter()
    total_roots_compared = 0
    saw_strikethrough_only = False

    for root, key_val in roots_with_keys:
        known_row = known_by_key.get(key_val)
        if known_row is None:
            continue
        known_val = known_row.get(spec.name)
        if known_val is None:
            continue
        total_roots_compared += 1

        matching: list[Selector] = []
        for elem in root.below_elements:
            if elem.tag.lower() in _NOISE_TAGS:
                continue
            if _value_matches(elem, spec, known_val, decimal_sep):
                matching.append(elem)

        # Keep only the deepest matching elements (avoid parent wrappers duplicating child text).
        match_positions = [tree_position(elem) for elem in matching]
        deepest: list[Selector] = []
        for elem, pos in zip(matching, match_positions, strict=True):
            is_parent = any(
                len(other) > len(pos) and other[: len(pos)] == pos for other in match_positions
            )
            if not is_parent:
                deepest.append(elem)

        if not deepest:
            continue

        non_strike = [elem for elem in deepest if not _is_strikethrough(elem, root)]
        if spec.type in ("currency", "number") and not non_strike:
            saw_strikethrough_only = True
            continue
        candidates = non_strike if spec.type in ("currency", "number") else deepest

        seen_rel_in_root: set[str] = set()
        for cand in candidates:
            rel = _relative_selector(root, cand)
            if rel is not None and rel not in seen_rel_in_root:
                seen_rel_in_root.add(rel)
                votes[rel] += 1

    if saw_strikethrough_only and not votes:
        return None
    if not votes:
        return None

    ranked = votes.most_common()
    top_sel, top_count = ranked[0]
    if len(ranked) >= 2 and ranked[1][1] == top_count:
        return None

    total_votes = sum(votes.values())
    if top_count * 2 <= total_votes:
        return None
    if spec.required and total_roots_compared > 0 and top_count * 2 <= total_roots_compared:
        return None
    return top_sel


def _refinds_all_roots(
    document: Selector,
    item_selector: str,
    chosen_roots: list[Selector],
) -> bool:
    found = document.css(item_selector)
    found_positions = {tree_position(el) for el in found}
    return all(tree_position(root) in found_positions for root in chosen_roots)


def extract_anchored(
    html: str,
    config: SiteConfig,
    known_rows: list[dict[str, object]],
) -> tuple[list[dict[str, str]], dict[str, str]]:
    """Recover a full redesign using known values from the last validated run."""
    key_spec = _find_key_spec(config)
    if key_spec is None or not known_rows:
        return [], {}

    known_by_key: dict[str, dict[str, object]] = {}
    for row in known_rows:
        raw_key = row.get(key_spec.name)
        if raw_key is None:
            continue
        norm_key = normalize_whitespace(str(raw_key))
        if norm_key:
            known_by_key[norm_key] = row

    total_known = len(known_by_key)
    if total_known == 0:
        return [], {}
    min_matches = min(total_known, max(3, math.ceil(total_known * 0.5)))

    document = Selector(html)
    anchors = _find_key_anchors(document, set(known_by_key.keys()))
    if len({key for _, key in anchors}) < min_matches:
        return [], {}

    selected = _select_item_roots(anchors, min_matches)
    if selected is None:
        return [], {}
    chosen_roots_with_keys, item_selector = selected
    chosen_roots = [root for root, _ in chosen_roots_with_keys]

    if not _refinds_all_roots(document, item_selector, chosen_roots):
        return [], {}

    deduced: dict[str, str] = {"item": item_selector}
    for spec in config.fields:
        sel = _vote_field_selector(
            chosen_roots_with_keys,
            known_by_key,
            spec,
            config.decimal_sep,
        )
        if sel is None:
            if spec.required:
                return [], {}
            continue
        deduced[spec.name] = sel

    rows = extract_css(html, config, deduced)
    if not rows:
        return [], {}
    return rows, deduced
