"""Layer 2 extraction: extract rows using configured or saved CSS selectors."""

from scrapling.parser import Selector

from resilient_scraper.models import FieldSpec, SiteConfig


def _read_element_value(element: object, spec: FieldSpec) -> str:
    if isinstance(element, str):
        return element
    if spec.type == "url":
        attrib = getattr(element, "attrib", None)
        get_attr = getattr(attrib, "get", None)
        if callable(get_attr):
            href = get_attr("href")
            if isinstance(href, str) and href.strip():
                return str(href)
    get_text = getattr(element, "get_all_text", None)
    if callable(get_text):
        return str(get_text())
    return str(element)


def extract_css(
    html: str,
    config: SiteConfig,
    selectors: dict[str, str] | None = None,
) -> list[dict[str, str]]:
    """Extract raw row dictionaries using TOML selectors or an override mapping."""
    selector_map = selectors or {}
    item_selector = selector_map.get("item", config.item_selector)
    document = Selector(html)
    items = document.css(item_selector)

    rows: list[dict[str, str]] = []
    for item in items:
        row: dict[str, str] = {}
        for spec in config.fields:
            field_selector = selector_map.get(spec.name, spec.selector)
            matches = item.css(field_selector)
            row[spec.name] = _read_element_value(matches[0], spec) if matches else ""
        rows.append(row)
    return rows
