# SkimTube Privacy Policy

_Last updated: 30 November 2026_

SkimTube shows AI-written summaries of recent videos from YouTube channels you choose. It has no accounts, ads, analytics or tracking SDKs.

## Data stored on your device

- The list of channels you follow.
- Your bookmarks (a copy of each bookmarked summary, so it stays available offline).
- The server address the app connects to.

This data stays on your device and is deleted when you uninstall the app or clear its data.

## Data sent to the SkimTube server

- **Channel references** you add (an @handle, youtube.com link or channel ID), so the server can resolve them to a public channel ID.
- **The channel IDs you follow**, when the app loads your feed or starts a sync.
- **Caption text of public videos**, when your device summarizes a new video. The app downloads the video's public captions from YouTube and sends only that text. The server uses it once to write the summary and does not store it.
- **Your IP address**, as with any internet request. It is used in memory for rate limiting and may appear in the hosting provider's short-lived request logs. It is not linked to any profile.

The server stores public channel IDs and names, and summaries of public videos. Summaries are deleted after 24 hours. It does not store which device follows which channel.

## Third parties

- **YouTube** — the server reads public RSS feeds (and the YouTube Data API or a public channel page to resolve a handle). The app downloads public captions for videos in your feed, loads thumbnails from YouTube's image servers and opens videos in the YouTube app or browser. YouTube's own privacy policy applies to those requests.
- **Google Gemini** (when configured) — caption or description text is sent to generate summaries. No user data is included.
- **Text-to-speech** — read-aloud uses your device's built-in speech engine.

## Children

SkimTube is not directed at children under 13 and does not knowingly collect their data.

## Contact

Questions or creator removal requests: email the address shown under Settings → About & legal, or open an issue at https://github.com/mruigeek/skimtube/issues.
