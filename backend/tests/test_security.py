import pytest

from starlette.requests import Request

from backend.security import RateLimiter, client_ip, normalize_channel_input

CID = "UC" + "a" * 22


@pytest.mark.parametrize(
    "raw,expected",
    [
        (CID, CID),
        ("@MKBHD", "https://www.youtube.com/@MKBHD"),
        ("MKBHD", "https://www.youtube.com/@MKBHD"),
        ("https://www.youtube.com/@MKBHD/videos", "https://www.youtube.com/@MKBHD"),
        ("youtube.com/@MKBHD", "https://www.youtube.com/@MKBHD"),
        ("https://m.youtube.com/c/Foo", "https://www.youtube.com/c/Foo"),
        (f"https://www.youtube.com/channel/{CID}", CID),
        ("@पंकज", "https://www.youtube.com/@%E0%A4%AA%E0%A4%82%E0%A4%95%E0%A4%9C"),
        ("https://www.youtube.com/@%E0%A4%AA%E0%A4%82%E0%A4%95%E0%A4%9C/videos",
         "https://www.youtube.com/@%E0%A4%AA%E0%A4%82%E0%A4%95%E0%A4%9C"),
        ("https://www.youtube.com/@Café", "https://www.youtube.com/@Caf%C3%A9"),
        ("@李", "https://www.youtube.com/@%E6%9D%8E"),
    ],
)
def test_normalize_accepts_youtube_references(raw, expected):
    assert normalize_channel_input(raw) == expected


@pytest.mark.parametrize(
    "raw",
    [
        "",
        "http://169.254.169.254/latest/meta-data",
        "https://evil.com/@MKBHD",
        "https://www.youtube.com.evil.com/@MKBHD",
        "https://user:pass@www.youtube.com/@MKBHD",
        "https://www.youtube.com:8080/@MKBHD",
        "https://www.youtube.com/watch?v=dQw4w9WgXcQ",
        "https://www.youtube.com/@ab<c>",
        "@ab%c",
        "file:///etc/passwd",
        "a b c",
        "x" * 400,
    ],
)
def test_normalize_rejects_non_youtube_input(raw):
    assert normalize_channel_input(raw) is None


def test_rate_limiter_blocks_after_limit():
    limiter = RateLimiter(limit=2, window_seconds=60)
    assert limiter.allow("ip")
    assert limiter.allow("ip")
    assert not limiter.allow("ip")
    assert limiter.allow("other-ip")


def test_rate_limiter_prunes_idle_keys(monkeypatch):
    now = [1000.0]
    monkeypatch.setattr("backend.security.time.monotonic", lambda: now[0])
    limiter = RateLimiter(limit=5, window_seconds=60)
    for i in range(100):
        limiter.allow(f"ip-{i}")
    now[0] += 120
    limiter.allow("fresh")
    assert list(limiter._hits) == ["fresh"]


def _request(headers, host="10.0.0.1"):
    raw = [(k.lower().encode(), v.encode()) for k, v in headers.items()]
    return Request({"type": "http", "headers": raw, "client": (host, 1234)})


def test_client_ip_ignores_spoofable_headers_by_default(monkeypatch):
    monkeypatch.delenv("CLIENT_IP_HEADER", raising=False)
    monkeypatch.delenv("TRUST_PROXY", raising=False)
    req = _request({"cf-connecting-ip": "1.1.1.1", "x-forwarded-for": "6.6.6.6, 9.9.9.9"})
    assert client_ip(req) == "9.9.9.9"
    monkeypatch.setenv("TRUST_PROXY", "false")
    assert client_ip(req) == "10.0.0.1"
    monkeypatch.setenv("CLIENT_IP_HEADER", "cf-connecting-ip")
    assert client_ip(req) == "1.1.1.1"
