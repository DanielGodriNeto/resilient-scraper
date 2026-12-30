# resilient-scraper

Config-driven web data collector that survives site redesigns using a cheapest-first cascade (0 tokens whenever possible) and exports clean, formula-safe CSV/XLSX spreadsheets.

> **Fictional demo data:** All example pages (`examples/shop_v1.html`, `examples/shop_v2.html`, `examples/shop_v3_broken.html`) and product rows in `examples/shop.toml` are **fictional**.

## What It Solves

- Traditional CSS scrapers break silently or crash when a website updates its markup or classes.
- Sending every page to an LLM is expensive, slow, and non-deterministic.
- `resilient-scraper` tries free deterministic layers first, validates every candidate result before accepting it, caches unchanged pages, and keeps optional LLM repair turned off by default.

## Demo in 3 Commands

After installing in editable mode (`pip install -e ".[dev]"`):

```bash
# 1. Baseline collection (Layer 2: configured CSS selectors, 0 LLM calls)
resilient-scraper --config examples/shop.toml --input examples/shop_v1.html --out out/catalog_v1.csv --state-dir out/state --report out/r1.json

# 2. Full redesign with different tags and classes (Layer 4: known-value anchoring, 0 LLM calls)
resilient-scraper --config examples/shop.toml --input examples/shop_v2.html --out out/catalog_v2.csv --state-dir out/state --report out/r2.json

# 3. Broken page is refused cleanly (non-zero exit, writes failure report r3.json, previous state and output untouched)
resilient-scraper --config examples/shop.toml --input examples/shop_v3_broken.html --out out/catalog_v3.csv --state-dir out/state --report out/r3.json
```

Compare `out/catalog_v1.csv` and `out/catalog_v2.csv`: the rows are identical with `llm_calls: 0`.

To export XLSX instead of CSV:

```bash
resilient-scraper --config examples/shop.toml --input examples/shop_v2.html --out out/catalog.xlsx --format xlsx --state-dir out/state
```

## How It Works

```mermaid
flowchart TD
    A["Local HTML or URL"] --> B["SHA-256 hash cache (HTML + config)"]
    B -- Hit --> Z["Return cached rows (0 tokens)"]
    B -- Miss --> L1["Layer 1: JSON-LD (0 tokens)"]
    L1 -- Pass --> W["Validate -> save state & export CSV/XLSX"]
    L1 -- Fail/None --> L2["Layer 2: TOML & saved CSS selectors (0 tokens)"]
    L2 -- Pass --> W
    L2 -- Fail --> L3["Layer 3: Scrapling adaptive, min 40% (0 tokens)"]
    L3 -- Pass --> W
    L3 -- Fail --> L4["Layer 4: Known-value anchoring (0 tokens)"]
    L4 -- Pass --> W
    L4 -- Fail --> L5{"Repair command enabled?"}
    L5 -- Yes --> R["Layer 5: CommandRepairer (stdin/stdout, max 1/layout)"]
    R --> W2{"Valid?"}
    W2 -- Yes --> W
    W2 -- No --> F["Fail closed: keep RunState & output unchanged"]
    L5 -- No --> F
```

1. **Content + config cache:** Combines the SHA-256 hash of the HTML and the canonical `SiteConfig`. Unchanged pages with the same config are not reprocessed.
2. **Layer 1 — JSON-LD (`jsonld.py`):** Extracts structured `<script type="application/ld+json">` data via configured `jsonld_path` (including `@graph` and nested paths such as `offers.price`).
3. **Layer 2 — CSS selectors (`css_extract.py`):** Applies selectors from the TOML config, then falls back to previously validated `saved_selectors` from `state.json`.
4. **Layer 3 — Scrapling adaptive (`adaptive.py`):** Uses Scrapling's adaptive relocation with `percentage=40` for minor class/attribute edits. Fingerprints are saved only after validation passes.
5. **Layer 4 — Known-value anchoring (`anchor.py`):** Uses the last good rows stored in `state.json` to relocate the key field (`key = true`), find each item root containing exactly one key value, and vote on relative CSS selectors for the remaining fields. Refuses if too few known keys match or if top field selectors tie (e.g., an old strikethrough price next to a new price).
6. **Layer 5 — Optional repair (`repair.py`):** Disabled by default. Accepts a user command (`--repair-cmd`) that receives pruned HTML on stdin and returns JSON selectors on stdout (`shell=False`, no provider SDK). Persists attempted layout signatures in `repair.json` so a broken layout triggers at most 1 call.

## Honest Note on Adaptive Matching

In verification tests against **Scrapling 0.5.4**, Scrapling's adaptive relocation (`percentage=40`) recovered minor edits (such as renaming a class), **but did not recover the full `shop_v1.html` → `shop_v2.html` redesign**: relocation scored **28%, 39%, and 36%** — all below the 40% minimum.

Instead of lowering the similarity threshold (which raises the risk of silently matching wrong elements), Layer 3 stays conservative at 40% and **Layer 4 (known-value anchoring)** handles full redesigns deterministically at 0 tokens.

## Real Limits

- **No bypasses:** Page fetching uses `StealthyFetcher` only, checks `robots.txt` (fail-closed), enforces per-host `min_delay_s`, and never passes `solve_cloudflare` or bypasses logins, paywalls, or CAPTCHAs.
- **Layer 4 requirements:** Needs a configured `key = true` field and a prior validated run saved in `--state-dir`.
- **Ambiguity fails closed:** Missing required fields, invalid numbers, drops exceeding `max_drop_ratio`, or tied selectors stop the run without overwriting previous good data or outputs.
- **Ambiguous currency rejection:** In Layers 3 (adaptive), 4 (anchor), and 5 (repair), if most items contain another leaf element with a different valid currency value inside the item root, the run is refused (`ambiguous price`) rather than guessing. Installments, shipping fees, or unit prices shown inside an item card also trigger this refusal. Layer 2 (your explicit TOML selectors) is not affected.
- **Spreadsheet safety:** String cells starting with `=`, `+`, `-`, `@`, `\t`, or `\r` are prefixed with `'` and marked as text (`data_type = "s"` in XLSX). Numeric values remain native numbers.
- **Optional repair:** Only invokes an external command you configure via stdin/stdout; there are no built-in LLM provider SDKs or API key handlers.

## Running Tests & Lint

Requires Python 3.12+. The test suite was run and verified on **Python 3.14** (offline and deterministic):

```bash
python -m pytest
python -m ruff check src tests
```
