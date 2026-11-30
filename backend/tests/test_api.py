import datetime

import pytest
from fastapi.testclient import TestClient

from backend import app as app_module
from backend import pipeline
from backend.database import BlockedChannel, Channel, SessionLocal, Video, init_db, utcnow

CH_A = "UC" + "A" * 22
CH_B = "UC" + "B" * 22
ADMIN = {"X-Admin-Key": "test-admin-key"}


@pytest.fixture()
def client(monkeypatch):
    init_db()
    db = SessionLocal()
    db.query(Video).delete()
    db.query(Channel).delete()
    db.query(BlockedChannel).delete()
    for cid, name in ((CH_A, "Alpha"), (CH_B, "Beta")):
        db.add(Channel(channel_id=cid, name=name))
    now = utcnow()
    db.add_all([
        Video(video_id="aaaaaaaaaaa", channel_id=CH_A, channel_name="Alpha", title="Alpha video",
              published_at=now, thumbnail_url="t", short_summary="alpha summary", summary_api="## Key", content_type="tech"),
        Video(video_id="bbbbbbbbbbb", channel_id=CH_B, channel_name="Beta", title="Beta 100% video",
              published_at=now - datetime.timedelta(hours=1), thumbnail_url="t", short_summary="beta", content_type="news"),
        Video(video_id="ppppppppppp", channel_id=CH_A, channel_name="Alpha", title="Pending video",
              published_at=now - datetime.timedelta(hours=2), thumbnail_url="t", short_summary="",
              summary_status="pending", description="Launch notes", content_type="tech"),
    ])
    db.commit()
    db.close()
    for limiter in (app_module.channel_add_limiter, app_module.sync_ip_limiter,
                    app_module.sync_global_limiter, app_module.read_limiter,
                    app_module.summary_ip_limiter, app_module.summary_global_limiter):
        limiter.reset()
    monkeypatch.setattr(pipeline, "process_all_channels", lambda *a, **k: {"status": "success"})
    with TestClient(app_module.app) as c:
        yield c


def test_feed_is_scoped_to_requested_channels(client):
    assert client.get("/api/videos").json() == []
    ids = [v["video_id"] for v in client.get("/api/videos", params={"channel_ids": CH_B}).json()]
    assert ids == ["bbbbbbbbbbb"]
    both = client.get("/api/videos", params={"channel_ids": f"{CH_A},{CH_B},not-an-id"}).json()
    assert len(both) == 3
    assert [v["summary_status"] for v in both] == ["ready", "ready", "pending"]
    assert both[0]["published_at"].endswith("+00:00")
    assert "summary_file" not in both[0] and "is_bookmarked" not in both[0]


def test_admin_can_list_all_videos(client):
    assert len(client.get("/api/videos", headers=ADMIN).json()) == 3


def test_search_escapes_like_wildcards(client):
    res = client.get("/api/videos", params={"channel_ids": f"{CH_A},{CH_B}", "search": "100%"}).json()
    assert [v["video_id"] for v in res] == ["bbbbbbbbbbb"]
    assert client.get("/api/videos", params={"channel_ids": CH_A, "search": "%"}).json() == []


def test_video_detail_validates_id(client):
    assert client.get("/api/videos/aaaaaaaaaaa").json()["summary_api"] == "## Key"
    assert client.get("/api/videos/..%2F..%2Fetc").status_code == 404


@pytest.mark.parametrize("method,path", [
    ("get", "/api/channels"),
    ("delete", f"/api/channels/{CH_A}"),
    ("get", "/api/schedule"),
])
def test_admin_endpoints_require_key(client, method, path):
    assert getattr(client, method)(path).status_code == 401
    assert getattr(client, method)(path, headers={"X-Admin-Key": "wrong"}).status_code == 401
    assert getattr(client, method)(path, headers=ADMIN).status_code == 200


def test_schedule_validation(client):
    bad = client.post("/api/schedule", json={"enabled": True, "hour": 25, "minute": 0}, headers=ADMIN)
    assert bad.status_code == 422


def test_public_sync_requires_known_channels_and_is_rate_limited(client, monkeypatch):
    monkeypatch.setattr(app_module, "fetch_channel_title", lambda cid: None)
    assert client.post("/api/sync").status_code == 400
    assert client.post("/api/sync", json={"channel_ids": ["UC" + "Z" * 22]}).status_code == 404
    assert app_module.sync_global_limiter._hits.get("global") is None
    for _ in range(app_module.sync_ip_limiter.limit - 1):
        assert client.post("/api/sync", json={"channel_ids": [CH_A]}).status_code == 200
    assert client.post("/api/sync", json={"channel_ids": [CH_A]}).status_code == 429


def test_admin_sync_without_body(client):
    assert client.post("/api/sync", headers=ADMIN).json()["status"] == "sync_started"


def test_add_channel_rejects_non_youtube_urls_without_fetching(client, monkeypatch):
    def boom(*a, **k):
        raise AssertionError("must not fetch")
    monkeypatch.setattr(app_module.requests, "get", boom)
    res = client.post("/api/channels", json={"channel_id": "http://169.254.169.254/"})
    assert res.status_code == 422


def test_add_channel_resolves_name_from_feed(client, monkeypatch):
    new_id = "UC" + "C" * 22
    monkeypatch.setattr(app_module, "fetch_channel_title", lambda cid: "Gamma &amp; Co")
    res = client.post("/api/channels", json={"channel_id": new_id})
    assert res.status_code == 200
    assert res.json()["channel_id"] == new_id
    assert client.post("/api/channels", json={"channel_id": CH_A}).json()["name"] == "Alpha"


def test_security_headers(client):
    res = client.get("/api/health")
    assert res.headers["x-content-type-options"] == "nosniff"
    assert res.headers["cache-control"] == "no-store"


def test_sync_reregisters_followed_channels_missing_from_server(client, monkeypatch):
    new_id = "UC" + "N" * 22
    monkeypatch.setattr(app_module, "fetch_channel_title", lambda cid: "Newly Known")
    assert client.post("/api/sync", json={"channel_ids": [new_id]}).json()["status"] == "sync_started"
    db = SessionLocal()
    assert db.query(Channel).filter(Channel.channel_id == new_id).one().name == "Newly Known"
    db.close()


def test_busy_sync_does_not_charge_global_budget(client, monkeypatch):
    monkeypatch.setattr(pipeline, "is_syncing", lambda: True)
    assert client.post("/api/sync", json={"channel_ids": [CH_A]}).json()["status"] == "already_syncing"
    assert app_module.sync_global_limiter._hits.get("global") is None


def _age_channels(db, fresh, idle_days):
    db.query(Channel).filter(Channel.channel_id.in_(fresh)).update(
        {Channel.last_requested_at: utcnow()}, synchronize_session=False)
    for cid, days in idle_days.items():
        db.query(Channel).filter(Channel.channel_id == cid).update(
            {Channel.last_requested_at: utcnow() - datetime.timedelta(days=days)})
    db.commit()


def test_full_registry_evicts_one_idle_channel(client, monkeypatch):
    monkeypatch.setattr(app_module, "MAX_TOTAL_CHANNELS", 2)
    monkeypatch.setattr(app_module, "fetch_channel_title", lambda cid: "Gamma")
    db = SessionLocal()
    _age_channels(db, [CH_A], {CH_B: 30})
    gamma = "UC" + "G" * 22
    assert client.post("/api/channels", json={"channel_id": gamma}).status_code == 200
    assert {c.channel_id for c in db.query(Channel).all()} == {CH_A, gamma}
    assert db.query(Video).filter(Video.channel_id == CH_B).count() == 0
    db.close()


def test_failed_add_at_capacity_keeps_existing_channels(client, monkeypatch):
    monkeypatch.setattr(app_module, "MAX_TOTAL_CHANNELS", 2)
    monkeypatch.setattr(app_module, "fetch_channel_title", lambda cid: None)
    db = SessionLocal()
    _age_channels(db, [], {CH_A: 30, CH_B: 30})
    assert client.post("/api/channels", json={"channel_id": "UC" + "X" * 22}).status_code == 404
    assert db.query(Channel).count() == 2
    db.close()


def test_sync_never_evicts_its_own_channels(client, monkeypatch):
    monkeypatch.setattr(app_module, "MAX_TOTAL_CHANNELS", 2)
    monkeypatch.setattr(app_module, "fetch_channel_title", lambda cid: "New")
    captured = {}
    monkeypatch.setattr(pipeline, "process_all_channels", lambda db, ids: captured.setdefault("ids", ids))
    db = SessionLocal()
    _age_channels(db, [], {CH_A: 30, CH_B: 40})
    new_id = "UC" + "N" * 22
    assert client.post("/api/sync", json={"channel_ids": [CH_A, new_id]}).status_code == 200
    assert {c.channel_id for c in db.query(Channel).all()} == {CH_A, new_id}
    assert captured["ids"] == [CH_A, new_id]
    db.close()


def test_sync_registration_spends_channel_add_quota(client, monkeypatch):
    monkeypatch.setattr(app_module, "fetch_channel_title", lambda cid: "New")
    for _ in range(app_module.channel_add_limiter.limit):
        app_module.channel_add_limiter.allow("testclient")
    assert client.post("/api/sync", json={"channel_ids": ["UC" + "N" * 22]}).status_code == 404


def test_busy_global_budget_rejects_before_registering(client, monkeypatch):
    monkeypatch.setattr(app_module, "fetch_channel_title", lambda cid: "New")
    for _ in range(app_module.sync_global_limiter.limit):
        app_module.sync_global_limiter.allow("global")
    assert client.post("/api/sync", json={"channel_ids": ["UC" + "N" * 22]}).status_code == 429
    db = SessionLocal()
    assert db.query(Channel).count() == 2
    db.close()


def test_over_cap_add_does_not_evict_without_enough_idle(client, monkeypatch):
    monkeypatch.setattr(app_module, "MAX_TOTAL_CHANNELS", 1)
    monkeypatch.setattr(app_module, "fetch_channel_title", lambda cid: "Gamma")
    db = SessionLocal()
    _age_channels(db, [CH_A], {CH_B: 30})
    assert client.post("/api/channels", json={"channel_id": "UC" + "G" * 22}).status_code == 503
    assert db.query(Channel).count() == 2
    db.close()


def test_over_cap_registry_heals_when_enough_idle_channels(client, monkeypatch):
    monkeypatch.setattr(app_module, "MAX_TOTAL_CHANNELS", 1)
    monkeypatch.setattr(app_module, "fetch_channel_title", lambda cid: "Gamma")
    db = SessionLocal()
    _age_channels(db, [], {CH_A: 30, CH_B: 40})
    db.close()
    monkeypatch.setattr(app_module, "MAX_TOTAL_CHANNELS", 2)
    db = SessionLocal()
    db.add(Channel(channel_id="UC" + "H" * 22, name="H", last_requested_at=utcnow()))
    db.commit()
    gamma = "UC" + "G" * 22
    assert client.post("/api/channels", json={"channel_id": gamma}).status_code == 200
    assert {c.channel_id for c in db.query(Channel).all()} == {"UC" + "H" * 22, gamma}
    db.close()


@pytest.fixture()
def fake_llm(monkeypatch):
    calls = []
    monkeypatch.setattr(pipeline, "llm_available", lambda: True)
    monkeypatch.setattr(pipeline, "generate_short_inshorts_summary", lambda src, t, c: calls.append(src) or f"short:{src[:12]}")
    monkeypatch.setattr(pipeline, "generate_full_digest", lambda src, t, c, vid=None: "## TL;DR\nok")
    return calls


TRANSCRIPT = "caption words " * 30


def test_device_captions_summarize_pending_video(client, fake_llm):
    res = client.post("/api/videos/ppppppppppp/summary", json={"transcript": TRANSCRIPT})
    assert res.status_code == 200
    body = res.json()
    assert body["summary_status"] == "ready" and body["label_api"] == "Captions"
    assert body["short_summary"].startswith("short:caption")
    assert "transcript" not in body and "description" not in body
    # Ready summaries are served from cache without another LLM call.
    assert client.post("/api/videos/ppppppppppp/summary", json={"transcript": TRANSCRIPT}).status_code == 200
    assert len(fake_llm) == 1


def test_description_fallback_can_be_upgraded_by_captions_once(client, fake_llm):
    first = client.post("/api/videos/ppppppppppp/summary", json={}).json()
    assert first["label_api"] == "Description" and fake_llm == ["Launch notes"]
    assert client.post("/api/videos/ppppppppppp/summary", json={}).json()["label_api"] == "Description"
    upgraded = client.post("/api/videos/ppppppppppp/summary", json={"transcript": TRANSCRIPT}).json()
    assert upgraded["label_api"] == "Captions"
    client.post("/api/videos/ppppppppppp/summary", json={"transcript": TRANSCRIPT})
    assert len(fake_llm) == 2


def test_summary_endpoint_validates_and_rate_limits(client, fake_llm, monkeypatch):
    assert client.post("/api/videos/bad/summary", json={}).status_code == 404
    assert client.post("/api/videos/zzzzzzzzzzz/summary", json={}).status_code == 404
    monkeypatch.setattr(pipeline, "llm_available", lambda: False)
    assert client.post("/api/videos/ppppppppppp/summary", json={}).status_code == 503
    monkeypatch.setattr(app_module.summary_ip_limiter, "limit", 0)
    assert client.post("/api/videos/ppppppppppp/summary", json={}).status_code == 429


def test_failed_summary_keeps_video_pending(client, monkeypatch):
    monkeypatch.setattr(pipeline, "llm_available", lambda: True)
    monkeypatch.setattr(pipeline, "generate_short_inshorts_summary", lambda *a: None)
    assert client.post("/api/videos/ppppppppppp/summary", json={}).status_code == 502
    detail = client.get("/api/videos/ppppppppppp").json()
    assert detail["summary_status"] == "pending"


def test_concurrent_summary_of_same_video_is_rejected(client, fake_llm):
    app_module._summarizing.add("ppppppppppp")
    try:
        assert client.post("/api/videos/ppppppppppp/summary", json={}).status_code == 409
    finally:
        app_module._summarizing.discard("ppppppppppp")


def test_blocked_creator_is_removed_and_cannot_be_added(client, monkeypatch):
    assert client.post("/api/admin/blocked-channels", json={"channel_id": CH_A}).status_code == 401
    res = client.post("/api/admin/blocked-channels", json={"channel_id": CH_A, "reason": "creator request"}, headers=ADMIN)
    assert res.json() == {"status": "blocked", "channel_id": CH_A}
    assert client.get("/api/videos", params={"channel_ids": CH_A}).json() == []
    added = client.post("/api/channels", json={"channel_id": CH_A})
    assert added.status_code == 403 and "asked not to be included" in added.json()["detail"]
    monkeypatch.setattr(app_module, "fetch_channel_title", lambda cid: "Alpha")
    assert client.post("/api/sync", json={"channel_ids": [CH_A]}).status_code == 404
    assert [b["channel_id"] for b in client.get("/api/admin/blocked-channels", headers=ADMIN).json()] == [CH_A]
    assert client.delete(f"/api/admin/blocked-channels/{CH_A}", headers=ADMIN).status_code == 200
    assert client.post("/api/channels", json={"channel_id": CH_A}).status_code == 200


def test_handles_resolve_with_official_data_api_when_configured(client, monkeypatch):
    captured = {}

    class Resp:
        status_code = 200

        def json(self):
            return {"items": [{"id": "UC" + "D" * 22}]}

    def fake_get(url, params=None, headers=None, timeout=None, **kw):
        captured.update(url=url, params=params, headers=headers)
        return Resp()

    monkeypatch.setenv("YOUTUBE_API_KEY", "yt-key")
    monkeypatch.setattr(app_module.requests, "get", fake_get)
    assert app_module.resolve_channel_id("@mkbhd") == "UC" + "D" * 22
    assert captured["url"].startswith("https://www.googleapis.com/youtube/v3/channels")
    assert captured["params"] == {"part": "id", "forHandle": "@mkbhd"}
    assert captured["headers"] == {"x-goog-api-key": "yt-key"}


def test_health_exposes_contact_email(client, monkeypatch):
    monkeypatch.setenv("CONTACT_EMAIL", "takedown@example.com")
    assert client.get("/api/health").json()["contact_email"] == "takedown@example.com"


def test_blocked_videos_are_hidden_from_detail_and_not_recorded(client):
    db = SessionLocal()
    db.add(BlockedChannel(channel_id=CH_A))
    db.commit()
    assert client.get("/api/videos/aaaaaaaaaaa").status_code == 404

    class Entry:
        yt_videoid = "nnnnnnnnnnn"
        title = "Uploaded after opt-out"
        published_parsed = datetime.datetime.now(datetime.timezone.utc).timetuple()

    ch = db.query(Channel).filter(Channel.channel_id == CH_A).one()
    assert pipeline.record_video(db, ch, Entry()) is False
    db.close()


def test_legacy_custom_urls_skip_the_username_lookup(monkeypatch):
    monkeypatch.setenv("YOUTUBE_API_KEY", "yt-key")
    monkeypatch.setattr(app_module, "_resolve_with_data_api", lambda *a: pytest.fail("used forUsername for /c/"))
    monkeypatch.setattr(app_module, "_fetch_youtube_page", lambda t: '"externalId":"UC' + "C" * 22 + '"')
    assert app_module.resolve_channel_id("https://www.youtube.com/c/SomeAlias") == "UC" + "C" * 22


def test_failed_caption_upgrade_keeps_existing_digest(client, fake_llm, monkeypatch):
    client.post("/api/videos/ppppppppppp/summary", json={})
    monkeypatch.setattr(pipeline, "generate_full_digest", lambda *a: None)
    assert client.post("/api/videos/ppppppppppp/summary", json={"transcript": TRANSCRIPT}).status_code == 502
    detail = client.get("/api/videos/ppppppppppp").json()
    assert detail["label_api"] == "Description" and detail["summary_api"] == "## TL;DR\nok"


def test_late_description_request_does_not_overwrite_caption_summary(client, fake_llm, monkeypatch):
    real_refresh = None

    def finish_with_captions_first(self, instance, *a, **kw):
        db = SessionLocal()
        v = db.query(Video).filter(Video.video_id == "ppppppppppp").one()
        v.summary_status, v.label_api, v.short_summary = "ready", "Captions", "from captions"
        db.commit()
        db.close()
        return real_refresh(self, instance, *a, **kw)

    from sqlalchemy.orm import Session as OrmSession
    real_refresh = OrmSession.refresh
    monkeypatch.setattr(OrmSession, "refresh", finish_with_captions_first)
    body = client.post("/api/videos/ppppppppppp/summary", json={}).json()
    assert body["label_api"] == "Captions" and fake_llm == []


def test_private_mode_requires_the_app_key(client, monkeypatch):
    monkeypatch.setenv("APP_ACCESS_KEY", "app-secret")
    assert client.get("/api/health").status_code == 200
    denied = client.get("/api/videos", params={"channel_ids": CH_A})
    assert denied.status_code == 401 and denied.json()["detail"] == "This SkimTube server is private."
    assert client.get("/api/videos", params={"channel_ids": CH_A}, headers={"X-App-Key": "wrong"}).status_code == 401
    assert client.get("/api/videos", params={"channel_ids": CH_A}, headers={"X-App-Key": "app-secret"}).status_code == 200
    assert client.get("/api/channels", headers=ADMIN).status_code == 200
