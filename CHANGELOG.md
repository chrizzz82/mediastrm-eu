# Changelog

## [1.6.0.e] - 2026-12-08

### Added
- **European Region Tabs (`DACH`, `Arte`, `FR`, `IT`, `ES`, `PT`, `Nordics`, `International`):**
  - Separate region tabs in both Discover and Search to keep results fast and language-sorted.
  - Added direct public broadcaster integrations for Arte (6 languages: `en`, `de`, `fr`, `es`, `it`, `pl`), RTVE Play (Spain), and NRK TV (Norway).
  - Per-region verified YouTube distributor whitelists combined with the global piracy blacklist.
- **English Default UI + Persistent Language Switch (`EN` / `DE`):**
  - Interface defaults to English and persists user language selection in `/data/config.json`.
  - Added default region setting in System Settings.
- **Auto-Heal & Immediate Startup Sync:**
  - First subscription sync now runs 60 seconds after container startup instead of waiting for the full interval.
  - Expired `.strm` URLs are automatically checked against the broadcaster API and healed in place when a fresh stream URL is available.

---

## [1.6.0] - 2026-12-07

### Added
- **Legal Channel Whitelist (Zero Trust):**
  - Restricted external movie discovery strictly to verified, officially licensed distributors.
  - Hardcoded signature filtering to block unauthorized third-party uploads, pirate bot accounts, and warez domains.
- **Clean Movie Title Parser (`clean_movie_display_title`):**
  - Automated cleanup of promotional emojis and YouTube SEO clickbait strings.
  - Fallback parser extracting genuine movie titles from official distributor metadata descriptions.
- **Resolution Lock (720p–1080p Full-HD):**
  - Download pipeline enforces `bestvideo[height<=1080]+bestaudio/best[height<=1080]/best` with automated MP4 remuxing.
- **Genre Matrix Filter & Resizable Download Modal:**
  - Integrated quick-filter genre tags in Discover and vertically resizable download queue modal.
