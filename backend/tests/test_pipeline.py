import time

from backend import pipeline


def test_clean_transcript_normalizes_and_bounds():
    assert pipeline.clean_transcript(None) is None
    assert pipeline.clean_transcript("too short") is None
    assert pipeline.clean_transcript(" ".join(f"[{m}:00] hi" for m in range(60))) is None
    text = "word  \n " * 100
    assert pipeline.clean_transcript(text) == " ".join(["word"] * 100)
    assert len(pipeline.clean_transcript("x" * 300_000)) == pipeline.MAX_TRANSCRIPT_CHARS


def test_sync_records_pending_videos_without_fetching_transcripts(monkeypatch):
    import datetime
    from backend.database import BlockedChannel, Channel, SessionLocal, Video, init_db

    init_db()
    db = SessionLocal()
    db.query(Video).delete()
    db.query(Channel).delete()
    db.query(BlockedChannel).delete()
    db.add_all([Channel(channel_id="UC" + "P" * 22, name="P"), Channel(channel_id="UC" + "Q" * 22, name="Q"),
                BlockedChannel(channel_id="UC" + "Q" * 22)])
    db.commit()

    now = datetime.datetime.now(datetime.timezone.utc)

    class Entry:
        yt_videoid = "ppppppppppp"
        title = "New upload"
        summary = "Public description"
        published_parsed = now.timetuple()

    class Feed:
        entries = [Entry()]

    fetched = []
    monkeypatch.setattr(pipeline.feedparser, "parse", lambda url: fetched.append(url) or Feed())
    monkeypatch.setattr(pipeline, "llm_available", lambda: False)
    assert pipeline.process_all_channels(db) == {"processed": 1, "status": "success"}
    assert len(fetched) == 1 and "UC" + "P" * 22 in fetched[0]
    video = db.query(Video).one()
    assert video.summary_status == "pending" and video.description == "Public description"
    assert video.short_summary == ""
    db.close()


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


def test_timestamps_become_video_links():
    md = "- **Launch** set for June [2:05]\n- Later [1:02:03], keynote at (12:30) and [link](http://x)"
    out = pipeline.link_timestamps(md, "abcdefghijk")
    assert "[2:05](https://www.youtube.com/watch?v=abcdefghijk&t=125s)" in out
    assert "[1:02:03](https://www.youtube.com/watch?v=abcdefghijk&t=3723s)" in out
    assert "[link](http://x)" in out and "(12:30)" in out
    assert pipeline.link_timestamps("Point [0:30]", None) == "Point"


def test_digest_prompt_is_grounded_and_asks_for_timestamps(monkeypatch):
    prompts = []
    monkeypatch.setenv("GEMINI_API_KEY", "k")
    monkeypatch.setattr(pipeline, "call_ollama", lambda p: prompts.append(p) or "## TL;DR\nX\n\n## Key Takeaways\n- **A** b [0:31]")
    long_text = "[0:00] intro " + "word " * 10000 + "[0:31] point"
    out = pipeline.generate_full_digest(long_text, "T", "C", "abcdefghijk")
    assert len(prompts) == 1  # Gemini reads the whole transcript in one pass.
    assert "Use ONLY information stated in the source text" in prompts[0]
    assert "[m:ss]" in prompts[0] and long_text in prompts[0]
    assert "&t=31s" in out
    short = pipeline.generate_short_inshorts_summary("[0:00] " + "fact " * 300, "T", "C")
    assert "[" not in short


def test_card_cleanup_keeps_identifiers(monkeypatch):
    monkeypatch.setattr(pipeline, "call_ollama", lambda p: "## Set **GEMINI_API_KEY** in `.env` for C# apps [0:10]")
    assert pipeline.generate_short_inshorts_summary("x " * 300, "T", "C") == "Set GEMINI_API_KEY in .env for C# apps"


def test_digest_drops_timestamps_when_source_has_none(monkeypatch):
    monkeypatch.setattr(pipeline, "call_ollama", lambda p: "## Key Takeaways\n- **A** b [3:00]")
    out = pipeline.generate_full_digest("plain description " * 20, "T", "C", "abcdefghijk")
    assert out == "## Key Takeaways\n- **A** b"
