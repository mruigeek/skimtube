import datetime

import pytest
from fastapi.testclient import TestClient

from backend import app as app_module
from backend import pipeline
from backend.database import Channel, SessionLocal, Video, init_db, utcnow

CH_A = "UC" + "A" * 22
CH_B = "UC" + "B" * 22
ADMIN = {"X-Admin-Key": "test-admin-key"}


@pytest.fixture()
def client(monkeypatch):
    init_db()
    db = SessionLocal()
    db.query(Video).delete()
    db.query(Channel).delete()
    for cid, name in ((CH_A, "Alpha"), (CH_B, "Beta")):
        db.add(Channel(channel_id=cid, name=name))
    now = utcnow()
    db.add_all([
        Video(video_id="aaaaaaaaaaa", channel_id=CH_A, channel_name="Alpha", title="Alpha video",
              published_at=now, thumbnail_url="t", short_summary="alpha summary", summary_api="## Key", content_type="tech"),
        Video(video_id="bbbbbbbbbbb", channel_id=CH_B, channel_name="Beta", title="Beta 100% video",
              published_at=now - datetime.timedelta(hours=1), thumbnail_url="t", short_summary="beta", content_type="news"),
    ])
    db.commit()
    db.close()
    for limiter in (app_module.channel_add_limiter, app_module.sync_ip_limiter,
                    app_module.sync_global_limiter, app_module.read_limiter):
        limiter.reset()
    monkeypatch.setattr(pipeline, "process_all_channels", lambda *a, **k: {"status": "success"})
    with TestClient(app_module.app) as c:
        yield c


def test_feed_is_scoped_to_requested_channels(client):
    assert client.get("/api/videos").json() == []
    ids = [v["video_id"] for v in client.get("/api/videos", params={"channel_ids": CH_A}).json()]
    assert ids == ["aaaaaaaaaaa"]
    both = client.get("/api/videos", params={"channel_ids": f"{CH_A},{CH_B},not-an-id"}).json()
    assert len(both) == 2
    assert both[0]["published_at"].endswith("+00:00")
    assert "summary_file" not in both[0] and "is_bookmarked" not in both[0]


def test_admin_can_list_all_videos(client):
    assert len(client.get("/api/videos", headers=ADMIN).json()) == 2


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
