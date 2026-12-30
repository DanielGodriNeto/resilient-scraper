"""TOML site configuration loader and validator."""

import tomllib
from pathlib import Path

from resilient_scraper.errors import ConfigError
from resilient_scraper.models import DecimalSep, FieldSpec, FieldType, SiteConfig

_VALID_FIELD_TYPES: tuple[FieldType, ...] = ("text", "currency", "number", "url")
_VALID_DECIMAL_SEPS: tuple[DecimalSep, ...] = (".", ",")


def _require_str(data: dict[str, object], key: str, context: str) -> str:
    value = data.get(key)
    if not isinstance(value, str) or not value.strip():
        raise ConfigError(f"{context}: '{key}' must be a non-empty string")
    return value.strip()


def _optional_str(data: dict[str, object], key: str, context: str) -> str | None:
    if key not in data:
        return None
    value = data[key]
    if value is None:
        return None
    if not isinstance(value, str) or not value.strip():
        raise ConfigError(f"{context}: '{key}' must be a non-empty string when set")
    return value.strip()


def _optional_bool(data: dict[str, object], key: str, default: bool, context: str) -> bool:
    if key not in data:
        return default
    value = data[key]
    if not isinstance(value, bool):
        raise ConfigError(f"{context}: '{key}' must be a boolean")
    return value


def _optional_int(data: dict[str, object], key: str, default: int, context: str) -> int:
    if key not in data:
        return default
    value = data[key]
    if isinstance(value, bool) or not isinstance(value, int):
        raise ConfigError(f"{context}: '{key}' must be an integer")
    return value


def _optional_float(data: dict[str, object], key: str, default: float, context: str) -> float:
    if key not in data:
        return default
    value = data[key]
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ConfigError(f"{context}: '{key}' must be a number")
    return float(value)


def _parse_field(raw: object, index: int) -> FieldSpec:
    context = f"fields[{index}]"
    if not isinstance(raw, dict):
        raise ConfigError(f"{context}: each field must be a table")
    name = _require_str(raw, "name", context)
    selector = _require_str(raw, "selector", context)
    raw_type = raw.get("type", "text")
    if raw_type not in _VALID_FIELD_TYPES:
        raise ConfigError(f"{context}: invalid type {raw_type!r}; expected {_VALID_FIELD_TYPES}")
    required = _optional_bool(raw, "required", True, context)
    key = _optional_bool(raw, "key", False, context)
    jsonld_path = _optional_str(raw, "jsonld_path", context)
    return FieldSpec(
        name=name,
        selector=selector,
        type=raw_type,
        required=required,
        key=key,
        jsonld_path=jsonld_path,
    )


def _validate_site_fields(fields: tuple[FieldSpec, ...], unique_by: str | None) -> None:
    if not fields:
        raise ConfigError("config: 'fields' must contain at least one field")
    seen_names: set[str] = set()
    key_fields: list[str] = []
    for spec in fields:
        if spec.name in seen_names:
            raise ConfigError(f"config: duplicate field name '{spec.name}'")
        seen_names.add(spec.name)
        if spec.key:
            key_fields.append(spec.name)
    if len(key_fields) > 1:
        raise ConfigError(f"config: at most one field may set key = true, got {key_fields}")
    if unique_by is not None and unique_by not in seen_names:
        raise ConfigError(f"config: unique_by='{unique_by}' does not match any field name")


def load_config(path: Path) -> SiteConfig:
    """Load and strictly validate a TOML site configuration file."""
    if not path.is_file():
        raise ConfigError(f"config file not found: {path}")
    try:
        raw_text = path.read_text(encoding="utf-8")
        data = tomllib.loads(raw_text)
    except (OSError, tomllib.TOMLDecodeError) as exc:
        raise ConfigError(f"failed to parse config {path}: {exc}") from exc

    name = _require_str(data, "name", "config")
    url = _require_str(data, "url", "config")
    item_selector = _require_str(data, "item", "config")

    raw_fields = data.get("fields")
    if not isinstance(raw_fields, list):
        raise ConfigError("config: 'fields' must be a list of tables")
    fields = tuple(_parse_field(entry, idx) for idx, entry in enumerate(raw_fields))

    min_items = _optional_int(data, "min_items", 1, "config")
    if min_items < 0:
        raise ConfigError("config: 'min_items' must be >= 0")

    max_drop_ratio = _optional_float(data, "max_drop_ratio", 0.5, "config")
    if not (0.0 <= max_drop_ratio <= 1.0):
        raise ConfigError("config: 'max_drop_ratio' must be between 0.0 and 1.0")

    min_delay_s = _optional_float(data, "min_delay_s", 2.0, "config")
    if min_delay_s < 0.0:
        raise ConfigError("config: 'min_delay_s' must be >= 0.0")

    unique_by = _optional_str(data, "unique_by", "config")
    jsonld_type = _optional_str(data, "jsonld_type", "config") or "Product"

    raw_sep = data.get("decimal_sep", ".")
    if raw_sep not in _VALID_DECIMAL_SEPS:
        raise ConfigError(f"config: invalid decimal_sep {raw_sep!r}; expected '.' or ','")

    _validate_site_fields(fields, unique_by)

    return SiteConfig(
        name=name,
        url=url,
        item_selector=item_selector,
        fields=fields,
        min_items=min_items,
        max_drop_ratio=max_drop_ratio,
        unique_by=unique_by,
        jsonld_type=jsonld_type,
        decimal_sep=raw_sep,
        min_delay_s=min_delay_s,
    )
