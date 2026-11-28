"""Safe public webpage inspector for Mark 1's AI Web Operator (SSRF-guarded, CAPTCHA-respecting)."""

from __future__ import annotations

import html
import ipaddress
import re
import socket
from dataclasses import dataclass
from html.parser import HTMLParser
from typing import Optional
from urllib.parse import urljoin, urlparse

import httpx

_ANTIBOT_MARKERS = (
    "cf-turnstile",
    "challenges.cloudflare.com",
    "g-recaptcha",
    "h-captcha",
    "verify you are human",
    "attention required! | cloudflare",
    "just a moment...",
)


@dataclass(frozen=True)
class WebPageSnapshot:
    url: str
    title: str
    summary_text: str
    headings: list[str]
    links: list[dict[str, str]]
    blocked_reason: Optional[str] = None


class _SimpleDOMExtractor(HTMLParser):
    """Extract clean visible title, headings, paragraphs, and navigable links from HTML."""

    def __init__(self, base_url: str) -> None:
        super().__init__()
        self.base_url = base_url
        self._skip_depth = 0
        self._current_tag: Optional[str] = None
        self._buf: list[str] = []
        self._current_href: Optional[str] = None

        self.title: str = ""
        self.headings: list[str] = []
        self.snippets: list[str] = []
        self.links: list[dict[str, str]] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, Optional[str]]]) -> None:
        t = tag.lower()
        if t in ("script", "style", "noscript", "svg", "template"):
            self._skip_depth += 1
            return
        if self._skip_depth > 0:
            return
        self._current_tag = t
        self._buf = []
        if t == "a":
            attr_map = dict(attrs)
            self._current_href = attr_map.get("href")

    def handle_data(self, data: str) -> None:
        if self._skip_depth == 0 and self._current_tag is not None:
            self._buf.append(data)

    def handle_endtag(self, tag: str) -> None:
        t = tag.lower()
        if t in ("script", "style", "noscript", "svg", "template"):
            if self._skip_depth > 0:
                self._skip_depth -= 1
            return
        if self._skip_depth > 0:
            return

        text = re.sub(r"\s+", " ", "".join(self._buf)).strip()
        if text:
            if t == "title" and not self.title:
                self.title = text[:160]
            elif t in ("h1", "h2", "h3") and len(self.headings) < 10:
                self.headings.append(text[:140])
            elif t in ("p", "li") and len(text) >= 25 and len(self.snippets) < 12:
                self.snippets.append(text[:280])
            elif t == "a" and self._current_href and len(self.links) < 12:
                resolved = urljoin(self.base_url, self._current_href)
                if resolved.startswith(("http://", "https://")):
                    self.links.append({"label": text[:80], "url": resolved})

        self._current_tag = None
        self._buf = []
        self._current_href = None


def validate_public_https_url(raw_url: str) -> str:
    """Validate URL scheme and block private/loopback/link-local hosts to prevent SSRF."""
    parsed = urlparse(raw_url.strip())
    if parsed.scheme not in ("https", "http"):
        raise ValueError("Only http:// and https:// URLs are allowed.")
    if not parsed.hostname:
        raise ValueError("URL must include a valid hostname.")

    hostname = parsed.hostname.lower()
    if hostname in ("localhost", "0.0.0.0") or hostname.endswith(".local"):
        raise ValueError("Local/internal hostnames are not permitted.")

    try:
        addr_infos = socket.getaddrinfo(hostname, parsed.port or 443, proto=socket.IPPROTO_TCP)
    except socket.gaierror as exc:
        raise ValueError(f"Cannot resolve hostname: {hostname}") from exc

    for info in addr_infos:
        ip_str = info[4][0]
        ip_obj = ipaddress.ip_address(ip_str)
        if not ip_obj.is_global:
            raise ValueError("Target resolves to a non-public IP address.")

    return raw_url.strip()


def detect_antibot_gate(status_code: int, raw_html: str) -> Optional[str]:
    """Detect CAPTCHA or anti-bot gates. Never attempt to solve or bypass them."""
    lowered = raw_html[:12000].lower()
    for marker in _ANTIBOT_MARKERS:
        if marker in lowered:
            return f"Blocked by anti-bot / CAPTCHA gate ({marker}). Stopping per safety policy."
    if status_code in (401, 403, 429):
        return f"Target returned HTTP {status_code} access restriction."
    return None


async def fetch_and_inspect_webpage(
    raw_url: str,
    http_client: httpx.AsyncClient,
) -> WebPageSnapshot:
    """Fetch a public webpage safely and extract structured text + clickable links."""
    safe_url = validate_public_https_url(raw_url)
    resp = await http_client.get(
        safe_url,
        headers={
            "User-Agent": "Mark1PersonalAssistantInspector/0.1 (+https://github.com/Joyboy2680/mark1-assistant)",
            "Accept": "text/html,application/xhtml+xml",
        },
        follow_redirects=True,
        timeout=8.0,
    )

    body_text = resp.text[:150_000]
    gate = detect_antibot_gate(resp.status_code, body_text)
    if gate is not None:
        return WebPageSnapshot(
            url=str(resp.url),
            title="Access Restricted / CAPTCHA Gate",
            summary_text=gate,
            headings=[],
            links=[],
            blocked_reason=gate,
        )

    parser = _SimpleDOMExtractor(str(resp.url))
    parser.feed(html.unescape(body_text))

    summary = " ".join(parser.snippets[:4]) if parser.snippets else "ไม่พบย่อหน้าข้อความหลักบนหน้านี้"
    return WebPageSnapshot(
        url=str(resp.url),
        title=parser.title or str(resp.url),
        summary_text=summary[:900],
        headings=parser.headings,
        links=parser.links,
        blocked_reason=None,
    )
