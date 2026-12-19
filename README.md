# Mediathek-STRM (European Edition)

A self-hosted companion service that connects European public broadcasting archives (including ARD, ZDF, Arte, 3sat, KiKa, ORF, SRF, RTVE, RaiPlay, France.tv, NRK, SVT, Yle, RTP, VRT, and more), licensed free movie channels, and public-domain film archives directly into Jellyfin and Emby.

Content is added by default as lightweight **0-MB `.strm` pointer files** (direct playback from official CDNs without disk space consumption) or optionally as local **`.mp4` files** with clean Kodi/Jellyfin `.nfo` metadata and posters.

---

## Key Features

- **Zero-Storage Streaming (`.strm`):** Stream public broadcasting shows and movies directly from official broadcaster CDNs in native 720p/1080p without consuming disk storage.
- **Multi-Region European Support:** Browse and switch between regional public broadcasters across DACH, France, Italy, Spain, Portugal, Benelux, Nordics, and Eastern Europe.
- **Optional Local Archiving (`.mp4`):** Optional background queue with real-time progress, download speed, and ETA for personal local storage where permitted.
- **Public & Licensed Sources Only:** Built-in presets and whitelists focused on official public broadcasters, verified licensed distributors (e.g., Netzkino, Moviedome, CiNENET, Grjngo), and public-domain cultural archives (Archive.org). No DRM circumvention.
- **Discover & Genre Matrix:** Browse movies and series by source, channel, and genre (`Action`, `Sci-Fi`, `Crime`, `Horror`, `Western`, `Comedy`, `Drama`, `Documentaries`), with selectable target libraries (`Filme`, `Serien`, `Dokus`).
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
  mediastrm-eu:
    image: ghcr.io/chrizzz82/mediastrm-eu:latest
    container_name: mediastrm-eu
    restart: unless-stopped
    ports:
      - "8082:8082"
    environment:
      - BASE_URL=http://<YOUR_SERVER_IP>:8082
      - JELLYFIN_URL=http://<YOUR_SERVER_IP>:8096
      - JELLYFIN_API_KEY=<YOUR_JELLYFIN_API_KEY>
      - MEDIA_ROOT=/media
      - TZ=Europe/Berlin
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
| `TZ` | Container timezone. | `UTC` |

---

## Legal & Disclaimer

Mediathek-STRM is a self-hosted, non-commercial tool intended strictly for **private, personal use** within your own household.

- **Unencrypted, Publicly Accessible Sources Only:** The application only indexes and accesses unencrypted, publicly reachable media streams (such as public broadcasters via official broadcaster APIs and MediathekViewWeb, licensed free/AVOD channels, and public-domain archives).
- **No DRM or Geo-Block Circumvention:** Mediathek-STRM does **not** bypass Digital Rights Management (DRM such as Widevine), encryption, paywalls, or regional geo-restrictions. Because it runs self-hosted on your own hardware, you only access streams that are already available in your region.
- **`.strm` Streaming & Optional Private Copies:** Lightweight `.strm` files (zero local storage, no redistribution) are the default. If you choose to use the optional `.mp4` download feature, you are responsible for ensuring compliance with your local copyright laws (e.g., private copy exceptions where applicable) as well as the respective broadcaster's or platform's Terms of Service. Never redistribute or publicly host downloaded files.
- **Custom URLs (`yt-dlp`):** The custom URL input acts as a neutral tool without DRM circumvention. Users bear full responsibility for any third-party URLs they provide and for respecting applicable laws and platform terms.
- **No Legal Advice:** This notice is provided for informational purposes only and does not constitute legal advice. The software is provided as-is under the MIT License.
