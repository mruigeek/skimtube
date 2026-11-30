from __future__ import annotations
import calendar
import datetime
import logging
import os
import re
import threading
import time

import feedparser
import requests
from dotenv import load_dotenv
from sqlalchemy.orm import Session

try:
    from backend.database import BlockedChannel, Video, Channel, SessionLocal, utcnow
    from backend.security import is_valid_video_id
except ModuleNotFoundError:
    from database import BlockedChannel, Video, Channel, SessionLocal, utcnow
    from security import is_valid_video_id

load_dotenv()

logger = logging.getLogger("skimtube.pipeline")

OLLAMA_API_URL = os.getenv('OLLAMA_API_URL', 'http://localhost:11434/api/generate')
OLLAMA_MODEL = os.getenv('OLLAMA_MODEL', 'gemma3:4b')
GEMINI_MODEL = os.getenv('GEMINI_MODEL', 'gemini-2.5-flash')

FEED_WINDOW_HOURS = int(os.getenv('FEED_WINDOW_HOURS', '24'))
# Channels nobody has opened for this many days are skipped to save free-tier LLM quota.
CHANNEL_IDLE_DAYS = int(os.getenv('CHANNEL_IDLE_DAYS', '7'))
# Caps new videos recorded per sync. Summaries are created on demand, not during sync.
MAX_VIDEOS_PER_SYNC = int(os.getenv('MAX_VIDEOS_PER_SYNC', '200'))

_sync_lock = threading.Lock()
IS_SYNCING = False


def is_syncing() -> bool:
    return _sync_lock.locked()


def llm_provider() -> str:
    return 'gemini' if os.getenv('GEMINI_API_KEY') else 'ollama'


def ollama_base_url() -> str:
    return OLLAMA_API_URL.replace('/api/generate', '')


# ---------------------------------------------------------------------------
# Content Type Detection & Smart Sampling Prompts
# ---------------------------------------------------------------------------

NEWS_KEYWORDS = [
    'bbc', 'cnn', 'news', 'reuters', 'guardian', 'times', 'post', 'daily', 'breaking', 'report',
    'press', 'channel', 'update', 'current affairs', 'politics', 'world', 'local'
]
TECH_KEYWORDS = [
    'ai', 'machine learning', 'tutorial', 'coding', 'programming', 'developer', 'software', 'llm',
    'gpt', 'python', 'javascript', 'devops', 'cloud', 'how to', 'build', 'deploy', 'install',
    'setup', 'configure', 'automation', 'model', 'open source', 'tech', 'technology', 'framework',
    'database', 'system design', 'architecture'
]


def detect_content_type(channel_name: str, video_title: str) -> str:
    combined = (channel_name + " " + video_title).lower()
    if 'how i ai' in combined:
        return 'tech'
    if 'money pechu' in combined or 'moneypechu' in combined:
        return 'general'
    
    news_score = sum(1 for kw in NEWS_KEYWORDS if kw in combined)
    tech_score = sum(1 for kw in TECH_KEYWORDS if kw in combined)
    if news_score > tech_score:
        return 'news'
    if tech_score > 0:
        return 'tech'
    return 'general'


def split_transcript_into_chunks(transcript: str, chunk_size: int = 15000, overlap: int = 2000) -> list[str]:
    chunks = []
    text_len = len(transcript)
    start = 0
    while start < text_len:
        end = start + chunk_size
        if end >= text_len:
            chunks.append(transcript[start:])
            break
        
        split_point = end
        for i in range(500):
            char_pos = end - i
            if char_pos <= start:
                break
            if transcript[char_pos] in {'.', '?', '!', '\n'}:
                split_point = char_pos + 1
                break
        
        chunks.append(transcript[start:split_point])
        start = split_point - overlap
        if start < 0:
            start = split_point
    return chunks


def summarize_chunk(chunk: str, chunk_index: int, total_chunks: int, video_title: str) -> str:
    prompt = f"""You are a content analyst. Extract a dense, factual bulleted summary of this segment of a YouTube video transcript.
State facts, metrics, decisions, or steps directly without any meta-intro or filler.

Video Title: {video_title}
Segment: {chunk_index + 1} of {total_chunks}

STRICT INSTRUCTIONS:
- Extract 3-6 bullet points containing concrete, specific numbers, names, tools, decisions, or steps.
- DO NOT use filler or meta-talk like "The speaker talks about" or "This section explains". State facts directly.
- Ensure the output has ONLY bullet points.
- If the segment contains [m:ss] markers, end each bullet with the nearest preceding marker, e.g. [12:30].

Segment Transcript:
{chunk}
"""
    result = call_ollama(prompt)
    return result or ""


def get_dense_takeaways_for_long_transcript(transcript: str, video_title: str) -> str:
    chunks = split_transcript_into_chunks(transcript)
    chunk_summaries = []
    for idx, chunk in enumerate(chunks):
        summary = summarize_chunk(chunk, idx, len(chunks), video_title)
        if summary:
            chunk_summaries.append(summary)
    return "\n\n".join(chunk_summaries)


def prepare_transcript_for_llm(transcript: str, max_chars: int = 24000) -> str:
    """Sample transcript across start, middle, and end if it exceeds max_chars."""
    if len(transcript) <= max_chars:
        return transcript

    section_size = max_chars // 3
    start = transcript[:section_size]
    mid_start = (len(transcript) // 2) - (section_size // 2)
    middle = transcript[mid_start: mid_start + section_size]
    end = transcript[-section_size:]
    return f"{start}\n\n[... middle section ...]\n\n{middle}\n\n[... final section ...]\n\n{end}"


def call_gemini(prompt: str) -> str | None:
    api_key = os.getenv("GEMINI_API_KEY")
    if not api_key:
        return None
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{GEMINI_MODEL}:generateContent"
    payload = {
        "contents": [{"parts": [{"text": prompt}]}],
        "generationConfig": {"temperature": 0.1, "maxOutputTokens": 8192},
    }
    # Key goes in a header (never the URL) so it cannot leak into logs or exception messages.
    headers = {"x-goog-api-key": api_key, "Content-Type": "application/json"}
    for attempt in range(3):
        try:
            resp = requests.post(url, json=payload, headers=headers, timeout=90)
            if resp.status_code in (429, 500, 503) and attempt < 2:
                time.sleep(2 ** (attempt + 1))
                continue
            if resp.status_code != 200:
                logger.warning("Gemini request failed with HTTP %s", resp.status_code)
                return None
            data = resp.json()
            return data['candidates'][0]['content']['parts'][0]['text'].strip()
        except requests.exceptions.RequestException as e:
            logger.warning("Gemini request error: %s", type(e).__name__)
        except (KeyError, IndexError, ValueError):
            logger.warning("Gemini returned an unexpected response shape")
            return None
    return None


def call_ollama(prompt: str) -> str | None:
    """Route a prompt to the configured LLM (Gemini when GEMINI_API_KEY is set, else Ollama)."""
    if os.getenv("GEMINI_API_KEY"):
        return call_gemini(prompt)

    payload = {
        "model": OLLAMA_MODEL,
        "prompt": prompt,
        "stream": False,
        "options": {"temperature": 0.2, "top_p": 0.9},
    }
    try:
        resp = requests.post(OLLAMA_API_URL, json=payload, timeout=300)
        resp.raise_for_status()
        return resp.json().get('response', '').strip() or None
    except Exception as e:
        logger.warning("Ollama request failed: %s", e)
        return None


def is_non_english(text: str) -> bool:
    if not text:
        return False
    non_ascii_count = sum(1 for c in text if ord(c) > 127)
    return non_ascii_count > (len(text) * 0.05)


def ensure_english_transcript(transcript: str, video_title: str) -> str:
    if not is_non_english(transcript):
        return transcript

    logger.info("Non-English transcript detected for '%s'; translating first", video_title)
    prompt = f"Translate and summarize the following non-English transcript into clear, dense, and factual English. State facts directly:\n\n{transcript}"
    translated = call_ollama(prompt)
    if translated:
        return translated
    return transcript


GROUNDING_RULES = """ACCURACY RULES (most important):
- Use ONLY information stated in the source text. Never add outside knowledge, background, or guesses.
- Copy every number, name, date, price, product and version exactly as stated. If unsure, leave it out.
- Attribute opinions, predictions and claims to the speaker ("X argues...", "claims", "expects"); state facts plainly.
- Captions are auto-transcribed and may misspell names; use the spelling from the title or description when they differ.
- Ignore sponsor reads, ads, channel promotion and requests to like/subscribe.
- No filler or meta phrases such as "The video discusses", "In this video", "The speaker explains"."""

# Only the bracketed form the app inserts (and the prompt asks for); "(12:30)" may be a clock time.
_TIMESTAMP = re.compile(r"\[((?:\d{1,2}:)?\d{1,2}:\d{2})\](?!\()")


def single_pass_limit() -> int:
    """Gemini reads a whole transcript at once; small local models need it condensed first."""
    return MAX_TRANSCRIPT_CHARS if os.getenv("GEMINI_API_KEY") else 25000


def condense_for_llm(transcript: str, video_title: str) -> str:
    if not os.getenv("GEMINI_API_KEY"):
        transcript = ensure_english_transcript(transcript, video_title)
    if len(transcript) > single_pass_limit():
        return get_dense_takeaways_for_long_transcript(transcript, video_title)
    return transcript


def strip_timestamps(text: str) -> str:
    return re.sub(r"\s*\[(?:\d{1,2}:)?\d{1,2}:\d{2}\](?!\()", "", text)


def link_timestamps(markdown: str, video_id: str | None) -> str:
    """Turn [m:ss] / (h:mm:ss) markers into links that open the video at that moment."""
    if not video_id:
        return strip_timestamps(markdown)

    def to_link(match: re.Match) -> str:
        parts = [int(p) for p in match.group(1).split(":")]
        seconds = sum(p * 60 ** i for i, p in enumerate(reversed(parts)))
        return f"[{match.group(1)}](https://www.youtube.com/watch?v={video_id}&t={seconds}s)"

    return _TIMESTAMP.sub(to_link, markdown)


def generate_short_inshorts_summary(transcript: str, video_title: str, channel_name: str) -> str | None:
    """One accurate paragraph for the feed card."""
    source_text = condense_for_llm(transcript, video_title)
    words = "40 to 70" if len(source_text) < 1000 else "80 to 120"

    prompt = f"""You write the summary card for a personal video digest app. The reader wants to know, in 30 seconds,
what this video actually says and whether it is worth watching.

Video title: {video_title}
Channel: {channel_name}

{GROUNDING_RULES}

CARD RULES:
- ONE paragraph of {words} words, in English, even if the source is in another language.
- First sentence: the single most important point or conclusion, stated directly.
- Then the most important specifics: numbers, names, decisions, steps or recommendations.
- No headings, bullets, timestamps or markdown. Do not repeat the title.

Source text:
{source_text}
"""
    result = call_ollama(prompt)
    if result:
        clean_result = strip_timestamps(re.sub(r"(?m)^\s*#+\s*|\*+|`+", "", result)).strip()
        clean_result = " ".join(clean_result.split())
        return clean_result or None
    return None


def generate_full_digest(transcript: str, video_title: str, channel_name: str, video_id: str | None = None) -> str | None:
    """TL;DR + key takeaways, with links to the moment each point is made when captions have timestamps."""
    content_type = detect_content_type(channel_name, video_title)
    if content_type == 'news':
        guidance = "News: cover WHO, WHAT, WHERE, WHEN, WHY and the concrete impact (numbers, people affected)."
    elif content_type == 'tech':
        guidance = "Tech: cover the tools, versions, steps, commands, architecture choices and trade-offs exactly as given."
    else:
        guidance = "Analysis/opinion: give the actual argument chain, the evidence offered, and the practical advice."

    source_text = condense_for_llm(transcript, video_title)
    # Checked after condensing: translation can drop markers, and the model must only copy real ones.
    has_timestamps = bool(_TIMESTAMP.search(source_text))
    n = len(source_text)
    count = "1-3" if n < 1000 else "3-5" if n < 6000 else "5-8" if n < 25000 else "6-10"
    timestamp_rule = (
        "- End each takeaway with the timestamp where it is discussed, copied from the nearest preceding "
        "[m:ss] marker in the source (or the marker on the matching source bullet), in the form [m:ss]."
        if has_timestamps else "- Do not invent timestamps."
    )

    prompt = f"""You write the detailed digest for a personal video digest app. The reader uses it instead of watching,
so every point must be accurate and useful on its own.

Video title: {video_title}
Channel: {channel_name}
Focus: {guidance}

{GROUNDING_RULES}

OUTPUT FORMAT (markdown, English, nothing before or after):
## TL;DR
1-2 sentences with the core message or conclusion.

## Key Takeaways
- {count} bullets, most important first. Each bullet is one specific, self-contained point
  (a fact, number, decision, step, recommendation or argument) in 1-2 sentences, with a **bold** lead phrase.
{timestamp_rule}
- Merge repeated points. Skip intros, outros, ads and small talk. Never quote more than a short phrase.

Source text:
{source_text}
"""
    result = call_ollama(prompt)
    return link_timestamps(result.strip(), video_id if has_timestamps else None) if result else None


# ---------------------------------------------------------------------------
# Channel Processing & Cleanup
# ---------------------------------------------------------------------------

def cleanup_old_summaries(db: Session, max_hours: int = FEED_WINDOW_HOURS):
    """Purge video records older than max_hours (bookmarks live on-device, so nothing is lost)."""
    try:
        cutoff = utcnow() - datetime.timedelta(hours=max_hours)
        purged = db.query(Video).filter(Video.published_at < cutoff).delete(synchronize_session=False)
        db.commit()
        if purged:
            logger.info("Cleanup: purged %d videos older than %dh", purged, max_hours)
    except Exception as e:
        db.rollback()
        logger.error("Cleanup error: %s", e)


def parse_entry_published(entry) -> datetime.datetime | None:
    """feedparser returns UTC struct_time values; convert without applying the local timezone."""
    parsed = getattr(entry, 'published_parsed', None) or getattr(entry, 'updated_parsed', None)
    if not parsed:
        return None
    return datetime.datetime.fromtimestamp(calendar.timegm(parsed), datetime.timezone.utc)


def llm_available() -> bool:
    if os.getenv("GEMINI_API_KEY"):
        return True
    try:
        return requests.get(f"{ollama_base_url()}/api/tags", timeout=3).status_code == 200
    except requests.exceptions.RequestException:
        return False


MAX_TRANSCRIPT_CHARS = 200_000
MIN_TRANSCRIPT_CHARS = 200
MAX_DESCRIPTION_CHARS = 5000


def clean_transcript(text: str | None) -> str | None:
    """Normalize device-supplied caption text; too-short text is treated as missing."""
    cleaned = " ".join((text or "").split())[:MAX_TRANSCRIPT_CHARS]
    spoken = strip_timestamps(cleaned)  # [m:ss] markers alone don't count as captions
    return cleaned if len(spoken) >= MIN_TRANSCRIPT_CHARS else None


def record_video(db: Session, ch: Channel, entry) -> bool:
    """Store a new RSS entry as a pending video. Summaries are created later from captions the
    viewer's device fetches (or from the public description), so the server never scrapes YouTube."""
    video_id = getattr(entry, 'yt_videoid', '')
    title = (getattr(entry, 'title', '') or '').strip()
    if not is_valid_video_id(video_id) or not title:
        return False
    # A creator may opt out while a sync is running.
    if db.query(BlockedChannel.id).filter(BlockedChannel.channel_id == ch.channel_id).first():
        return False
    published_dt = parse_entry_published(entry)
    if not published_dt:
        return False

    db.add(Video(
        video_id=video_id,
        channel_id=ch.channel_id,
        channel_name=ch.name,
        title=title[:500],
        published_at=published_dt.replace(tzinfo=None),
        thumbnail_url=f"https://i.ytimg.com/vi/{video_id}/hqdefault.jpg",
        short_summary="",
        summary_status="pending",
        description=(getattr(entry, 'summary', '') or '').strip()[:MAX_DESCRIPTION_CHARS] or None,
        content_type=detect_content_type(ch.name, title),
        processed_at=utcnow(),
    ))
    db.commit()
    return True


def summarize_video(db: Session, video: Video, transcript: str | None) -> bool:
    """Summarize from device-supplied captions, falling back to the RSS description.
    The transcript is only held in memory for the LLM call and is never stored."""
    source = transcript or video.description or ""
    if not source.strip():
        source = video.title
    label = "Captions" if transcript else "Description"

    short_summary = generate_short_inshorts_summary(source, video.title, video.channel_name)
    if not short_summary:
        return False
    full_digest = generate_full_digest(source, video.title, video.channel_name, video.video_id)
    if not full_digest and video.summary_status == "ready":
        return False  # Keep the existing summary and digest rather than downgrading them.

    video.short_summary = short_summary
    video.summary_api = full_digest
    video.summary_local = full_digest
    video.label_api = label
    video.label_local = label
    video.summary_status = "ready"
    video.processed_at = utcnow()
    db.commit()
    return True


def process_all_channels(db: Session | None = None, channel_ids: list[str] | None = None) -> dict:
    """Record recent RSS videos for the given channels (or every recently-requested channel)."""
    global IS_SYNCING
    if not _sync_lock.acquire(blocking=False):
        return {"processed": 0, "status": "already_syncing"}
    IS_SYNCING = True
    close_db_on_exit = db is None
    db = db or SessionLocal()

    try:
        cleanup_old_summaries(db)

        blocked = db.query(BlockedChannel.channel_id)
        query = db.query(Channel).filter(~Channel.channel_id.in_(blocked))
        if channel_ids:
            query = query.filter(Channel.channel_id.in_(channel_ids))
        else:
            idle_cutoff = utcnow() - datetime.timedelta(days=CHANNEL_IDLE_DAYS)
            query = query.filter((Channel.last_requested_at == None) | (Channel.last_requested_at >= idle_cutoff))  # noqa: E711
        channels = query.all()
        if not channels:
            return {"processed": 0, "status": "no_channels"}

        cutoff = datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(hours=FEED_WINDOW_HOURS)
        processed = 0
        for ch in channels:
            if processed >= MAX_VIDEOS_PER_SYNC:
                break
            feed = feedparser.parse(f"https://www.youtube.com/feeds/videos.xml?channel_id={ch.channel_id}")
            for entry in getattr(feed, 'entries', []) or []:
                if processed >= MAX_VIDEOS_PER_SYNC:
                    break
                video_id = getattr(entry, 'yt_videoid', '')
                published_dt = parse_entry_published(entry)
                if not published_dt or published_dt < cutoff:
                    continue
                if db.query(Video.id).filter(Video.video_id == video_id).first():
                    continue
                try:
                    if record_video(db, ch, entry):
                        processed += 1
                except Exception as e:
                    db.rollback()
                    logger.exception("Failed to process %s: %s", video_id, e)

        return {"processed": processed, "status": "success"}
    finally:
        IS_SYNCING = False
        _sync_lock.release()
        if close_db_on_exit:
            db.close()


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    try:
        from backend.database import init_db
    except ModuleNotFoundError:
        from database import init_db
    init_db()
    print(process_all_channels())
