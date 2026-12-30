"""Frozen data models and type aliases for resilient_scraper."""

from dataclasses import dataclass, field
from typing import Literal

FieldType = Literal["text", "currency", "number", "url"]
DecimalSep = Literal[".", ","]
Layer = Literal["cache", "jsonld", "css", "adaptive", "anchor", "repair", "none"]

RowValue = str | float | int | None
RawRow = dict[str, str]
CleanRow = dict[str, object]


@dataclass(frozen=True)
class FieldSpec:
    """Extraction specification for a single column."""

    name: str
    selector: str
    type: FieldType = "text"
    required: bool = True
    key: bool = False
    jsonld_path: str | None = None


@dataclass(frozen=True)
class SiteConfig:
    """Configuration for a single target site."""

    name: str
    url: str
    item_selector: str
    fields: tuple[FieldSpec, ...]
    min_items: int = 1
    max_drop_ratio: float = 0.5
    unique_by: str | None = None
    jsonld_type: str = "Product"
    decimal_sep: DecimalSep = "."
    min_delay_s: float = 2.0


@dataclass(frozen=True)
class RunState:
    """Persisted state from the most recent validated run."""

    last_hash: str | None = None
    last_good_count: int | None = None
    saved_selectors: dict[str, str] = field(default_factory=dict)
    cached_rows: list[dict[str, object]] = field(default_factory=list)


@dataclass(frozen=True)
class RepairLog:
    """Persisted record of attempted layout signatures for optional repair."""

    attempted_signatures: dict[str, str] = field(default_factory=dict)


@dataclass(frozen=True)
class ValidationResult:
    """Outcome of validating cleaned rows."""

    ok: bool
    errors: tuple[str, ...] = ()


@dataclass(frozen=True)
class RunReport:
    """Summary metrics produced by a single pipeline run."""

    layer: Layer
    items: int
    llm_calls: int = 0
    cache_hit: bool = False
    repaired: bool = False
    warnings: tuple[str, ...] = ()
