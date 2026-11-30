import pytest

from backend.security import RateLimiter, normalize_channel_input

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
