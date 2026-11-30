# AGENT.md — YouTube Summarizer Project Context

## Project Overview

SkimTube turns new YouTube uploads (last 24h) into short "Inshorts-style" cards plus a full digest.
A FastAPI backend fetches RSS + transcripts and summarizes with Gemini or a local Ollama model;
a Flutter app (Android/web) shows a per-device feed.

## Architecture

```
backend/app.py        → FastAPI API: channels, device-scoped feed, sync, admin endpoints, CORS/security headers
backend/pipeline.py   → RSS → transcript (youtube-transcript-api / yt-dlp / TranscriptAPI) → LLM summaries
backend/database.py   → SQLAlchemy models; SQLite locally, DATABASE_URL (Postgres/Supabase) in production
backend/security.py   → YouTube-only input normalization (SSRF guard), rate limiting, admin key check
backend/tests/        → pytest suite
mobile/               → Flutter app; channels and bookmarks are stored on the device
.github/workflows/    → CI (pytest, flutter analyze/test) and the daily admin sync cron
```

## Key Rules

- Feeds are per device: the app sends its channel IDs and the server returns only those videos.
- Admin endpoints require `X-Admin-Key` matching `ADMIN_API_KEY` (503 when unset).
- Only `youtube.com` channel inputs are fetched; never fetch arbitrary user URLs.
- Never put API keys in URLs or logs (Gemini uses the `x-goog-api-key` header).
- See `README.md` for environment variables and deployment.

## Testing

- Backend: `pip install -r backend/requirements-dev.txt && pytest backend/tests`
- Mobile: `cd mobile && flutter analyze && flutter test`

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
