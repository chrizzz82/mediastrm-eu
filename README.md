# Mediathek-STRM

A self-hosted companion service that connects European public broadcasting archives (ARD, ZDF, Arte, 3sat, KiKa, ORF, SRF), licensed free movie channels, and public-domain film archives directly into Jellyfin and Emby.

Content is added either as lightweight **0-MB `.strm` pointer files** (direct playback from official CDNs without disk space consumption) or as **offline `.mp4` downloads** with clean Kodi/Jellyfin `.nfo` metadata and posters.

---

## Key Features

- **Zero-Storage Streaming (`.strm`):** Stream public broadcasting shows and movies directly from official broadcaster CDNs in native 720p/1080p without consuming disk storage.
- **Offline MP4 Archiving:** Background queue with real-time progress, download speed, and ETA for permanent local storage.
- **Strictly Legal Sources:** Built-in whitelist restricted exclusively to official public broadcasters (DACH), verified licensed distributors (Netzkino, Moviedome, CiNENET, Grjngo), and public-domain cultural archives (Archive.org). Zero warez, zero illegal re-uploads, zero DRM circumvention.
- **Discover & Genre Matrix:** Browse movies and series by source, channel, and genre (`Action`, `Sci-Fi`, `Crime`, `Horror`, `Western`, `Comedy`, `Drama`, `Documentaries`).
- **Clean Metadata & NFO Engine:** Removes YouTube SEO spam and clickbait from filenames, formats release years, and writes standard Kodi/Jellyfin-compliant `.nfo` files and posters.
- **Automated Series Management:** Automatic season parsing (`Season 01`, `Season 02`) and chronological yearly archiving (`Season YYYY / S{YYYY}E{MMDD}`) for daily broadcasts and news.
- **Background Synchronization:** Automatically fetches new episodes for subscribed shows and purges dead or expired broadcaster streams.
- **Direct Play:** No forced server-side transcoding required on your media server.

---

## Directory Structure

Mediathek-STRM organizes imported media into standardized directories matching Jellyfin library types:

```text
/media/
├── Filme/              # Feature films (Movies library)
│   └── Movie Title (Year)/
│       ├── Movie Title (Year).strm (or .mp4)
│       ├── Movie Title (Year).nfo
│       └── poster.jpg
├── Serien/             # Series & TV shows (Shows library)
│   └── Show Title/
│       ├── Season 01/
│       │   ├── S01E01 - Title.strm
│       │   └── S01E01 - Title.nfo
│       └── poster.jpg
├── Krimis/             # Crime franchises (Tatort, Polizeiruf 110)
├── Dokus/              # Documentaries & nature series (Terra X, etc.)
├── Nachrichten/        # Daily news (Tagesschau, heute journal)
└── Regional/           # Regional third-programme magazines
```

---

## Installation via Docker Compose

```yaml
services:
  mediathek-strm:
    image: ghcr.io/chrizzz82/mediathek-strm:latest
    container_name: mediathek-strm
    restart: unless-stopped
    ports:
      - "8082:8082"
    environment:
      - BASE_URL=http://<YOUR_SERVER_IP>:8082
      - JELLYFIN_URL=http://<YOUR_SERVER_IP>:8096
      - JELLYFIN_API_KEY=<YOUR_JELLYFIN_API_KEY>
      - MEDIA_ROOT=/media
    volumes:
      - /path/to/media:/media
      - ./data:/data
```

Once running, access the web interface at `http://<YOUR_SERVER_IP>:8082`.

---

## Configuration

| Environment Variable | Description | Default |
| :--- | :--- | :--- |
| `BASE_URL` | Accessible URL/IP of the Mediathek-STRM container (used for proxy endpoints). | `http://localhost:8082` |
| `JELLYFIN_URL` | URL of your Jellyfin instance (for automated library refreshes). | Optional |
| `JELLYFIN_API_KEY` | Jellyfin API token with library management permissions. | Optional |
| `MEDIA_ROOT` | Target folder inside the container where media folders are created. | `/media` |

---

## Legal & Compliance

Mediathek-STRM interacts exclusively with unencrypted, publicly accessible media streams:
- Public broadcasting content is indexed via the open MediathekViewWeb API.
- Licensed film distributors provide advertising-supported video on demand (AVOD) directly on YouTube.
- Public domain films are retrieved from the Internet Archive.
- **No DRM mechanisms (such as Widevine) are bypassed.** All downloads fall within personal private copying exceptions where permitted by regional law.
