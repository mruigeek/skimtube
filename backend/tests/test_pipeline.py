import time

from backend import pipeline


def test_clean_vtt_removes_rolling_duplicates():
    vtt = """WEBVTT
Kind: captions
Language: en

00:00:00.000 --> 00:00:02.000
hello world this is

00:00:02.000 --> 00:00:04.000
this is <c>a test</c>
"""
    assert pipeline.clean_vtt_text(vtt) == "hello world this is a test"


def test_parse_entry_published_treats_struct_as_utc(monkeypatch):
    class Entry:
        published_parsed = time.strptime("2026-01-01 00:00:00", "%Y-%m-%d %H:%M:%S")

    dt = pipeline.parse_entry_published(Entry())
    assert dt.isoformat() == "2026-01-01T00:00:00+00:00"


def test_short_summary_returns_none_when_llm_fails(monkeypatch):
    monkeypatch.setattr(pipeline, "call_ollama", lambda prompt: None)
    assert pipeline.generate_short_inshorts_summary("text", "title", "chan") is None


def test_gemini_key_is_sent_in_header_not_url(monkeypatch):
    captured = {}

    class Resp:
        status_code = 200

        def json(self):
            return {"candidates": [{"content": {"parts": [{"text": " ok "}]}}]}

    def fake_post(url, json=None, headers=None, timeout=None):
        captured.update(url=url, headers=headers)
        return Resp()

    monkeypatch.setenv("GEMINI_API_KEY", "secret-key")
    monkeypatch.setattr(pipeline.requests, "post", fake_post)
    assert pipeline.call_gemini("hi") == "ok"
    assert "secret-key" not in captured["url"]
    assert captured["headers"]["x-goog-api-key"] == "secret-key"


def test_concurrent_sync_is_rejected():
    assert pipeline._sync_lock.acquire(blocking=False)
    try:
        assert pipeline.process_all_channels()["status"] == "already_syncing"
    finally:
        pipeline._sync_lock.release()
