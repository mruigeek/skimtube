import datetime
import json
import logging
import os

from dotenv import load_dotenv
from sqlalchemy import (
    Boolean,
    Column,
    DateTime,
    ForeignKey,
    Integer,
    String,
    Text,
    create_engine,
    inspect,
    text,
)
from sqlalchemy.orm import declarative_base, relationship, sessionmaker

load_dotenv()

logger = logging.getLogger("skimtube.db")

_BACKEND_DIR = os.path.dirname(os.path.abspath(__file__))
_DEFAULT_SQLITE_URL = f"sqlite:///{os.path.join(_BACKEND_DIR, 'summarizer.db')}"


def _database_url() -> str:
    url = os.getenv("DATABASE_URL", "").strip() or _DEFAULT_SQLITE_URL
    # Heroku/Render/Supabase style URLs use the legacy "postgres://" scheme.
    if url.startswith("postgres://"):
        url = "postgresql://" + url[len("postgres://"):]
    return url


DATABASE_URL = _database_url()
_IS_SQLITE = DATABASE_URL.startswith("sqlite")

ENGINE = create_engine(
    DATABASE_URL,
    connect_args={"check_same_thread": False} if _IS_SQLITE else {},
    pool_pre_ping=True,
    **({} if _IS_SQLITE else {"pool_size": 5, "max_overflow": 5, "pool_recycle": 1800}),
)
SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=ENGINE)

Base = declarative_base()


def utcnow() -> datetime.datetime:
    """Naive UTC timestamp (all DB datetimes are stored as naive UTC)."""
    return datetime.datetime.now(datetime.timezone.utc).replace(tzinfo=None)


class Channel(Base):
    __tablename__ = "channels"

    id = Column(Integer, primary_key=True, index=True)
    channel_id = Column(String(64), unique=True, index=True, nullable=False)
    name = Column(String(200), nullable=False)
    created_at = Column(DateTime, default=utcnow)
    # Last time any client asked for this channel's feed; idle channels are not synced.
    last_requested_at = Column(DateTime, default=utcnow, index=True)

    videos = relationship("Video", back_populates="channel_obj", cascade="all, delete-orphan")


class Video(Base):
    __tablename__ = "videos"

    id = Column(Integer, primary_key=True, index=True)
    video_id = Column(String(32), unique=True, index=True, nullable=False)
    channel_id = Column(String(64), ForeignKey("channels.channel_id"), index=True, nullable=False)
    channel_name = Column(String(200), nullable=False)
    title = Column(String(500), nullable=False)
    published_at = Column(DateTime, index=True, nullable=False)
    thumbnail_url = Column(String(500), nullable=False)
    short_summary = Column(Text, nullable=False)
    summary_file = Column(String, nullable=True)
    summary_api = Column(Text, nullable=True)
    summary_local = Column(Text, nullable=True)
    label_api = Column(String(64), nullable=True)
    label_local = Column(String(64), nullable=True)
    content_type = Column(String(32), default="general", index=True)
    is_bookmarked = Column(Boolean, default=False, index=True)
    processed_at = Column(DateTime, default=utcnow)
    # "pending" until a device sends captions (or asks for a description-based summary).
    summary_status = Column(String(16), default="ready", index=True, nullable=False)
    # Public RSS description, used as the summary source when captions aren't available.
    description = Column(Text, nullable=True)

    channel_obj = relationship("Channel", back_populates="videos")


class BlockedChannel(Base):
    """Creators who asked to be excluded. Their channels can't be added and are never synced."""
    __tablename__ = "blocked_channels"

    id = Column(Integer, primary_key=True, index=True)
    channel_id = Column(String(64), unique=True, index=True, nullable=False)
    reason = Column(String(500), nullable=True)
    created_at = Column(DateTime, default=utcnow)


def _add_missing_columns():
    """Minimal forward-only migration for columns added after the first release."""
    inspector = inspect(ENGINE)
    tables = inspector.get_table_names()
    if "channels" in tables:
        existing = {c["name"] for c in inspector.get_columns("channels")}
        if "last_requested_at" not in existing:
            with ENGINE.begin() as conn:
                conn.execute(text("ALTER TABLE channels ADD COLUMN last_requested_at TIMESTAMP"))
                conn.execute(text("UPDATE channels SET last_requested_at = created_at"))
    if "videos" in tables:
        existing = {c["name"] for c in inspector.get_columns("videos")}
        with ENGINE.begin() as conn:
            if "summary_status" not in existing:
                conn.execute(text("ALTER TABLE videos ADD COLUMN summary_status VARCHAR(16) NOT NULL DEFAULT 'ready'"))
            if "description" not in existing:
                conn.execute(text("ALTER TABLE videos ADD COLUMN description TEXT"))


def init_db():
    Base.metadata.create_all(bind=ENGINE)
    _add_missing_columns()
    seed_from_existing_json()


def seed_from_existing_json():
    """Seed channels from backend/channels.json when present (self-hosted setups)."""
    channels_file = os.path.join(_BACKEND_DIR, "channels.json")
    if not os.path.exists(channels_file):
        return
    db = SessionLocal()
    try:
        with open(channels_file, "r", encoding="utf-8") as f:
            data = json.load(f)
        for ch in data.get("channels", []):
            cid = ch.get("channel_id")
            if cid and not db.query(Channel).filter(Channel.channel_id == cid).first():
                db.add(Channel(channel_id=cid, name=ch.get("name", "Unknown")))
        db.commit()
    except Exception as e:
        logger.warning("Seeding channels failed: %s", e)
    finally:
        db.close()


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
