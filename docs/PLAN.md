# Technical Plan: `resilient-scraper`

Package: `resilient_scraper` | Python: 3.14 (Windows & Linux, UTF-8)
Dependencies: `scrapling>=0.4.15` (tested against `0.5.4`), `openpyxl` | Dev: `pytest`, `ruff`

## 1. Problem & User
- **User**: Upwork clients and analysts who collect recurring structured data from web pages into spreadsheets.
- **Problem**: Traditional CSS scrapers break silently or crash after site redesigns, while sending every page to an LLM is expensive and non-deterministic.
- **Goal**: Extract data through a cheapest-first cascade (0 tokens whenever possible), validate every recovered result before accepting it, and export clean, formula-safe CSV/XLSX files.

## 2. Out of Scope
- Bypassing logins, paywalls, rate limits, or CAPTCHAs (never pass `solve_cloudflare`).
- Any LLM provider SDK, API key management, or cloud hosting.
- Distributed queues, databases, web dashboards, or GUI.
- Automatically accepting unvalidated output from adaptive matching, anchoring, or LLM repair.
- Non-`StealthyFetcher` HTTP clients for page fetching (except stdlib `urllib.request` for `robots.txt` with explicit timeout).

## 3. Architecture Diagrams

```mermaid
flowchart TD
    A["CLI: local file or URL"] --> B{"Local HTML?"}
    B -- Yes --> C["Read UTF-8 HTML"]
    B -- No --> D["http/https check + robots.txt + host delay + StealthyFetcher"]
    C --> E["SHA-256 hash cache check"]
    D --> E
    E -- Hit --> Z["Emit cached rows + report"]
    E -- Miss --> L1["Layer 1: JSON-LD via jsonld_path (0 token)"]
    L1 -- Extracted --> V1["Clean + Validate"]
    V1 -- Pass --> W["Save state, fingerprints, cache, CSV/XLSX, report"]
    V1 -- Fail --> L2["Layer 2: TOML CSS selectors (0 token)"]
    L1 -- None --> L2
    L2 -- Extracted --> V2["Clean + Validate"]
    V2 -- Pass --> W
    V2 -- Fail --> L2S{"saved_selectors present?"}
    L2 -- None --> L2S
    L2S -- Yes --> S2["Try saved_selectors"] --> V2S["Clean + Validate"]
    V2S -- Pass --> W
    V2S -- Fail --> L3["Layer 3: Scrapling adaptive, min 40% (0 token)"]
    L2S -- No --> L3
    L3 -- Extracted --> V3["Clean + Validate"]
    V3 -- Pass --> W
    V3 -- Fail --> L4["Layer 4: Known-value anchoring (0 token)"]
    L3 -- None --> L4
    L4 -- Extracted --> V4["Clean + Validate"]
    V4 -- Pass --> W
    V4 -- Fail --> Q{"Repair enabled and layout unused?"}
    L4 -- None --> Q
    Q -- Yes --> L5["Layer 5: CommandRepairer stdin/stdout"]
    L5 --> RL["Persist attempt in repair.json"]
    RL --> V5["Extract + Clean + Validate"]
    V5 -- Pass --> W
    V5 -- Fail --> F["Fail clearly; keep RunState and output unchanged"]
    Q -- No --> F
```

```mermaid
sequenceDiagram
    participant U as CLI
    participant P as Pipeline
    participant C as Site State
    participant E as Extractors L1-L4
    participant R as CommandRepairer
    participant V as Clean and Validator
    participant X as Exporter

    U->>P: run(config, source, repair=on)
    P->>C: lookup(sha256(html)) in state.json
    C-->>P: miss
    P->>E: L1 JSON-LD -> none
    P->>E: L2 TOML CSS and saved_selectors -> 0 items
    P->>E: L3 adaptive (percentage=40) -> no match
    P->>E: L4 known-value anchoring using last good rows
    E-->>P: candidate rows and deduced selectors
    P->>V: clean + validate(rows, config, last_good_count)
    V-->>P: fail (broken page)
    P->>C: check layout_signature in repair.json
    C-->>P: unused
    P->>R: suggest(reduced_html, config) [max 1 call]
    R-->>P: validated selector map
    P->>C: record layout_signature in repair.json
    P->>E: extract with repaired selectors
    E-->>P: candidate rows
    P->>V: clean + validate(rows, config, last_good_count)
    V-->>P: fail
    P-->>U: ValidationError + report (RunState and output untouched)
    Note over X,C: Fingerprints, RunState, saved_selectors, and CSV/XLSX update only after validation passes.
```

## 4. Modules & Main Signatures
All I/O stays at the edges (`cli`, `fetch`, `state`, `export`, `repair`). Core extraction, anchoring, cleaning, and validation use pure functions and strict types (no `Any`).

| Module | Responsibility | Key Signatures |
| --- | --- | --- |
| `models.py` | Frozen dataclasses & enums | `Layer`, `FieldType`, `FieldSpec`, `SiteConfig`, `RunState`, `RepairLog`, `ValidationResult`, `RunReport` |
| `errors.py` | Typed error hierarchy | `ScraperError`, `ConfigError`, `FetchError`, `ValidationError`, `RepairError` |
| `config.py` | Load/validate TOML site config | `load_config(path: Path) -> SiteConfig` |
| `jsonld.py` | Layer 1: parse `<script type="application/ld+json">` via `jsonld_path` | `extract_jsonld(html: str, config: SiteConfig) -> list[dict[str, str]]` |
| `css_extract.py` | Layer 2: extract rows via TOML or `saved_selectors` | `extract_css(html: str, config: SiteConfig, selectors: dict[str, str] | None = None) -> list[dict[str, str]]` |
| `adaptive.py` | Layer 3: Scrapling adaptive (`percentage=40`) for minor edits; save fingerprints post-validation | `save_fingerprints(html: str, config: SiteConfig, storage_file: Path) -> None`, `extract_adaptive(html: str, config: SiteConfig, storage_file: Path) -> tuple[list[dict[str, str]], dict[str, str]]` |
| `anchor.py` | Layer 4: known-value anchoring for full redesigns (0 token) | `extract_anchored(html: str, config: SiteConfig, known_rows: list[dict[str, object]]) -> tuple[list[dict[str, str]], dict[str, str]]` |
| `clean.py` | Trim whitespace, parse currency/numbers using `decimal_sep`, deduplicate | `clean_rows(rows: list[dict[str, str]], config: SiteConfig) -> list[dict[str, object]]` |
| `validate.py` | Check types, required fields, `min_items`, baseline drift vs last good run | `validate_rows(rows: list[dict[str, object]], config: SiteConfig, last_count: int | None) -> ValidationResult` |
| `state.py` | Slug-scoped dir, SHA-256 hash, structural layout signature, atomic JSON writes | `site_slug(name: str) -> str`, `load_state(path: Path) -> RunState`, `save_state(path: Path, state: RunState) -> None`, `load_repair_log(path: Path) -> RepairLog`, `save_repair_log(path: Path, log: RepairLog) -> None`, `content_hash(html: str) -> str`, `layout_signature(html: str) -> str` |
| `fetch.py` | `http`/`https` check, `robots.txt` with timeout (fail-closed), persistent per-host delay, `StealthyFetcher` wrapper | `fetch_html(url: str, *, state_dir: Path, min_delay_s: float, timeout_s: int) -> str` |
| `repair.py` | Layer 5: `Repairer` Protocol, DOM-pruning HTML reducer, `CommandRepairer` (stdin/stdout, no shell) | `reduce_html(html: str, max_chars: int) -> str`, `CommandRepairer.suggest(reduced_html: str, config: SiteConfig) -> dict[str, str]` |
| `export.py` | Neutralize string formulas; write CSV and native-typed XLSX | `sanitize_cell(value: object) -> object`, `export_csv(...)`, `export_xlsx(...)` |
| `pipeline.py` | Orchestrate cache -> L1 -> L2 -> L3 -> L4 -> L5 -> validate -> persist -> report | `run_pipeline(config: SiteConfig, html: str, *, state_dir: Path, repairer: Repairer | None = None) -> tuple[list[dict[str, object]], RunReport]` |
| `cli.py` | `argparse` entrypoint (`--config`, `--input`/`--url`, `--out`, `--format`, `--state-dir`, `--report`, `--repair-cmd`) | `main(argv: list[str] | None = None) -> int` |

### Layer 3 — Adaptive Matching Limit & Relative Selectors
Uses `from scrapling.parser import Selector` with `Selector(html, url=u, adaptive=True, storage_args={"storage_file": str(storage_file), "url": u})`, `css(sel, identifier='', adaptive=False, auto_save=False, percentage=40)`, `relocate(el, percentage=40, selector_type=False)`, and `find_similar(similarity_threshold=0.2, ignore_attributes=('href', 'src'), match_text=False)`.
- **Measured limit (Scrapling 0.5.4)**: Adaptive relocation returns only the first matched element and only handles minor edits. On a complete redesign (`li.product > h3.name/span.price` to `article.card > h2.card-title/strong.amount`), relocation scored **28%, 39%, and 36%**—all below the 40% minimum. Do **not** lower `percentage`, because doing so increases the risk of matching wrong elements.
- **Relative selector derivation**: Walk from the relocated element up to its item root; prefer stable `data-*` attributes, then tag + class tokens, falling back to a direct-child tag path (never rely on rigid `id` or `nth-child`, even if `element.generate_css_selector` produces one). Verify sibling items retain required fields.
- Call `save_fingerprints(...)` **only after** `validate_rows` passes.

### Layer 4 — Known-Value Anchoring Algorithm (`anchor.py`, 0 token)
Recovers full redesigns using the last good rows saved in `RunState.cached_rows`:
1. **Key anchors**: Using the configured key field (`key = true`, e.g., product name), find elements whose normalized text matches a known key value. Require at least `min(total_known, max(3, ceil(total_known * 0.5)))` distinct matched values; otherwise refuse.
2. **Item root**: For each anchor, walk to the highest ancestor containing **exactly one** known key value. Keep candidate roots consistent with item structure (preventing a repeated key in a footer or nav menu from polluting roots). Derive the item selector as `tag` + classes common to those roots; it must re-find all item roots so newly added products are captured too.
3. **Field voting**: Inside each root, find elements whose converted value equals the corresponding previous record's value, and vote for the most common relative CSS selector (changed values like an updated price simply do not vote). Refuse if any required field lacks a majority or if the top two selectors tie (e.g., old strikethrough price next to a new price).
4. **Validate & save**: Extract all items with the deduced selectors, run `clean_rows` + `validate_rows`, and only then persist the deduced selectors in `RunState.saved_selectors`. Never rewrite the user's TOML config.

### HTML Pruning for Repair (`reduce_html`)
Remove `<script>`, `<style>`, `<svg>`, HTML comments, and non-structural attributes (keep tag names, `id`, `class`, `data-*`, `href`, and short trimmed text) before applying `max_chars`.

## 5. Data Model
- `FieldType`: `Literal["text", "currency", "number", "url"]`
- `FieldSpec(name: str, selector: str, type: FieldType = "text", required: bool = True, key: bool = False, jsonld_path: str | None = None)`
- `SiteConfig(name: str, url: str, item_selector: str, fields: tuple[FieldSpec, ...], min_items: int = 1, max_drop_ratio: float = 0.5, unique_by: str | None = None, jsonld_type: str = "Product", decimal_sep: Literal[".", ","] = ".", min_delay_s: float = 2.0)`
- `RunState(last_hash: str | None, last_good_count: int | None, saved_selectors: dict[str, str], cached_rows: list[dict[str, object]])`
- `RepairLog(attempted_signatures: dict[str, str])` — maps `layout_signature(html)` to `"ok"` / `"failed"`, persisted separately from `RunState`.
- `ValidationResult(ok: bool, errors: tuple[str, ...])`
- `Layer`: `Literal["cache", "jsonld", "css", "adaptive", "anchor", "repair"]`
- `RunReport(layer: Layer, items: int, llm_calls: int, cache_hit: bool, repaired: bool, warnings: tuple[str, ...])`

All site state lives under `<state-dir>/<site_slug(config.name)>/` (`state.json`, `repair.json`, `fingerprints.db`). Host rate-limit timestamps live in `<state-dir>/fetch_times.json`. All JSON writes use UTF-8 via temp file + `os.replace`.

## 6. Error Handling
- Base exception `ScraperError` maps to non-zero CLI exit code with a concise stderr message.
- `ConfigError`: missing required TOML keys, invalid `FieldType`/`decimal_sep`/`min_items`/`max_drop_ratio`, or multiple `key = true` fields.
- `FetchError`: non-`http`/`https` URL, `robots.txt` disallowed/timeout/error (fail-closed), non-HTML/empty response, or `StealthyFetcher` failure.
- `ValidationError`: missing required fields, failed numeric/currency parsing, `len(rows) < min_items`, or item count drop exceeding `max_drop_ratio` vs `last_good_count`.
- `RepairError`: command timeout, non-zero exit code, malformed JSON, wrong key set (must equal `{"item", *field_names}`), empty value, or selector > 256 chars.
- **Fail-closed rule**: On validation failure, raise `ValidationError` and keep previous `RunState`, `fingerprints.db`, and CSV/XLSX untouched. Only `repair.json` persists the attempted `layout_signature` so a broken layout never triggers repeated paid calls.

## 7. Security
- **Formula injection**: In `sanitize_cell`, prefix only `str` values starting with `=`, `+`, `-`, `@`, `\t`, or `\r` with `'`. In XLSX, write `int`/`float` (including negative numbers) as native numeric cells and force `cell.data_type = "s"` on neutralized strings.
- **No shell execution**: `CommandRepairer` runs `subprocess.run(argv, input=payload, capture_output=True, text=True, shell=False, timeout=timeout_s)` using `shlex.split(cmd, posix=(os.name != "nt"))` or an explicit argument sequence.
- **Polite fetching**: Allow only `http`/`https` schemes; check `robots.txt` with explicit timeout and User-Agent before every fetch; persist per-host timestamps for `min_delay_s` across CLI runs (clock/sleeper injectable for tests); never pass `solve_cloudflare`; never bypass login, paywall, or CAPTCHA.
- **Untrusted HTML**: Parse HTML only as data. Never execute scripts or evaluate strings from pages or repairer responses.
- **Privacy & hygiene**: No secrets, tokens, personal paths, usernames, or provider SDKs in repo or logs.

## 8. Test Plan (Offline, UTF-8, < 30s)

### M1 Tests
- **Config**: valid TOML loads; missing required keys or bad `type`/`decimal_sep`/duplicate `key = true` raises `ConfigError`.
- **JSON-LD (L1)**: extracts nested `jsonld_path` (e.g., `offers.price`) across single object, list, and `@graph`; malformed JSON-LD falls back to L2; output passes `clean_rows` + `validate_rows`.
- **CSS (L2)**: extracts configured fields; handles missing optional field; tries `saved_selectors` when TOML fails; reports missing required field.
- **Cleaning**: collapses whitespace; parses `$1,299.50` (`decimal_sep="."`), `R$ 19,90` (`decimal_sep=","`), `"1.299"` (PT-BR thousands), and `"1,299"` (EN-US thousands) without 1000x errors; deduplicates by `unique_by`.
- **Validation**: rejects missing required value, invalid number, below `min_items`, and drop > `max_drop_ratio`.
- **CLI & CSV**: local HTML produces clean CSV and report; formula payload (`=CMD(...)`) is neutralized; validation failure exits non-zero and writes no CSV.

### M2 Tests
- **Adaptive (L3)**: minor DOM/class edit recovers with `report.layer == "adaptive"`, `report.llm_calls == 0`, and fingerprints saved only after validation.
- **Anchoring (L4)**:
  - `shop_v1.html` extracts with `report_v1.layer == "css"` and `llm_calls == 0`.
  - `shop_v2.html` (complete redesign) fails L2 and L3, recovers via L4 with `report_v2.layer == "anchor"`, `report_v2.llm_calls == 0`, and **identical cleaned rows** to `shop_v1.html`.
  - `v2` variant with 1 altered price and 1 new product extracts both correctly.
  - Too few known values -> L4 refuses.
  - Key value repeated in footer or nav menu does not confuse anchoring.
  - Old strikethrough price alongside new price -> tie or refusal, never silently wrong value.
- **Broken page**: `shop_v3_broken.html` fails validation; exits non-zero, writes no CSV, and leaves `last_good_count` and the previous CSV unchanged.
- **Cache & state**: identical HTML hash hits cache; two configs sharing `--state-dir` stay isolated by slug; atomic save preserves previous state on error.

### M3 Tests
- **Fetch**: rejects non-`http`/`https` schemes; `robots.txt` timeout/disallow raises `FetchError`; monkeypatched `StealthyFetcher` never receives `solve_cloudflare`; persistent per-host delay enforces `min_delay_s`.
- **Repair (L5)**: disabled by default; fake stdin/stdout `CommandRepairer` runs at most 1 call per `layout_signature` even when validation fails (persisted in `repair.json`); `saved_selectors` reused on next run; `reduce_html` strips `<script>`/`<style>`/`<svg>` before truncation; invalid JSON, wrong keys, or oversized selectors raise `RepairError`; `shell=False` and Windows-safe parsing verified.
- **XLSX**: exports valid `.xlsx` readable with `openpyxl`; preserves native numeric types including negative floats (`-12.50`) and neutralizes formula-injection strings with `data_type == "s"`.

## 9. Milestones & Exact Files

### M1 — Config, Extraction (L1/L2), Cleaning, Validation, Local CLI
- `pyproject.toml`
- `src/resilient_scraper/__init__.py`, `models.py`, `errors.py`, `config.py`
- `src/resilient_scraper/jsonld.py`, `css_extract.py`, `clean.py`, `validate.py`
- `src/resilient_scraper/export.py` (CSV + formula protection), `pipeline.py` (L1 + L2), `cli.py`
- `tests/test_config.py`, `tests/test_extract_m1.py`, `tests/test_clean_validate.py`, `tests/test_cli_m1.py`

### M2 — Adaptive (L3), Anchoring (L4), State, Cache, Report, Demo (v1/v2/v3)
- `src/resilient_scraper/adaptive.py`, `src/resilient_scraper/anchor.py`, `src/resilient_scraper/state.py`
- `src/resilient_scraper/pipeline.py` (cache, `saved_selectors`, L3, L4, post-validation fingerprints, report, fail-closed state)
- `src/resilient_scraper/cli.py` (`--state-dir`, `--report`)
- `examples/shop.toml`, `examples/shop_v1.html`, `examples/shop_v2.html`, `examples/shop_v3_broken.html`
- `tests/test_adaptive_demo.py`, `tests/test_anchor.py`, `tests/test_state_cache.py`

### M3 — Fetch, Optional Repair (L5), XLSX, Final README
- `src/resilient_scraper/fetch.py`, `src/resilient_scraper/repair.py`
- `src/resilient_scraper/export.py` (XLSX via `openpyxl`)
- `src/resilient_scraper/pipeline.py` (L5 hook, `repair.json`, max 1 call per layout signature)
- `src/resilient_scraper/cli.py` (`--url`, `--format xlsx`, `--repair-cmd`)
- `tests/test_fetch.py`, `tests/test_repair.py`, `tests/test_xlsx.py`
- `README.md` (states fictional demo data, honest note that L3 alone does not cover full redesigns, verified commands/outputs, limits)

## Decisions
- **Keep adaptive `percentage=40` and add L4 known-value anchoring**: Scrapling 0.5.4 scored 28%/39%/36% on a full redesign. Lowering the threshold risks matching wrong elements, so L3 stays conservative for minor edits while L4 handles full redesigns deterministically at 0 tokens.
- **Refuse on ambiguous anchors or tied field selectors**: If fewer than `min(total_known, max(3, ceil(0.5 * total_known)))` distinct key values match, a required field has no majority, or top selectors tie (e.g., strikethrough old price), L4 refuses rather than emitting silently wrong data.
- **Separate `repair.json` from `RunState`**: Keeps `RunState` strictly fail-closed on validation errors while preventing repeated LLM calls on unchanged broken layouts.
- **`layout_signature` instead of raw HTML hash for repair throttling**: Rotating timestamps or CSRF tokens would otherwise re-trigger paid L5 calls on unchanged layouts.
- **Explicit `decimal_sep` and `jsonld_path`**: Avoids silent 1000x currency parsing errors on ambiguous single-separator values and prevents silent drops of nested JSON-LD fields such as `offers.price`.
