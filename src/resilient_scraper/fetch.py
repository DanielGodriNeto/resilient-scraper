"""Polite page fetching using StealthyFetcher, robots.txt, and persistent host delays."""

import json
import os
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
import urllib.robotparser
from collections.abc import Callable
from pathlib import Path

from scrapling.fetchers import StealthyFetcher

from resilient_scraper.errors import FetchError

_DEFAULT_USER_AGENT = "resilient-scraper/0.1"
_FETCH_TIMES_FILE = "fetch_times.json"
_MAX_ROBOTS_BYTES = 512 * 1024


def _validate_http_url(url: str) -> urllib.parse.SplitResult:
    parsed = urllib.parse.urlsplit(url)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        raise FetchError(f"unsupported URL (expected http/https): {url!r}")
    return parsed


def _check_robots(
    parsed: urllib.parse.SplitResult,
    *,
    timeout_s: int,
    user_agent: str,
) -> None:
    robots_url = urllib.parse.urlunsplit((parsed.scheme, parsed.netloc, "/robots.txt", "", ""))
    req = urllib.request.Request(robots_url, headers={"User-Agent": user_agent})
    try:
        with urllib.request.urlopen(req, timeout=timeout_s) as resp:
            raw_bytes = resp.read(_MAX_ROBOTS_BYTES + 1)
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise FetchError(f"robots.txt check failed for {robots_url}: {exc}") from exc

    if len(raw_bytes) > _MAX_ROBOTS_BYTES:
        raise FetchError(f"robots.txt exceeds {_MAX_ROBOTS_BYTES} bytes for {robots_url}")
    raw = raw_bytes.decode("utf-8", errors="replace")

    parser = urllib.robotparser.RobotFileParser()
    parser.parse(raw.splitlines())
    target_url = urllib.parse.urlunsplit(parsed)
    if not parser.can_fetch(user_agent, target_url):
        raise FetchError(f"robots.txt disallows fetching {target_url}")


def _load_fetch_times(path: Path) -> dict[str, float]:
    if not path.is_file():
        return {}
    try:
        data: object = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    if not isinstance(data, dict):
        return {}
    result: dict[str, float] = {}
    for host, ts in data.items():
        if isinstance(host, str) and isinstance(ts, (int, float)) and not isinstance(ts, bool):
            result[host] = float(ts)
    return result


def _save_fetch_times(path: Path, times: dict[str, float]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=path.parent)
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
            json.dump(times, handle, indent=2, sort_keys=True)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_path, path)
    except Exception:
        if tmp_path.exists():
            tmp_path.unlink(missing_ok=True)
        raise


def _enforce_host_delay(
    host: str,
    *,
    state_dir: Path,
    min_delay_s: float,
    clock: Callable[[], float],
    sleeper: Callable[[float], None],
) -> None:
    times_path = state_dir / _FETCH_TIMES_FILE
    times = _load_fetch_times(times_path)
    now = clock()
    last_ts = times.get(host)
    if last_ts is not None and min_delay_s > 0.0:
        elapsed = now - last_ts
        remaining = min_delay_s - elapsed
        if remaining > 0.0:
            sleeper(remaining)
            now = clock()
    times[host] = now
    _save_fetch_times(times_path, times)


def _extract_html_body(response: object, url: str) -> str:
    html_content = getattr(response, "html_content", None)
    if isinstance(html_content, str) and html_content.strip():
        return html_content
    body = getattr(response, "body", None)
    if isinstance(body, bytes):
        decoded = body.decode("utf-8", errors="replace")
        if decoded.strip():
            return decoded
    if isinstance(body, str) and body.strip():
        return body
    raise FetchError(f"empty or non-HTML response from {url}")


def fetch_html(
    url: str,
    *,
    state_dir: Path,
    min_delay_s: float = 2.0,
    timeout_s: int = 30,
    user_agent: str = _DEFAULT_USER_AGENT,
    clock: Callable[[], float] = time.time,
    sleeper: Callable[[float], None] = time.sleep,
) -> str:
    """Validate URL, enforce robots.txt and per-host delay, and fetch via StealthyFetcher."""
    parsed = _validate_http_url(url)
    host = parsed.netloc.lower()

    _check_robots(parsed, timeout_s=timeout_s, user_agent=user_agent)
    _enforce_host_delay(
        host,
        state_dir=state_dir,
        min_delay_s=min_delay_s,
        clock=clock,
        sleeper=sleeper,
    )

    try:
        response = StealthyFetcher.fetch(
            url,
            headless=True,
            timeout=timeout_s * 1000,
        )
    except FetchError:
        raise
    except Exception as exc:
        raise FetchError(f"StealthyFetcher failed for {url}: {exc}") from exc

    return _extract_html_body(response, url)
