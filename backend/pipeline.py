from __future__ import annotations
import calendar
import datetime
import glob
import logging
import os
import re
import subprocess
import sys
import tempfile
import threading
import time

import feedparser
import requests
from dotenv import load_dotenv
from sqlalchemy.orm import Session

try:
    from backend.database import Video, Channel, SessionLocal, utcnow
    from backend.security import is_valid_video_id
except ModuleNotFoundError:
    from database import Video, Channel, SessionLocal, utcnow
    from security import is_valid_video_id

load_dotenv()

logger = logging.getLogger("skimtube.pipeline")

OLLAMA_API_URL = os.getenv('OLLAMA_API_URL', 'http://localhost:11434/api/generate')
OLLAMA_MODEL = os.getenv('OLLAMA_MODEL', 'gemma3:4b')
GEMINI_MODEL = os.getenv('GEMINI_MODEL', 'gemini-2.5-flash')

TRANSCRIPTAPI_BASE = 'https://transcriptapi.com/api/v2'
TRANSCRIPTAPI_KEY = os.getenv('TRANSCRIPTAPI_KEY', '')

FEED_WINDOW_HOURS = int(os.getenv('FEED_WINDOW_HOURS', '24'))
# Channels nobody has opened for this many days are skipped to save free-tier LLM quota.
CHANNEL_IDLE_DAYS = int(os.getenv('CHANNEL_IDLE_DAYS', '7'))
MAX_VIDEOS_PER_SYNC = int(os.getenv('MAX_VIDEOS_PER_SYNC', '40'))

_sync_lock = threading.Lock()
IS_SYNCING = False


def is_syncing() -> bool:
    return _sync_lock.locked()


def llm_provider() -> str:
    return 'gemini' if os.getenv('GEMINI_API_KEY') else 'ollama'


def ollama_base_url() -> str:
    return OLLAMA_API_URL.replace('/api/generate', '')


# ---------------------------------------------------------------------------
# Transcript Fetching & Cleaning
# ---------------------------------------------------------------------------

def get_transcript_from_transcriptapi(video_id: str) -> str | None:
    if not TRANSCRIPTAPI_KEY:
        return None

    url = f"{TRANSCRIPTAPI_BASE}/youtube/transcript"
    headers = {"Authorization": f"Bearer {TRANSCRIPTAPI_KEY}"}
    params = {
        "video_url": video_id,
        "format": "text",
        "include_timestamp": "false",
        "send_metadata": "false",
    }

    retryable = {408, 429, 503}
    for attempt in range(3):
        try:
            resp = requests.get(url, headers=headers, params=params, timeout=60)
            if resp.status_code == 200:
                data = resp.json()
                text = data.get("transcript", "")
                if isinstance(text, str) and text.strip():
                    return text.strip()
                return None

            if resp.status_code in retryable:
                time.sleep(int(resp.headers.get("Retry-After", 2 ** attempt)))
                continue

            return None
        except requests.exceptions.RequestException:
            if attempt < 2:
                time.sleep(2 ** attempt)

    return None


def merge_overlap(accumulated_words: list[str], next_line: str) -> None:
    next_clean = next_line.strip()
    words2 = next_clean.split()
    if not words2:
        return
        
    max_overlap = min(len(accumulated_words), len(words2))
    
    for i in range(max_overlap, 0, -1):
        match = True
        for idx in range(i):
            w1 = accumulated_words[-i + idx].lower().strip(".,?!;:-_\"'()[]{}")
            w2 = words2[idx].lower().strip(".,?!;:-_\"'()[]{}")
            if w1 != w2:
                match = False
                break
        if match:
            accumulated_words.extend(words2[i:])
            return
            
    accumulated_words.extend(words2)


def clean_vtt_text(vtt_content: str) -> str:
    raw_lines = []
    for line in vtt_content.splitlines():
        stripped = line.strip()
        if not stripped:
            continue
        if (stripped.startswith('WEBVTT') or stripped.startswith('Kind:') or
                stripped.startswith('Language:') or stripped.startswith('Style:') or
                '-->' in stripped or stripped.isdigit()):
            continue
        clean_line = re.sub(r'<[^>]+>', '', stripped).strip()
        if clean_line:
            raw_lines.append(clean_line)

    if not raw_lines:
        return ""

    accumulated_words = []
    for line in raw_lines:
        merge_overlap(accumulated_words, line)

    return ' '.join(accumulated_words)


def get_transcript_from_youtube_api(video_id: str) -> str | None:
    """Fetch transcript using youtube-transcript-api, iterating across all available languages."""
    try:
        from youtube_transcript_api import YouTubeTranscriptApi
        api = YouTubeTranscriptApi()
        
        # 1. Try iterating list of available transcripts (manual & auto-generated)
        try:
            tl = api.list(video_id)
            for t in tl:
                fetched = t.fetch()
                text = " ".join([item.text if hasattr(item, 'text') else item.get('text', '') for item in fetched])
                if text.strip():
                    return text.strip()
        except Exception:
            pass

        # 2. Direct fetch with explicit fallback language codes
        try:
            transcript_obj = api.fetch(video_id, languages=['en', 'ta', 'hi', 'te', 'es', 'fr', 'de', 'auto'])
            text = " ".join([item.text if hasattr(item, 'text') else item.get('text', '') for item in transcript_obj])
            if text.strip():
                return text.strip()
        except Exception:
            pass
            
    except Exception as e:
        logger.info("youtube_transcript_api failed for %s: %s", video_id, e)
    return None


def get_transcript_from_ytdlp_subtitles(video_id: str) -> str | None:
    if not is_valid_video_id(video_id):
        return None
    video_url = f"https://www.youtube.com/watch?v={video_id}"
    with tempfile.TemporaryDirectory(prefix="skimtube-subs-") as downloads_dir:
        command = [
            sys.executable, "-m", "yt_dlp",
            "--write-auto-subs", "--write-subs",
            "--sub-langs", "en.*,en,all,-live_chat",
            "--skip-download", "--sub-format", "vtt",
            "-o", os.path.join(downloads_dir, "%(id)s.%(ext)s"),
            "--", video_url,
        ]
        try:
            subprocess.run(command, stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=True, timeout=120)
        except (subprocess.CalledProcessError, subprocess.TimeoutExpired):
            pass

        vtt_files = sorted(glob.glob(os.path.join(downloads_dir, f"{video_id}*.vtt")))
        if not vtt_files:
            return None
        english = [f for f in vtt_files if ".en" in os.path.basename(f)]
        with open((english or vtt_files)[0], 'r', encoding='utf-8') as f:
            vtt_content = f.read()

    return clean_vtt_text(vtt_content) or None


def get_transcript_local_fallback(video_id: str) -> str | None:
    transcript = get_transcript_from_youtube_api(video_id)
    if transcript:
        return transcript
    return get_transcript_from_ytdlp_subtitles(video_id)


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
        "generationConfig": {"temperature": 0.2, "maxOutputTokens": 2048},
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


def generate_short_inshorts_summary(transcript: str, video_title: str, channel_name: str) -> str | None:
    """Generate a crisp paragraph for mobile card UI, adapting length for short source text."""
    transcript = ensure_english_transcript(transcript, video_title)
    t_len = len(transcript)
    if t_len > 25000:
        source_text = get_dense_takeaways_for_long_transcript(transcript, video_title)
    else:
        source_text = transcript

    # Adaptive length to avoid repeating info when source is small
    if len(source_text) < 1000:
        length_rule = "Write a short, clean paragraph between 40 and 70 words in English. Do NOT repeat the title or stretch the text. State only the facts available."
    else:
        length_rule = "Write EXACTLY ONE clean paragraph between 80 and 130 words long in English."

    prompt = f"""You are an expert news editor producing a byte-sized InShorts style summary for a mobile card app.
If the source text is in a non-English language, translate and write the summary in clear English.

Video Title: {video_title}
Channel: {channel_name}

INSHORTS SUMMARY RULES:
1. {length_rule}
2. Lead immediately with the primary headline/hook in the first sentence.
3. Follow with concrete facts, figures, tools, decisions, or quotes directly from the source text.
4. Do NOT use filler words like "The video discusses", "In this video", "The speaker explains". State facts directly.
5. End with a strong concluding sentence summarizing the overall takeaway.

Source Text:
{source_text}
"""
    result = call_ollama(prompt)
    if result:
        clean_result = re.sub(r'#+\s*', '', result).strip()
        clean_result = " ".join(clean_result.splitlines())
        return clean_result or None
    return None


def generate_full_digest(transcript: str, video_title: str, channel_name: str) -> str | None:
    transcript = ensure_english_transcript(transcript, video_title)
    content_type = detect_content_type(channel_name, video_title)
    
    if content_type == 'news':
        guidance = "Focus on direct facts: WHO, WHAT, WHERE, WHEN, WHY, and key numerical impacts."
    elif content_type == 'tech':
        guidance = "Focus on direct technical specs: TOOLS USED, STEPS, COMMANDS, ARCHITECTURE, and ADVANTAGES."
    else:
        guidance = "Focus on direct claims: CORE ARGUMENTS, CONCRETE METRICS, NUMBERS, and PRACTICAL TAKEAWAYS."

    t_len = len(transcript)
    
    if t_len < 1000:
        # Extremely short fallback description / transcript
        prompt = f"""You are an expert content analyst producing a highly structured, concise summary digest of a YouTube video.
If the text is in a non-English language, translate and write it entirely in clear English.

Video Title: {video_title}
Channel: {channel_name}
Category: {content_type}
Guidance: {guidance}

STRICT OUTPUT & STYLE RULES:
1. Output ONLY the markdown sections: `## TL;DR` and `## Key Takeaways`.
2. Do NOT include a "Detailed Breakdown" section (the source text is too short).
3. Do NOT repeat the title or stretch the text. State only the facts available in 1-2 bullet points.
4. ABSOLUTELY ZERO FILLER.

## TL;DR
[1 sentence high-level, punchy summary of the video]

## Key Takeaways
- [1–2 short, direct bullet points with concrete numbers, data, or facts]

Source Text:
{transcript}
"""
        return call_ollama(prompt)

    if t_len <= 6000:
        prompt = f"""You are an expert content analyst producing a highly structured, concise summary digest of a YouTube video transcript.
If the transcript is in a non-English language, translate and write the digest entirely in clear English.

Video Title: {video_title}
Channel: {channel_name}
Category: {content_type}
Guidance: {guidance}

STRICT OUTPUT & STYLE RULES:
1. Output ONLY the markdown sections: `## TL;DR`, `## Key Takeaways` and `## Detailed Breakdown`.
2. Keep the output short and concise. Do not stretch or repeat information.
3. ABSOLUTELY ZERO META-ATTRIBUTION OR FILLER WORDS. Never write phrases like "The speaker begins by", "The speaker states that", "The video discusses". State every fact directly.
   - BAD: "The speaker begins by stating that Bajaj Auto experienced a 42% increase in net profit."
   - GOOD: "Bajaj Auto experienced a 42% increase in net profit in recent financial results."
4. Every bullet in "Key Takeaways" MUST carry a concrete fact, name, number, metric, tool, or decision.
5. "Detailed Breakdown" must contain exactly 1-2 concise paragraphs of direct, objective analysis detailing the key topics discussed.

## TL;DR
[1-2 sentence high-level, punchy summary of the video]

## Key Takeaways
- [2–4 rich, direct bullet points with concrete numbers, data, or technical facts]

## Detailed Breakdown
[1–2 paragraphs of direct, objective analysis detailing the key topics discussed]

Transcript:
{transcript}
"""
        return call_ollama(prompt)

    elif t_len <= 25000:
        prompt = f"""You are an expert content analyst producing a highly structured summary digest of a YouTube video transcript.
If the transcript is in a non-English language, translate and write the digest entirely in clear English.

Video Title: {video_title}
Channel: {channel_name}
Category: {content_type}
Guidance: {guidance}

STRICT OUTPUT & STYLE RULES:
1. Output ONLY the markdown sections: `## TL;DR`, `## Key Takeaways` and `## Detailed Breakdown`.
2. ABSOLUTELY ZERO META-ATTRIBUTION OR FILLER WORDS. Never write phrases like "The speaker begins by", "The speaker states that", "The video discusses". State every fact directly.
   - BAD: "The speaker begins by stating that Bajaj Auto experienced a 42% increase in net profit."
   - GOOD: "Bajaj Auto experienced a 42% increase in net profit in recent financial results."
3. Every bullet in "Key Takeaways" MUST carry a concrete fact, name, number, metric, tool, or decision.
4. "Detailed Breakdown" must contain 3-5 structured paragraphs detailing the key topics and argument flow.

## TL;DR
[1-2 sentence high-level, punchy summary of the video]

## Key Takeaways
- [3–7 rich, direct bullet points with concrete numbers, data, or technical facts]

## Detailed Breakdown
[3–5 paragraphs of direct, objective analysis detailing the key topics discussed]

Transcript:
{transcript}
"""
        return call_ollama(prompt)

    else:
        dense_takeaways = get_dense_takeaways_for_long_transcript(transcript, video_title)
        prompt = f"""You are an expert content analyst producing a highly structured summary digest of a YouTube video.
Below are raw detailed takeaways extracted from different segments of the video transcript.
Compile these takeaways into the strict output schema below.

Video Title: {video_title}
Channel: {channel_name}
Category: {content_type}
Guidance: {guidance}

STRICT OUTPUT & STYLE RULES:
1. Output ONLY the markdown sections: `## TL;DR`, `## Key Takeaways` and `## Detailed Breakdown`.
2. ABSOLUTELY ZERO META-ATTRIBUTION OR FILLER WORDS. Never write phrases like "The speaker begins by", "The speaker states that", "The video discusses". State every fact directly.
   - BAD: "The speaker begins by stating that Bajaj Auto experienced a 42% increase in net profit."
   - GOOD: "Bajaj Auto experienced a 42% increase in net profit in recent financial results."
3. Every bullet in "Key Takeaways" MUST carry a concrete fact, name, number, metric, tool, or decision.
4. "Detailed Breakdown" must contain 3-5 structured paragraphs detailing the key topics and argument flow.

## TL;DR
[1-2 sentence high-level, punchy summary of the video]

## Key Takeaways
- [3–7 rich, direct bullet points with concrete numbers, data, or technical facts]

## Detailed Breakdown
[3–5 paragraphs of direct, objective analysis detailing the key topics discussed]

Raw Segment Takeaways:
{dense_takeaways}
"""
        return call_ollama(prompt)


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


def process_video(db: Session, ch: Channel, entry) -> bool:
    video_id = getattr(entry, 'yt_videoid', '')
    title = (getattr(entry, 'title', '') or '').strip()
    if not is_valid_video_id(video_id) or not title:
        return False

    published_dt = parse_entry_published(entry)
    if not published_dt:
        return False

    logger.info("Processing new video: %s (%s)", title, video_id)
    transcript_api = get_transcript_from_transcriptapi(video_id)
    transcript_local = None if transcript_api else get_transcript_local_fallback(video_id)
    main_transcript = transcript_api or transcript_local
    label = "TranscriptAPI" if transcript_api else ("Captions" if transcript_local else "Description")

    if not main_transcript:
        main_transcript = getattr(entry, 'summary', '') or ''
    if not main_transcript.strip():
        logger.info("Skipping %s: no transcript or description", video_id)
        return False

    short_summary = generate_short_inshorts_summary(main_transcript, title, ch.name)
    if not short_summary:
        # Leave the video unprocessed so the next sync retries it instead of storing an error string.
        logger.warning("Skipping %s: LLM did not return a summary", video_id)
        return False
    full_digest = generate_full_digest(main_transcript, title, ch.name)

    db.add(Video(
        video_id=video_id,
        channel_id=ch.channel_id,
        channel_name=ch.name,
        title=title[:500],
        published_at=published_dt.replace(tzinfo=None),
        thumbnail_url=f"https://i.ytimg.com/vi/{video_id}/hqdefault.jpg",
        short_summary=short_summary,
        summary_api=full_digest,
        summary_local=full_digest,
        label_api=label,
        label_local=label,
        content_type=detect_content_type(ch.name, title),
        processed_at=utcnow(),
    ))
    db.commit()
    return True


def process_all_channels(db: Session | None = None, channel_ids: list[str] | None = None) -> dict:
    """Sync recent videos for the given channels (or every recently-requested channel)."""
    global IS_SYNCING
    if not _sync_lock.acquire(blocking=False):
        return {"processed": 0, "status": "already_syncing"}
    IS_SYNCING = True
    close_db_on_exit = db is None
    db = db or SessionLocal()

    try:
        if not llm_available():
            logger.error("No LLM available: set GEMINI_API_KEY or run Ollama at %s", ollama_base_url())
            return {"processed": 0, "status": "llm_offline"}

        cleanup_old_summaries(db)

        query = db.query(Channel)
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
                    if process_video(db, ch, entry):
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
