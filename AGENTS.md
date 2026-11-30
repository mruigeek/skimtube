# AGENT.md — YouTube Summarizer Project Context

## Project Overview

A local-first Python script that monitors YouTube channels for new videos (last 24h), fetches their transcripts, and generates high-quality structured summaries using a local Ollama LLM (Gemma 3 4B).

## Architecture

```
backend/app.py        → FastAPI API (per-device feeds via channel_ids, admin endpoints behind X-Admin-Key)
backend/pipeline.py   → RSS → transcript → LLM (Gemini or Ollama) summarization pipeline
backend/database.py   → SQLAlchemy models; SQLite locally, Postgres via DATABASE_URL
backend/security.py   → YouTube-only input validation, rate limiting, admin auth
backend/tests/        → pytest suite
mobile/               → Flutter app; channels and bookmarks are stored on-device
```

## Data Flow

1. The app sends its followed channel IDs to `POST /api/sync` (or the daily GitHub Actions cron calls it with the admin key)
2. Fetch YouTube RSS feed (`feedparser`) → filter videos published in last 24h
3. Skip videos already in the database
4. Fetch transcript (`youtube-transcript-api`, then TranscriptAPI, then `yt-dlp` subtitles)
5. Send transcript + title to the LLM → short card summary + structured digest
6. Store in the database; purge rows older than 24h

## Known Issues (Pre-Fix State)

- **Vague summaries**: The LLM prompt was too generic — summaries read as paraphrased titles rather than distilled content
- **Hard truncation**: Transcripts >30k chars were cut off, losing content from the second half of the video
- **No structure enforcement**: The output format was loosely defined, causing the model to drift into filler text despite CRITICAL RULES
- **No density check**: Short transcripts and long transcripts were treated identically — no adaptive prompt
- **Channel-agnostic prompting**: A BBC news video and a tech/AI tutorial need different summarization styles

## Target Quality Bar

Summaries should feel like notes from an expert who watched the video, not a bot that skimmed the title. Specifically:

- Every bullet point must carry a concrete fact, name, number, or actionable idea from the actual transcript
- Zero filler: no "the video covers", "as mentioned", "in conclusion" style fluff
- Structure: short TL;DR → key points (rich bullets) → technical/actionable takeaways
- If the video is news: WHO / WHAT / WHERE / WHEN / WHY format
- If the video is tutorial/tech: steps, tools, commands, decisions explained
- If the video is opinion/analysis: the actual argument chain, not a restatement of the topic

## Key Files

| File | Purpose |
|------|---------|
| `backend/pipeline.py` | Summarization pipeline |
| `backend/app.py` | API |
| `backend/requirements.txt` | Python deps |

## Environment

- Python 3.8+
- Ollama running locally at `http://localhost:11434`
- Model: `gemma3:4b` (can be swapped via `OLLAMA_MODEL` constant)
- No external API keys required

## Improvement Goals (This Session)

1. **Redesign the summarization prompt** to force concrete, specific extraction from transcript text
2. **Fix transcript handling** — replace hard truncation with smarter chunking that preserves coverage across the full video
3. **Add channel-type awareness** — detect content type (news vs tech/AI vs general) and adapt the prompt accordingly
4. **Enforce strict output schema** in the prompt so the model cannot produce generic output
5. **Improve transcript cleaning** — ensure VTT deduplication is robust and produces coherent readable text before it hits the LLM
