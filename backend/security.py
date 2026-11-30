"""Request guards: admin auth, client IP detection, rate limiting and YouTube input validation."""
from __future__ import annotations

import hmac
import os
import re
import threading
import time
import unicodedata
from collections import defaultdict, deque
from typing import Optional
from urllib.parse import quote, unquote, urlparse

from fastapi import Header, HTTPException, Request, status

CHANNEL_ID_RE = re.compile(r"^UC[A-Za-z0-9_-]{22}$")
VIDEO_ID_RE = re.compile(r"^[A-Za-z0-9_-]{11}$")
_HANDLE_PUNCT = set("._-·")
YOUTUBE_HOSTS = {"youtube.com", "www.youtube.com", "m.youtube.com"}
_YOUTUBE_PATH_RE = re.compile(r"^/(@[^/]+|channel/UC[A-Za-z0-9_-]{22}|c/[^/]+|user/[A-Za-z0-9._-]{1,100})(/|$)")


def _is_handle_text(value: str, min_len: int = 1) -> bool:
    """YouTube handles may use letters, digits and combining marks from any script."""
    return min_len <= len(value) <= 100 and all(
        ch.isalnum() or ch in _HANDLE_PUNCT or unicodedata.category(ch).startswith("M") for ch in value
    )


def is_valid_channel_id(value: str) -> bool:
    return bool(CHANNEL_ID_RE.match(value or ""))


def is_valid_video_id(value: str) -> bool:
    return bool(VIDEO_ID_RE.match(value or ""))


def normalize_channel_input(raw: str) -> Optional[str]:
    """Turn user input (ID, @handle, or youtube.com URL) into a safe youtube.com URL or channel ID.

    Returns a channel ID when the input already is one, an https://www.youtube.com/... URL to
    look up otherwise, or None when the input is not a YouTube channel reference. Only URLs we
    build ourselves are ever fetched, so arbitrary hosts can never be requested (SSRF).
    """
    value = (raw or "").strip()
    if not value or len(value) > 300:
        return None
    if is_valid_channel_id(value):
        return value

    if "://" in value or value.lower().startswith(("youtube.com", "www.youtube.com", "m.youtube.com")):
        parsed = urlparse(value if "://" in value else f"https://{value}")
        if parsed.scheme not in ("http", "https") or (parsed.hostname or "").lower() not in YOUTUBE_HOSTS:
            return None
        if parsed.port not in (None, 80, 443) or parsed.username or parsed.password:
            return None
        match = _YOUTUBE_PATH_RE.match(unquote(parsed.path or ""))
        if not match:
            return None
        segment = match.group(1)
        if segment.startswith("channel/"):
            return segment[len("channel/"):]
        if segment.startswith("@") and not _is_handle_text(segment[1:]):
            return None
        if segment.startswith("c/") and not _is_handle_text(segment[2:]):
            return None
        return f"https://www.youtube.com/{quote(segment, safe='/@')}"

    if _is_handle_text(value[1:] if value.startswith("@") else value):
        handle = value if value.startswith("@") else f"@{value}"
        return f"https://www.youtube.com/{quote(handle, safe='@')}"
    return None


def client_ip(request: Request) -> str:
    """Client IP used for rate limiting.

    Only proxy-set values are trusted: CLIENT_IP_HEADER (e.g. cf-connecting-ip) when configured,
    otherwise the last X-Forwarded-For hop (appended by the proxy) when TRUST_PROXY is true.
    Set TRUST_PROXY=false when the app is exposed directly, so callers cannot pick their identity.
    """
    header = os.getenv("CLIENT_IP_HEADER", "").strip().lower()
    if header:
        value = request.headers.get(header)
        if value:
            return value.strip()
    if os.getenv("TRUST_PROXY", "true").lower() == "true":
        forwarded = request.headers.get("x-forwarded-for")
        if forwarded:
            hops = [h.strip() for h in forwarded.split(",") if h.strip()]
            if hops:
                return hops[-1]
    return request.client.host if request.client else "unknown"


class RateLimiter:
    """In-memory sliding-window limiter. Good enough for a single free-tier instance."""

    def __init__(self, limit: int, window_seconds: int):
        self.limit = limit
        self.window = window_seconds
        self._hits: dict[str, deque] = defaultdict(deque)
        self._lock = threading.Lock()
        self._next_prune = 0.0

    def _prune(self, now: float):
        stale = [k for k, v in self._hits.items() if not v or now - v[-1] > self.window]
        for k in stale:
            del self._hits[k]
        self._next_prune = now + self.window

    def allow(self, key: str) -> bool:
        now = time.monotonic()
        with self._lock:
            if now >= self._next_prune:
                self._prune(now)
            hits = self._hits[key]
            while hits and now - hits[0] > self.window:
                hits.popleft()
            if len(hits) >= self.limit:
                return False
            hits.append(now)
            return True

    def would_allow(self, key: str) -> bool:
        """Check without consuming a slot."""
        now = time.monotonic()
        with self._lock:
            hits = self._hits.get(key)
            return not hits or sum(1 for t in hits if now - t <= self.window) < self.limit

    def reset(self):
        with self._lock:
            self._hits.clear()


def enforce(limiter: RateLimiter, key: str, message: str = "Too many requests. Please try again later."):
    if not limiter.allow(key):
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail=message,
            headers={"Retry-After": str(limiter.window)},
        )


def require_admin(x_admin_key: Optional[str] = Header(default=None)):
    expected = os.getenv("ADMIN_API_KEY", "")
    if not expected:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail="Admin API is disabled on this server.")
    if not x_admin_key or not hmac.compare_digest(x_admin_key.encode(), expected.encode()):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid or missing admin key.")


def is_admin(x_admin_key: Optional[str]) -> bool:
    expected = os.getenv("ADMIN_API_KEY", "")
    return bool(expected and x_admin_key and hmac.compare_digest(x_admin_key.encode(), expected.encode()))


def require_app_key(request: Request, x_app_key: Optional[str] = Header(default=None),
                    x_admin_key: Optional[str] = Header(default=None)):
    """When APP_ACCESS_KEY is set, the API is private: every call except /api/health needs the key."""
    expected = os.getenv("APP_ACCESS_KEY", "")
    if not expected or request.url.path == "/api/health" or is_admin(x_admin_key):
        return
    if not x_app_key or not hmac.compare_digest(x_app_key.encode(), expected.encode()):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="This SkimTube server is private.")
