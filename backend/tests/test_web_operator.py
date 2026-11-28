"""Unit tests for SSRF protection, CAPTCHA abort policy, and DOM extraction in web_inspector."""

from __future__ import annotations

import httpx
import pytest

from app.services.web_inspector import (
    detect_antibot_gate,
    fetch_and_inspect_webpage,
    validate_public_https_url,
)


def test_ssrf_blocks_localhost_and_non_http_schemes() -> None:
    with pytest.raises(ValueError, match="Local/internal"):
        validate_public_https_url("http://localhost:8000/health")

    with pytest.raises(ValueError, match="Only http"):
        validate_public_https_url("file:///etc/passwd")


def test_antibot_and_captcha_detection_stops_immediately() -> None:
    gate = detect_antibot_gate(
        200,
        "<html><body><div class='cf-turnstile'>Verify you are human</div></body></html>",
    )
    assert gate is not None
    assert "Blocked by anti-bot" in gate


async def test_dom_extraction_parses_headings_snippets_and_links(monkeypatch: pytest.MonkeyPatch) -> None:
    # Bypass live DNS lookup inside isolated unit test while testing full HTTP + HTML extraction
    monkeypatch.setattr(
        "app.services.web_inspector.validate_public_https_url",
        lambda url: url,
    )

    sample_html = """
    <html>
      <head><title>FastAPI Documentation</title></head>
      <body>
        <h1>FastAPI Framework</h1>
        <p>FastAPI is a modern, fast (high-performance), web framework for building APIs with Python.</p>
        <a href="/tutorial">Read Tutorial</a>
      </body>
    </html>
    """

    def mock_handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, text=sample_html, request=request)

    transport = httpx.MockTransport(mock_handler)
    async with httpx.AsyncClient(transport=transport) as client:
        snap = await fetch_and_inspect_webpage("https://example.com/docs", client)

    assert snap.blocked_reason is None
    assert snap.title == "FastAPI Documentation"
    assert "FastAPI Framework" in snap.headings
    assert "high-performance" in snap.summary_text
    assert snap.links == [{"label": "Read Tutorial", "url": "https://example.com/tutorial"}]
