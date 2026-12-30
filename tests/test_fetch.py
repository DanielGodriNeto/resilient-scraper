"""Offline tests for polite fetching: scheme checks, robots.txt, delays, and StealthyFetcher."""

import io
import urllib.error
import urllib.request
from pathlib import Path
from types import SimpleNamespace
from typing import Self

import pytest

from resilient_scraper import fetch as fetch_mod
from resilient_scraper.errors import FetchError


class _FakeResponse(io.BytesIO):
    def __enter__(self) -> Self:
        return self

    def __exit__(self, *_: object) -> None:
        self.close()


def _allow_all_robots(req: urllib.request.Request, timeout: int) -> _FakeResponse:
    del req, timeout
    return _FakeResponse(b"User-agent: *\nAllow: /\n")


def _disallow_all_robots(req: urllib.request.Request, timeout: int) -> _FakeResponse:
    del req, timeout
    return _FakeResponse(b"User-agent: *\nDisallow: /\n")


def _timeout_robots(req: urllib.request.Request, timeout: int) -> _FakeResponse:
    del req, timeout
    raise urllib.error.URLError("timed out")


@pytest.mark.parametrize(
    "bad_url",
    [
        "file:///etc/passwd",
        "ftp://example.com/data",
        "javascript:alert(1)",
        "https://",
        "not-a-url",
    ],
)
def test_rejects_non_http_schemes(tmp_path: Path, bad_url: str) -> None:
    with pytest.raises(FetchError, match="unsupported URL"):
        fetch_mod.fetch_html(bad_url, state_dir=tmp_path)


def test_robots_disallow_raises_fetch_error(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(urllib.request, "urlopen", _disallow_all_robots)
    with pytest.raises(FetchError, match="robots.txt disallows"):
        fetch_mod.fetch_html("https://shop.example/items", state_dir=tmp_path)


def test_robots_timeout_fails_closed(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(urllib.request, "urlopen", _timeout_robots)
    with pytest.raises(FetchError, match="robots.txt check failed"):
        fetch_mod.fetch_html("https://shop.example/items", state_dir=tmp_path)


def test_stealthy_fetcher_never_receives_solve_cloudflare_and_enforces_delay(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(urllib.request, "urlopen", _allow_all_robots)

    recorded_calls: list[tuple[str, dict[str, object]]] = []

    def _fake_fetch(url: str, **kwargs: object) -> SimpleNamespace:
        recorded_calls.append((url, dict(kwargs)))
        return SimpleNamespace(html_content="<html><body>ok</body></html>")

    monkeypatch.setattr(fetch_mod.StealthyFetcher, "fetch", _fake_fetch)

    now = [100.0]
    sleeps: list[float] = []

    def _clock() -> float:
        return now[0]

    def _sleep(seconds: float) -> None:
        sleeps.append(seconds)
        now[0] += seconds

    html1 = fetch_mod.fetch_html(
        "https://shop.example/page-1",
        state_dir=tmp_path,
        min_delay_s=2.5,
        clock=_clock,
        sleeper=_sleep,
    )
    assert "ok" in html1
    assert sleeps == []

    # Second call 0.5s later to the same host must wait 2.0s.
    now[0] = 100.5
    fetch_mod.fetch_html(
        "https://shop.example/page-2",
        state_dir=tmp_path,
        min_delay_s=2.5,
        clock=_clock,
        sleeper=_sleep,
    )
    assert sleeps == pytest.approx([2.0])
    assert len(recorded_calls) == 2
    for _, kwargs in recorded_calls:
        assert "solve_cloudflare" not in kwargs
        assert kwargs.get("headless") is True


def test_empty_response_raises_fetch_error(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(urllib.request, "urlopen", _allow_all_robots)

    def _empty_fetch(url: str, **kwargs: object) -> SimpleNamespace:
        del url, kwargs
        return SimpleNamespace(html_content="   ", body=b"")

    monkeypatch.setattr(fetch_mod.StealthyFetcher, "fetch", _empty_fetch)

    with pytest.raises(FetchError, match="empty or non-HTML"):
        fetch_mod.fetch_html("https://shop.example/empty", state_dir=tmp_path, min_delay_s=0.0)


def test_oversized_robots_txt_fails_closed(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    oversized = b"User-agent: *\nAllow: /\n" + (b"#" * fetch_mod._MAX_ROBOTS_BYTES)

    def _huge_robots(req: urllib.request.Request, timeout: int) -> _FakeResponse:
        del req, timeout
        return _FakeResponse(oversized)

    monkeypatch.setattr(urllib.request, "urlopen", _huge_robots)
    with pytest.raises(FetchError, match="exceeds"):
        fetch_mod.fetch_html("https://shop.example/items", state_dir=tmp_path)
