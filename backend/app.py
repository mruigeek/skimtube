from __future__ import annotations

import datetime
import json
import logging
import os
import re
import sys
import threading
from contextlib import asynccontextmanager
from html import unescape
from typing import Optional
from urllib.parse import unquote, urlparse

import feedparser
import requests
from apscheduler.schedulers.background import BackgroundScheduler
from fastapi import BackgroundTasks, Depends, FastAPI, Header, HTTPException, Query, Request
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, ConfigDict, Field, field_serializer
from sqlalchemy.orm import Session

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

try:
    from backend import pipeline
    from backend.database import BlockedChannel, Channel, Video, get_db, init_db, utcnow
    from backend.security import (
        YOUTUBE_HOSTS, RateLimiter, client_ip, enforce, is_admin, is_valid_channel_id,
        is_valid_video_id, normalize_channel_input, require_admin, require_app_key,
    )
except ModuleNotFoundError:
    import pipeline
    from database import BlockedChannel, Channel, Video, get_db, init_db, utcnow
    from security import (
        YOUTUBE_HOSTS, RateLimiter, client_ip, enforce, is_admin, is_valid_channel_id,
        is_valid_video_id, normalize_channel_input, require_admin, require_app_key,
    )

logging.basicConfig(level=os.getenv("LOG_LEVEL", "INFO"), format="%(asctime)s %(levelname)s %(name)s: %(message)s")
logger = logging.getLogger("skimtube.api")

MAX_CHANNELS_PER_REQUEST = 50
MAX_TOTAL_CHANNELS = int(os.getenv("MAX_TOTAL_CHANNELS", "500"))
SCHEDULE_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "schedule_settings.json")
DEFAULT_SCHEDULE = {"enabled": True, "hour": 8, "minute": 0}

channel_add_limiter = RateLimiter(limit=int(os.getenv("RATE_LIMIT_CHANNEL_ADDS", "20")), window_seconds=3600)
sync_ip_limiter = RateLimiter(limit=int(os.getenv("RATE_LIMIT_SYNCS", "6")), window_seconds=3600)
sync_global_limiter = RateLimiter(limit=int(os.getenv("RATE_LIMIT_SYNCS_GLOBAL", "30")), window_seconds=3600)
read_limiter = RateLimiter(limit=int(os.getenv("RATE_LIMIT_READS", "300")), window_seconds=60)
summary_ip_limiter = RateLimiter(limit=int(os.getenv("RATE_LIMIT_SUMMARIES", "60")), window_seconds=3600)
summary_global_limiter = RateLimiter(limit=int(os.getenv("RATE_LIMIT_SUMMARIES_GLOBAL", "300")), window_seconds=3600)

_summarizing: set[str] = set()
_summarizing_lock = threading.Lock()

scheduler = BackgroundScheduler(timezone="UTC")


# ---------------------------------------------------------------------------
# Schedule settings (admin only)
# ---------------------------------------------------------------------------

def load_schedule_settings() -> dict:
    try:
        with open(SCHEDULE_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
        return {**DEFAULT_SCHEDULE, **{k: data[k] for k in DEFAULT_SCHEDULE if k in data}}
    except (OSError, ValueError):
        return dict(DEFAULT_SCHEDULE)


def save_schedule_settings(settings: dict):
    with open(SCHEDULE_FILE, "w", encoding="utf-8") as f:
        json.dump(settings, f)


def update_active_scheduler_job():
    if scheduler.get_job("daily_rss_check"):
        scheduler.remove_job("daily_rss_check")
    settings = load_schedule_settings()
    if settings.get("enabled", True):
        scheduler.add_job(
            pipeline.process_all_channels,
            "cron",
            hour=settings["hour"],
            minute=settings["minute"],
            id="daily_rss_check",
            replace_existing=True,
        )


@asynccontextmanager
async def lifespan(_: FastAPI):
    init_db()
    if os.getenv("ENABLE_SCHEDULER", "true").lower() == "true":
        scheduler.start()
        update_active_scheduler_job()
    yield
    if scheduler.running:
        scheduler.shutdown(wait=False)


app = FastAPI(
    title="SkimTube API",
    description="Serves byte-sized YouTube video summaries to the SkimTube mobile app.",
    version="1.1.0",
    lifespan=lifespan,
    dependencies=[Depends(require_app_key)],
    docs_url="/docs" if os.getenv("ENABLE_DOCS", "true").lower() == "true" else None,
    redoc_url=None,
)

_origins = [o.strip() for o in os.getenv("ALLOWED_ORIGINS", "*").split(",") if o.strip()]
app.add_middleware(
    CORSMiddleware,
    allow_origins=_origins,
    allow_credentials=False,
    allow_methods=["GET", "POST", "PUT", "DELETE", "OPTIONS"],
    allow_headers=["Content-Type", "X-Admin-Key", "X-App-Key"],
)


@app.middleware("http")
async def security_headers(request: Request, call_next):
    response = await call_next(request)
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("X-Frame-Options", "DENY")
    response.headers.setdefault("Referrer-Policy", "no-referrer")
    if request.url.path.startswith("/api/"):
        response.headers.setdefault("Cache-Control", "no-store")
    return response


# ---------------------------------------------------------------------------
# Schemas
# ---------------------------------------------------------------------------

def _as_utc(value: datetime.datetime) -> str:
    if value.tzinfo is None:
        value = value.replace(tzinfo=datetime.timezone.utc)
    return value.isoformat()


class ChannelCreate(BaseModel):
    channel_id: str = Field(min_length=1, max_length=300, description="Channel ID, @handle or youtube.com URL")
    name: Optional[str] = Field(default=None, max_length=200)


class ChannelResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    channel_id: str
    name: str
    created_at: datetime.datetime

    @field_serializer("created_at")
    def _ser_created(self, v: datetime.datetime) -> str:
        return _as_utc(v)


class VideoFeedResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    video_id: str
    channel_id: str
    channel_name: str
    title: str
    published_at: datetime.datetime
    thumbnail_url: str
    short_summary: str
    content_type: str
    label_api: Optional[str] = None
    label_local: Optional[str] = None
    summary_status: str = "ready"

    @field_serializer("published_at")
    def _ser_published(self, v: datetime.datetime) -> str:
        return _as_utc(v)


class VideoDetailResponse(VideoFeedResponse):
    summary_api: Optional[str] = None
    summary_local: Optional[str] = None


class ScheduleSettings(BaseModel):
    enabled: bool
    hour: int = Field(ge=0, le=23)
    minute: int = Field(ge=0, le=59)


class SummaryRequest(BaseModel):
    transcript: Optional[str] = Field(
        default=None, max_length=pipeline.MAX_TRANSCRIPT_CHARS * 2,
        description="Caption text fetched by the viewer's device. Omit to summarize the public description.",
    )


class BlockRequest(BaseModel):
    channel_id: str = Field(min_length=1, max_length=300)
    reason: Optional[str] = Field(default=None, max_length=500)


class SyncRequest(BaseModel):
    channel_ids: list[str] = Field(default_factory=list, max_length=MAX_CHANNELS_PER_REQUEST)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def parse_channel_ids(raw: Optional[str]) -> list[str]:
    if not raw:
        return []
    ids = []
    for part in raw.split(","):
        cid = part.strip()
        if cid and is_valid_channel_id(cid) and cid not in ids:
            ids.append(cid)
    if len(ids) > MAX_CHANNELS_PER_REQUEST:
        raise HTTPException(status_code=400, detail=f"At most {MAX_CHANNELS_PER_REQUEST} channels per request.")
    return ids


def touch_channels(db: Session, channel_ids: list[str]):
    """Record that a client still follows these channels so the daily sync keeps them."""
    if not channel_ids:
        return
    cutoff = utcnow() - datetime.timedelta(hours=1)
    db.query(Channel).filter(
        Channel.channel_id.in_(channel_ids),
        (Channel.last_requested_at == None) | (Channel.last_requested_at < cutoff),  # noqa: E711
    ).update({Channel.last_requested_at: utcnow()}, synchronize_session=False)
    db.commit()


def is_blocked(db: Session, channel_id: str) -> bool:
    return db.query(BlockedChannel.id).filter(BlockedChannel.channel_id == channel_id).first() is not None


CREATOR_OPTED_OUT = "This creator has asked not to be included in SkimTube."

_YT_HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0 Safari/537.36",
    "Accept-Language": "en-US,en;q=0.9",
    "Cookie": "CONSENT=YES+1",
}
_CHANNEL_ID_PATTERNS = [
    re.compile(r"youtube\.com/feeds/videos\.xml\?channel_id=(UC[A-Za-z0-9_-]{22})"),
    re.compile(r'itemprop="channelId"\s+content="(UC[A-Za-z0-9_-]{22})"'),
    re.compile(r'<link rel="canonical" href="https://www\.youtube\.com/channel/(UC[A-Za-z0-9_-]{22})"'),
    re.compile(r'"externalId":"(UC[A-Za-z0-9_-]{22})"'),
]


def _fetch_youtube_page(url: str) -> Optional[str]:
    """GET a youtube.com page, following redirects only while they stay on YouTube hosts."""
    for _ in range(4):
        resp = requests.get(url, headers=_YT_HEADERS, timeout=10, allow_redirects=False)
        if resp.is_redirect or resp.is_permanent_redirect:
            nxt = requests.compat.urljoin(url, resp.headers.get("location", ""))
            if (urlparse(nxt).hostname or "").lower() not in YOUTUBE_HOSTS | {"consent.youtube.com"}:
                return None
            url = nxt
            continue
        return resp.text if resp.status_code == 200 else None
    return None


def resolve_channel_id(input_str: str) -> Optional[str]:
    target = normalize_channel_input(input_str)
    if not target:
        return None
    if is_valid_channel_id(target):
        return target
    api_key = os.getenv("YOUTUBE_API_KEY", "")
    path = unquote(urlparse(target).path).strip("/")
    # The Data API has exact lookups for handles and usernames only; legacy /c/ URLs use the page.
    if api_key and path.startswith(("@", "user/")):
        return _resolve_with_data_api(path, api_key)
    try:
        html = _fetch_youtube_page(target)
    except requests.exceptions.RequestException:
        return None
    if not html:
        return None
    for pattern in _CHANNEL_ID_PATTERNS:
        match = pattern.search(html)
        if match:
            return match.group(1)
    return None


def _resolve_with_data_api(path: str, api_key: str) -> Optional[str]:
    """Resolve an @handle or user/<name> path with the official YouTube Data API (1 quota unit)."""
    if path.startswith("@"):
        params = {"part": "id", "forHandle": path}
    else:
        params = {"part": "id", "forUsername": path.split("/", 1)[1]}
    try:
        resp = requests.get(
            "https://www.googleapis.com/youtube/v3/channels",
            params=params, headers={"x-goog-api-key": api_key}, timeout=10,
        )
        items = resp.json().get("items") or [] if resp.status_code == 200 else []
    except (requests.exceptions.RequestException, ValueError):
        return None
    cid = items[0].get("id") if items else None
    return cid if cid and is_valid_channel_id(cid) else None


def fetch_channel_title(channel_id: str) -> Optional[str]:
    """Look up the channel name from its public RSS feed (also proves the channel exists)."""
    try:
        resp = requests.get(
            f"https://www.youtube.com/feeds/videos.xml?channel_id={channel_id}", headers=_YT_HEADERS, timeout=10
        )
        if resp.status_code != 200:
            return None
        title = (feedparser.parse(resp.content).feed.get("title") or "").strip()
        return unescape(title)[:200] or None
    except requests.exceptions.RequestException:
        return None


# ---------------------------------------------------------------------------
# Public endpoints
# ---------------------------------------------------------------------------

@app.get("/api/health")
def check_health():
    provider = pipeline.llm_provider()
    return {
        "status": "online",
        "timestamp": datetime.datetime.now(datetime.timezone.utc).isoformat(),
        "llm_provider": provider,
        "llm_connected": pipeline.llm_available(),
        "is_syncing": pipeline.is_syncing(),
        "contact_email": os.getenv("CONTACT_EMAIL", "") or None,
    }


@app.get("/api/videos", response_model=list[VideoFeedResponse])
def get_videos(
    request: Request,
    channel_ids: Optional[str] = Query(default=None, description="Comma-separated channel IDs the device follows"),
    channel_id: Optional[str] = None,
    category: Optional[str] = Query(default=None, max_length=32),
    search: Optional[str] = Query(default=None, max_length=100),
    limit: int = Query(default=100, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    x_admin_key: Optional[str] = Header(default=None),
    db: Session = Depends(get_db),
):
    enforce(read_limiter, client_ip(request))
    ids = parse_channel_ids(channel_ids)
    if channel_id and is_valid_channel_id(channel_id):
        ids = [channel_id] if not ids or channel_id in ids else []
        if not ids:
            return []

    query = db.query(Video).filter(~Video.channel_id.in_(db.query(BlockedChannel.channel_id)))
    if ids:
        query = query.filter(Video.channel_id.in_(ids))
        touch_channels(db, ids)
    elif not is_admin(x_admin_key):
        # Feeds are per-device: without channel IDs there is nothing to show.
        return []

    if category and category.lower() != "all":
        query = query.filter(Video.content_type == category.lower())
    if search:
        query = query.filter(
            Video.title.contains(search, autoescape=True)
            | Video.short_summary.contains(search, autoescape=True)
            | Video.channel_name.contains(search, autoescape=True)
        )
    return query.order_by(Video.published_at.desc()).offset(offset).limit(limit).all()


@app.get("/api/videos/{video_id}", response_model=VideoDetailResponse)
def get_video_detail(video_id: str, request: Request, db: Session = Depends(get_db)):
    enforce(read_limiter, client_ip(request))
    if not is_valid_video_id(video_id):
        raise HTTPException(status_code=404, detail="Video not found")
    video = db.query(Video).filter(Video.video_id == video_id).first()
    if not video or is_blocked(db, video.channel_id):
        raise HTTPException(status_code=404, detail="Video not found")
    return video


@app.post("/api/videos/{video_id}/summary", response_model=VideoDetailResponse)
def summarize_video(video_id: str, body: SummaryRequest, request: Request, db: Session = Depends(get_db)):
    """Summarize a pending video from captions the viewer's device fetched from YouTube.

    Without a transcript the public RSS description is used. Captions may upgrade a
    description-based summary once. Transcripts are never stored or logged."""
    if not is_valid_video_id(video_id):
        raise HTTPException(status_code=404, detail="Video not found")
    video = db.query(Video).filter(Video.video_id == video_id).first()
    if not video or is_blocked(db, video.channel_id):
        raise HTTPException(status_code=404, detail="Video not found")

    transcript = pipeline.clean_transcript(body.transcript)
    upgrade = transcript is not None and video.label_api == "Description"
    if video.summary_status == "ready" and not upgrade:
        return video

    ip = client_ip(request)
    enforce(summary_ip_limiter, ip, "You're summarizing too often. Please try again later.")
    if not summary_global_limiter.would_allow("global"):
        raise HTTPException(status_code=429, detail="The server is busy. Please try again later.",
                            headers={"Retry-After": str(summary_global_limiter.window)})
    with _summarizing_lock:
        if video_id in _summarizing:
            raise HTTPException(status_code=409, detail="This video is already being summarized.")
        _summarizing.add(video_id)
    try:
        # Another request may have finished between the readiness check and claiming the video.
        db.refresh(video)
        if video.summary_status == "ready" and not (transcript and video.label_api == "Description"):
            return video
        if not pipeline.llm_available():
            raise HTTPException(status_code=503, detail="Summaries are temporarily unavailable.")
        enforce(summary_global_limiter, "global", "The server is busy. Please try again later.")
        if not pipeline.summarize_video(db, video, transcript):
            raise HTTPException(status_code=502, detail="Couldn't summarize this video right now.")
    finally:
        with _summarizing_lock:
            _summarizing.discard(video_id)
    db.refresh(video)
    return video


@app.post("/api/channels", response_model=ChannelResponse)
def add_channel(channel: ChannelCreate, request: Request, db: Session = Depends(get_db)):
    enforce(channel_add_limiter, client_ip(request), "Too many channels added. Please try again in an hour.")
    if not normalize_channel_input(channel.channel_id):
        raise HTTPException(status_code=422, detail="Enter a YouTube channel @handle, channel URL or channel ID.")

    resolved_id = resolve_channel_id(channel.channel_id)
    if not resolved_id:
        raise HTTPException(status_code=404, detail="We couldn't find that YouTube channel. Check the handle or URL.")

    if is_blocked(db, resolved_id):
        raise HTTPException(status_code=403, detail=CREATOR_OPTED_OUT)
    existing = db.query(Channel).filter(Channel.channel_id == resolved_id).first()
    if existing:
        touch_channels(db, [resolved_id])
        return existing

    name = fetch_channel_title(resolved_id)
    if not name:
        raise HTTPException(status_code=404, detail="We couldn't find that YouTube channel. Check the handle or URL.")
    if not make_room(db):
        raise HTTPException(status_code=503, detail="This server is at capacity. Please try again later.")

    new_ch = Channel(channel_id=resolved_id, name=name, last_requested_at=utcnow())
    db.add(new_ch)
    db.commit()
    db.refresh(new_ch)
    return new_ch


def make_room(db: Session, keep: frozenset[str] = frozenset()) -> bool:
    """Ensure one more channel fits by evicting the least recently requested idle channels.

    Nothing is deleted unless enough idle channels exist to free a slot, so an over-cap registry
    (lowered cap or concurrent adds) heals itself without losing data on a rejected add."""
    needed = db.query(Channel).count() - MAX_TOTAL_CHANNELS + 1
    if needed <= 0:
        return True
    cutoff = utcnow() - datetime.timedelta(days=pipeline.CHANNEL_IDLE_DAYS)
    query = db.query(Channel.channel_id).filter(
        (Channel.last_requested_at == None) | (Channel.last_requested_at < cutoff)  # noqa: E711
    )
    if keep:
        query = query.filter(~Channel.channel_id.in_(keep))
    victims = [cid for (cid,) in query.order_by(Channel.last_requested_at.asc()).limit(needed).all()]
    if len(victims) < needed:
        return False
    db.query(Video).filter(Video.channel_id.in_(victims)).delete(synchronize_session=False)
    db.query(Channel).filter(Channel.channel_id.in_(victims)).delete(synchronize_session=False)
    db.commit()
    return True


MAX_AUTO_REGISTER_PER_SYNC = 10


def register_known_ids(db: Session, ids: list[str], ip: Optional[str] = None) -> list[str]:
    """Return the IDs the server knows, re-registering valid IDs a device already follows
    (e.g. after the database was reset or migrated). Public callers spend channel-add quota."""
    known = {c for (c,) in db.query(Channel.channel_id).filter(Channel.channel_id.in_(ids)).all()}
    blocked = {c for (c,) in db.query(BlockedChannel.channel_id).filter(BlockedChannel.channel_id.in_(ids)).all()}
    keep = frozenset(ids)
    for cid in [c for c in ids if c not in known and c not in blocked][:MAX_AUTO_REGISTER_PER_SYNC]:
        if ip is not None and not channel_add_limiter.allow(ip):
            break
        name = fetch_channel_title(cid)
        if not name or not make_room(db, keep):
            continue
        db.add(Channel(channel_id=cid, name=name, last_requested_at=utcnow()))
        db.commit()
        known.add(cid)
    return [cid for cid in ids if cid in known]


@app.post("/api/sync")
def trigger_sync(
    request: Request,
    background_tasks: BackgroundTasks,
    body: Optional[SyncRequest] = None,
    x_admin_key: Optional[str] = Header(default=None),
    db: Session = Depends(get_db),
):
    admin = is_admin(x_admin_key)
    ids = [cid for cid in (body.channel_ids if body else []) if is_valid_channel_id(cid)]
    if not admin:
        if not ids:
            raise HTTPException(status_code=400, detail="channel_ids is required.")
        enforce(sync_ip_limiter, client_ip(request), "You're syncing too often. Please try again later.")

    if pipeline.is_syncing():
        return {"status": "already_syncing", "message": "A sync is already running."}

    if not admin and not sync_global_limiter.would_allow("global"):
        raise HTTPException(status_code=429, detail="The server is busy. Please try again later.",
                            headers={"Retry-After": str(sync_global_limiter.window)})

    if ids:
        ids = register_known_ids(db, ids, None if admin else client_ip(request))
        if not ids:
            raise HTTPException(status_code=404, detail="None of these channels are registered. Add them first.")
        touch_channels(db, ids)

    if not admin:
        # Charge the shared budget only for syncs that will actually run.
        enforce(sync_global_limiter, "global", "The server is busy. Please try again later.")

    background_tasks.add_task(pipeline.process_all_channels, None, ids or None)
    return {"status": "sync_started", "message": "Sync started."}


@app.get("/api/sync/status")
def get_sync_status():
    return {"is_syncing": pipeline.is_syncing()}


# ---------------------------------------------------------------------------
# Admin endpoints (require X-Admin-Key)
# ---------------------------------------------------------------------------

@app.get("/api/channels", response_model=list[ChannelResponse], dependencies=[Depends(require_admin)])
def get_channels(db: Session = Depends(get_db)):
    return db.query(Channel).order_by(Channel.name.asc()).all()


@app.delete("/api/channels/{channel_id}", dependencies=[Depends(require_admin)])
def delete_channel(channel_id: str, db: Session = Depends(get_db)):
    ch = db.query(Channel).filter(Channel.channel_id == channel_id).first()
    if not ch:
        raise HTTPException(status_code=404, detail="Channel not found")
    db.delete(ch)
    db.commit()
    return {"status": "deleted", "channel_id": channel_id}


@app.get("/api/admin/blocked-channels", dependencies=[Depends(require_admin)])
def list_blocked_channels(db: Session = Depends(get_db)):
    rows = db.query(BlockedChannel).order_by(BlockedChannel.created_at.desc()).all()
    return [{"channel_id": b.channel_id, "reason": b.reason, "created_at": _as_utc(b.created_at)} for b in rows]


@app.post("/api/admin/blocked-channels", dependencies=[Depends(require_admin)])
def block_channel(body: BlockRequest, db: Session = Depends(get_db)):
    """Honor a creator opt-out or takedown: delete their summaries and refuse the channel from now on."""
    cid = resolve_channel_id(body.channel_id)
    if not cid:
        raise HTTPException(status_code=404, detail="Channel not found")
    db.query(Video).filter(Video.channel_id == cid).delete(synchronize_session=False)
    db.query(Channel).filter(Channel.channel_id == cid).delete(synchronize_session=False)
    if not is_blocked(db, cid):
        db.add(BlockedChannel(channel_id=cid, reason=body.reason))
    db.commit()
    return {"status": "blocked", "channel_id": cid}


@app.delete("/api/admin/blocked-channels/{channel_id}", dependencies=[Depends(require_admin)])
def unblock_channel(channel_id: str, db: Session = Depends(get_db)):
    deleted = db.query(BlockedChannel).filter(BlockedChannel.channel_id == channel_id).delete()
    db.commit()
    if not deleted:
        raise HTTPException(status_code=404, detail="Channel is not blocked")
    return {"status": "unblocked", "channel_id": channel_id}


@app.get("/api/schedule", response_model=ScheduleSettings, dependencies=[Depends(require_admin)])
def get_schedule():
    return load_schedule_settings()


@app.post("/api/schedule", response_model=ScheduleSettings, dependencies=[Depends(require_admin)])
def post_schedule(settings: ScheduleSettings):
    save_schedule_settings(settings.model_dump())
    if scheduler.running:
        update_active_scheduler_job()
    return settings


if __name__ == "__main__":
    import uvicorn

    uvicorn.run("backend.app:app", host="0.0.0.0", port=int(os.getenv("PORT", "8000")))
