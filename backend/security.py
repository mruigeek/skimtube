"""Request guards: admin auth, client IP detection, rate limiting and YouTube input validation."""
from __future__ import annotations

import hmac
import os
import re
import threading
import time
from collections import defaultdict, deque
from typing import Optional
from urllib.parse import urlparse

from fastapi import Header, HTTPException, Request, status

CHANNEL_ID_RE = re.compile(r"^UC[A-Za-z0-9_-]{22}$")
VIDEO_ID_RE = re.compile(r"^[A-Za-z0-9_-]{11}$")
HANDLE_RE = re.compile(r"^@?[A-Za-z0-9._-]{3,100}$")
YOUTUBE_HOSTS = {"youtube.com", "www.youtube.com", "m.youtube.com"}
_YOUTUBE_PATH_RE = re.compile(r"^/(@[A-Za-z0-9._-]{3,100}|channel/UC[A-Za-z0-9_-]{22}|c/[A-Za-z0-9._-]{1,100}|user/[A-Za-z0-9._-]{1,100})/?")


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
        match = _YOUTUBE_PATH_RE.match(parsed.path or "")
        if not match:
            return None
        segment = match.group(1)
        if segment.startswith("channel/"):
            return segment[len("channel/"):]
        return f"https://www.youtube.com/{segment}"

    if HANDLE_RE.match(value):
        handle = value if value.startswith("@") else f"@{value}"
        return f"https://www.youtube.com/{handle}"
    return None


def client_ip(request: Request) -> str:
    """Best-effort client IP behind a reverse proxy (Render/Cloudflare add the real IP last)."""
    for header in ("cf-connecting-ip", "true-client-ip"):
        value = request.headers.get(header)
        if value:
            return value.strip()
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

    def allow(self, key: str) -> bool:
        now = time.monotonic()
        with self._lock:
            hits = self._hits[key]
            while hits and now - hits[0] > self.window:
                hits.popleft()
            if len(hits) >= self.limit:
                return False
            hits.append(now)
            if len(self._hits) > 10000:
                self._hits = defaultdict(deque, {k: v for k, v in self._hits.items() if v})
            return True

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
