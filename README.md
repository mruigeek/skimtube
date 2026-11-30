# SkimTube

Byte-sized AI summaries of the latest videos from the YouTube channels you follow.

- **`backend/`** — FastAPI service. Reads public YouTube RSS feeds, fetches transcripts, and writes a short card summary plus a structured "deep digest" with Gemini or a local Ollama model.
- **`mobile/`** — Flutter app (Android, iOS, web). Swipeable card feed, full digests, read-aloud, sharing and on-device bookmarks.

## How it works

1. The app stores the channels you follow **on your device**. Adding a channel sends the @handle/URL/ID to the server, which resolves it to a channel ID (only `youtube.com` URLs are accepted).
2. The app asks the server for videos from *its own* channel IDs (`GET /api/videos?channel_ids=…`). There are no accounts; devices never see each other's feeds.
3. A sync (`POST /api/sync`) fetches videos from the last 24 hours, gets transcripts, and summarizes them. Summaries older than 24 hours are purged; bookmarks are full copies kept on the device.

## Backend

```bash
python -m venv .venv && source .venv/bin/activate
pip install -r backend/requirements.txt -r backend/requirements-dev.txt
cp .env.example .env   # then edit
uvicorn backend.app:app --reload
python -m pytest backend/tests -q
```

With no `DATABASE_URL` the backend uses SQLite at `backend/summarizer.db`. With no `GEMINI_API_KEY` it uses Ollama (`ollama pull gemma3:4b`).

### Environment variables

| Variable | Default | Purpose |
|---|---|---|
| `DATABASE_URL` | SQLite file | Postgres URL for durable hosting (e.g. Supabase free tier). |
| `ADMIN_API_KEY` | unset (admin API disabled) | Required in the `X-Admin-Key` header for admin endpoints. |
| `GEMINI_API_KEY` / `GEMINI_MODEL` | unset / `gemini-2.5-flash` | Use Gemini for summaries. |
| `OLLAMA_API_URL` / `OLLAMA_MODEL` | localhost / `gemma3:4b` | Local LLM fallback. |
| `TRANSCRIPTAPI_KEY` | unset | Optional transcript fallback. |
| `ALLOWED_ORIGINS` | `*` | Comma-separated CORS origins. |
| `TRUST_PROXY` | `true` | Use the last `X-Forwarded-For` hop as client IP. Set `false` when not behind a proxy. |
| `CLIENT_IP_HEADER` | unset | Proxy-set header to trust instead (e.g. `cf-connecting-ip`). |
| `ENABLE_SCHEDULER` | `true` | In-process daily sync. Set `false` on hosts that sleep. |
| `MAX_VIDEOS_PER_SYNC` | `40` | Caps videos summarized per sync (each uses ~2 LLM calls, more for long transcripts). |
| `CHANNEL_IDLE_DAYS` | `7` | Daily sync skips channels no device has requested for this long. |
| `RATE_LIMIT_CHANNEL_ADDS` / `RATE_LIMIT_SYNCS` / `RATE_LIMIT_SYNCS_GLOBAL` | `20` / `6` / `30` per hour | Abuse and quota protection. |

### API

| Endpoint | Access | Notes |
|---|---|---|
| `GET /api/health` | public | Status and LLM provider. |
| `GET /api/videos?channel_ids=UC…,UC…` | public | Max 50 IDs. Optional `category`, `search`, `limit`, `offset`. |
| `GET /api/videos/{video_id}` | public | Full digest. |
| `POST /api/channels` `{"channel_id": "@handle"}` | public, rate limited | Resolves and registers a channel. |
| `POST /api/sync` `{"channel_ids": [...]}` | public, rate limited | Syncs the given registered channels. |
| `GET /api/sync/status` | public | |
| `POST /api/sync` (no body) | admin | Syncs every recently requested channel. |
| `GET /api/channels`, `DELETE /api/channels/{id}`, `GET/POST /api/schedule` | admin | |

### Deploying on free tiers

1. **Database:** create a free Supabase project and copy the Postgres connection string (Session pooler) into `DATABASE_URL`. Render's free disk is wiped on every restart, so SQLite there loses all data.
2. **Render web service:** build `pip install -r requirements.txt`, start `uvicorn backend.app:app --host 0.0.0.0 --port $PORT`. Set `DATABASE_URL`, `ADMIN_API_KEY`, `GEMINI_API_KEY`, and `ENABLE_SCHEDULER=false`.
3. **Daily sync:** add repository secrets `SKIMTUBE_API_URL` and `ADMIN_API_KEY`. `.github/workflows/daily-sync.yml` wakes the API and runs the sync at 08:00 IST.

## Mobile app

```bash
cd mobile
flutter pub get
flutter run --dart-define=API_BASE_URL=http://10.0.2.2:8000   # Android emulator → local backend
flutter analyze && flutter test
```

Without `API_BASE_URL` the app uses `https://skimtube.onrender.com`.

## CI

`.github/workflows/ci.yml` runs backend pytest, `flutter analyze` and `flutter test` on every PR.

## Privacy

See [PRIVACY_POLICY.md](PRIVACY_POLICY.md).
