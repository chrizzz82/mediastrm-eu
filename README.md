# Mediathek-STRM (European Edition — mediastrm-eu)

A self-hosted companion service that connects European public broadcasting archives, verified free movie channels, and public-domain film archives directly into Jellyfin and Emby.

Content is added either as **0-MB `.strm` pointer files** (direct playback from official CDNs without disk space consumption) or as **offline `.mp4` downloads** with Kodi/Jellyfin `.nfo` metadata and posters.

---

## Key Features

- **European Region Tabs:** Separate tabs in Discover and Search for `DACH (DE/AT/CH)`, `Arte (6 Languages)`, `France (FR)`, `Italy (IT)`, `Spain (ES)`, `Portugal (PT)`, `Nordics (NO/SE)`, and `International (EN)`.
- **Zero-Storage Streaming (`.strm`):** Stream public broadcasts directly from official CDNs in native 720p/1080p without consuming local disk space.
- **Offline MP4 Archiving:** Background download queue with real-time progress, transfer speed, and ETA.
- **Per-Region Legal Whitelists:** Each European region tab filters YouTube movie discovery strictly to verified, licensed distributors alongside a global piracy blocklist.
- **Startup Sync & Auto-Heal:** Runs an initial subscription sync 60 seconds after container boot and automatically replaces expired `.strm` URLs with fresh broadcaster links when available.
- **Bilingual UI (`EN` / `DE`):** Starts in English by default with a persistent language toggle stored in `/data/config.json`.
- **Clean Metadata & NFO Engine:** Strips YouTube SEO spam and clickbait from filenames, formats release years, and writes Kodi/Jellyfin-compliant `.nfo` files and posters.
- **Direct Play:** No forced server-side transcoding required on your media server.

---

## Installation via Docker Compose

```yaml
services:
  mediastrm-eu:
    image: ghcr.io/chrizzz82/mediastrm-eu:latest
    container_name: mediastrm-eu
    restart: unless-stopped
    ports:
      - "8083:8082"
    environment:
      - TZ=Europe/Berlin
    volumes:
      - /path/to/media:/media
      - ./data:/data
```

Once running, access the web interface at `http://<YOUR_SERVER_IP>:8083` (or `8082` if mapped directly).

---

## Legal & Compliance

Mediathek-STRM interacts exclusively with unencrypted, publicly accessible media streams:
- Public broadcasting content is indexed via open broadcaster APIs (MediathekViewWeb, Arte, RTVE, NRK).
- Licensed film distributors provide advertising-supported video on demand (AVOD) on YouTube.
- Public domain films are retrieved from the Internet Archive.
- **No DRM mechanisms (such as Widevine) are bypassed.**
