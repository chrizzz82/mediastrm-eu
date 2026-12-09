import urllib.parse
import os
import base64
import re
import json
import time
import html
import shutil
import threading
import subprocess
from datetime import datetime
from pathlib import Path
from typing import Dict, List, Optional
from xml.sax.saxutils import escape as xml_escape

import requests
from fastapi import FastAPI, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse

APP_VERSION = "1.7.2.e"

app = FastAPI(title=f"Mediathek-STRM v{APP_VERSION}")

DATA_DIR = Path("/data")
DATA_DIR.mkdir(parents=True, exist_ok=True)
CONFIG_FILE = DATA_DIR / "config.json"
STATE_FILE = DATA_DIR / "state.json"

MVW_API_URL = "https://mediathekviewweb.de/api/query"
USER_AGENT = f"Mediathek-STRM/{APP_VERSION} (Jellyfin Companion; European Edition)"

state_lock = threading.Lock()
stream_cache: Dict[str, dict] = {}
cancel_requested = threading.Event()

from concurrent.futures import ThreadPoolExecutor

download_executor = ThreadPoolExecutor(max_workers=3, thread_name_prefix="dl-worker")
active_downloads = {} # entry_id -> dict(title, percent, mb_done, mb_total, status)
downloads_lock = threading.Lock()

def get_downloads_status():
    with downloads_lock:
        return list(active_downloads.values())


active_procs = []
procs_lock = threading.Lock()

progress_state = {
    "active": False,
    "percent": 0,
    "current": "",
    "done": 0,
    "total": 0,
    "last_msg": ""
}

CATALOG_PRESETS = {
    "nachrichten": {
        "title": "Nachrichten & Aktuelles",
        "category": "Nachrichten",
        "is_movie": False,
        "shows": [
            {"title": "Tagesschau", "channel": "ARD"},
            {"title": "Tagesthemen", "channel": "ARD"},
            {"title": "heute", "channel": "ZDF"},
            {"title": "heute journal", "channel": "ZDF"},
            {"title": "heute Xpress", "channel": "ZDF"},
            {"title": "Bericht aus Berlin", "channel": "ARD"},
            {"title": "Berlin direkt", "channel": "ZDF"},
            {"title": "ZDF spezial", "channel": "ZDF"},
            {"title": "Brennpunkt", "channel": "ARD"}
        ]
    },
    "regional": {
        "title": "Regional- & Lokalnachrichten (Dritte)",
        "category": "Regional",
        "is_movie": False,
        "shows": [
            {"title": "Lokalzeit aus Köln", "channel": "WDR"},
            {"title": "Lokalzeit Ruhr", "channel": "WDR"},
            {"title": "Lokalzeit Münsterland", "channel": "WDR"},
            {"title": "Lokalzeit aus Düsseldorf", "channel": "WDR"},
            {"title": "Lokalzeit Bergisches Land", "channel": "WDR"},
            {"title": "Hamburg Journal", "channel": "NDR"},
            {"title": "Hallo Niedersachsen", "channel": "NDR"},
            {"title": "Schleswig-Holstein Magazin", "channel": "NDR"},
            {"title": "Abendschau", "channel": "BR"},
            {"title": "Sachsenspiegel", "channel": "MDR"},
            {"title": "Landesschau", "channel": "SWR"},
            {"title": "Abendschau", "channel": "rbb"},
            {"title": "hessenschau", "channel": "hr"}
        ]
    },
    "krimi": {
        "title": "Krimi & Spannung",
        "category": "Krimis",
        "is_movie": False,
        "shows": [
            {"title": "Tatort", "channel": "ARD"},
            {"title": "Polizeiruf 110", "channel": "ARD"},
            {"title": "Nord bei Nordwest", "channel": "ARD"},
            {"title": "Der Staatsanwalt", "channel": "ZDF"},
            {"title": "Ein Fall für zwei", "channel": "ZDF"},
            {"title": "Der Tatortreiniger", "channel": "NDR"}
        ]
    },
    "filme": {
        "title": "Spielfilme & Kino",
        "category": "Filme",
        "is_movie": True,
        "shows": [
            {"title": "Filme im Ersten", "channel": "ARD"},
            {"title": "Der Fernsehfilm der Woche", "channel": "ZDF"},
            {"title": "Arte Kino", "channel": "ARTE.DE"},
            {"title": "Spielfilm", "channel": "3sat"}
        ]
    },
    "serien_drama": {
        "title": "Serien & Familiendramen",
        "category": "Serien",
        "is_movie": False,
        "shows": [
            {"title": "Babylon Berlin", "channel": "ARD"},
            {"title": "Charité", "channel": "ARD"},
            {"title": "Der Bergdoktor", "channel": "ZDF"},
            {"title": "Die Bergretter", "channel": "ZDF"},
            {"title": "Mord mit Aussicht", "channel": "ARD"},
            {"title": "Hubert ohne Staller", "channel": "ARD"},
            {"title": "WaPo Bodensee", "channel": "ARD"}
        ]
    },
    "nordic_intl": {
        "title": "Internationale Serien & Nordic Noir",
        "category": "Serien",
        "is_movie": False,
        "shows": [
            {"title": "Inspector Barnaby", "channel": "ZDF"},
            {"title": "Kommissar Bäckström", "channel": "ARD"},
            {"title": "Death in Paradise", "channel": "ZDFneo"},
            {"title": "Broadchurch", "channel": "ZDF"},
            {"title": "Real Humans", "channel": "ARTE.DE"}
        ]
    },
    "talk": {
        "title": "Talkshows & Politischer Diskurs",
        "category": "Talk & Satire",
        "is_movie": False,
        "shows": [
            {"title": "Markus Lanz", "channel": "ZDF"},
            {"title": "maischberger", "channel": "ARD"},
            {"title": "Caren Miosga", "channel": "ARD"},
            {"title": "hart aber fair", "channel": "ARD"},
            {"title": "Maybrit Illner", "channel": "ZDF"},
            {"title": "Presseclub", "channel": "ARD"},
            {"title": "NDR Talk Show", "channel": "NDR"},
            {"title": "Kölner Treff", "channel": "WDR"}
        ]
    },
    "satire": {
        "title": "Satire & Comedy",
        "category": "Talk & Satire",
        "is_movie": False,
        "shows": [
            {"title": "heute-show", "channel": "ZDF"},
            {"title": "ZDF Magazin Royale", "channel": "ZDF"},
            {"title": "Die Anstalt", "channel": "ZDF"},
            {"title": "extra 3", "channel": "NDR"},
            {"title": "Nuhr im Ersten", "channel": "ARD"},
            {"title": "Kroymann", "channel": "ARD"}
        ]
    },
    "kabarett": {
        "title": "Kabarett & Kleinkunst",
        "category": "Talk & Satire",
        "is_movie": False,
        "shows": [
            {"title": "Mitternachtsspitzen", "channel": "WDR"},
            {"title": "Schlachthof", "channel": "BR"},
            {"title": "SchleichFernsehen", "channel": "BR"},
            {"title": "Pufpaffs Happy Hour", "channel": "3sat"},
            {"title": "Vereinsheim Schwabing", "channel": "BR"}
        ]
    },
    "doku": {
        "title": "Dokus & Natur",
        "category": "Dokus & Wissen",
        "is_movie": False,
        "shows": [
            {"title": "Terra X", "channel": "ZDF"},
            {"title": "Feuer & Flamme", "channel": "WDR"},
            {"title": "Leschs Kosmos", "channel": "ZDF"},
            {"title": "Planet Erde", "channel": ""},
            {"title": "Erlebnis Erde", "channel": "ARD"},
            {"title": "Abenteuer Erde", "channel": "WDR"}
        ]
    },
    "geschichte": {
        "title": "Geschichte & Zeitgeschehen",
        "category": "Dokus & Wissen",
        "is_movie": False,
        "shows": [
            {"title": "ZDF History", "channel": "ZDF"},
            {"title": "Terra X History", "channel": "ZDF"},
            {"title": "Damals in der DDR", "channel": "MDR"},
            {"title": "Geheimnisse der Geschichte", "channel": "ARTE.DE"},
            {"title": "Die großen Kriminalfälle", "channel": "ARD"}
        ]
    },
    "true_crime": {
        "title": "True Crime & Kriminalistik",
        "category": "Dokus & Wissen",
        "is_movie": False,
        "shows": [
            {"title": "Verbrechen von nebenan", "channel": "ZDF"},
            {"title": "Morddeutschland", "channel": "NDR"},
            {"title": "Täter Opfer Polizei", "channel": "rbb"},
            {"title": "Ermittler!", "channel": "ZDF"},
            {"title": "Anwälte der Toten", "channel": "ZDFinfo"}
        ]
    },
    "wissen": {
        "title": "Wissenschaft & Technik",
        "category": "Dokus & Wissen",
        "is_movie": False,
        "shows": [
            {"title": "Quarks", "channel": "WDR"},
            {"title": "42 - Die Antwort auf fast alles", "channel": "ARTE.DE"},
            {"title": "Xenius", "channel": "ARTE.DE"},
            {"title": "Scobel", "channel": "3sat"},
            {"title": "nano", "channel": "3sat"}
        ]
    },
    "reportage": {
        "title": "Reportagen & Investigativ",
        "category": "Reportagen",
        "is_movie": False,
        "shows": [
            {"title": "STRG_F", "channel": "NDR"},
            {"title": "Y-Kollektiv", "channel": "Radio Bremen"},
            {"title": "Panorama", "channel": "NDR"},
            {"title": "Monitor", "channel": "WDR"},
            {"title": "Die Story im Ersten", "channel": "ARD"},
            {"title": "frontal", "channel": "ZDF"}
        ]
    },
    "magazine": {
        "title": "Magazine & Verbraucher",
        "category": "Magazine",
        "is_movie": False,
        "shows": [
            {"title": "Marktcheck", "channel": "SWR"},
            {"title": "Servicezeit", "channel": "WDR"},
            {"title": "WISO", "channel": "ZDF"},
            {"title": "Markt", "channel": "NDR"},
            {"title": "Super.Markt", "channel": "rbb"},
            {"title": "Plusminus", "channel": "ARD"},
            {"title": "c't magazin", "channel": "hr"}
        ]
    },
    "kochen": {
        "title": "Kochen & Genuss",
        "category": "Kochen & Genuss",
        "is_movie": False,
        "shows": [
            {"title": "Die Küchenschlacht", "channel": "ZDF"},
            {"title": "Besseresser", "channel": "ZDF"},
            {"title": "Polettos Kochschule", "channel": "NDR"},
            {"title": "Schmeckt. Perfekt.", "channel": "ZDF"},
            {"title": "Lecker aufs Land", "channel": "SWR"},
            {"title": "Der Vorkoster", "channel": "WDR"}
        ]
    },
    "gesundheit": {
        "title": "Gesundheit & Medizin",
        "category": "Gesundheit",
        "is_movie": False,
        "shows": [
            {"title": "Die Ernährungs-Docs", "channel": "NDR"},
            {"title": "Hauptsache gesund", "channel": "MDR"},
            {"title": "Visite", "channel": "NDR"},
            {"title": "Praxis Dr. Weiss", "channel": "SWR"},
            {"title": "Rundum gesund", "channel": "SWR"}
        ]
    },
    "reise": {
        "title": "Reise & Heimat",
        "category": "Reise & Heimat",
        "is_movie": False,
        "shows": [
            {"title": "Wunderschön!", "channel": "WDR"},
            {"title": "Eisenbahn-Romantik", "channel": "SWR"},
            {"title": "Landfrauenküche", "channel": "BR"},
            {"title": "Grenzenlos", "channel": ""},
            {"title": "Verrückt nach Meer", "channel": "ARD"}
        ]
    },
    "kultur": {
        "title": "Kultur, Literatur & Kunst",
        "category": "Kultur",
        "is_movie": False,
        "shows": [
            {"title": "Tracks", "channel": "ARTE.DE"},
            {"title": "Druckfrisch", "channel": "ARD"},
            {"title": "ttt - titel thesen temperamente", "channel": "ARD"},
            {"title": "Kulturzeit", "channel": "3sat"},
            {"title": "Capriccio", "channel": "BR"}
        ]
    },
    "musik": {
        "title": "Musik, Konzerte & Rockpalast",
        "category": "Kultur",
        "is_movie": False,
        "shows": [
            {"title": "Arte Concert", "channel": "ARTE.DE"},
            {"title": "Rockpalast", "channel": "WDR"},
            {"title": "Berlin Live", "channel": "ARTE.DE"},
            {"title": "Wacken Open Air", "channel": "3sat"}
        ]
    },
    "alpen": {
        "title": "Alpen-Kultur (ORF & SRF)",
        "category": "Reise & Heimat",
        "is_movie": False,
        "shows": [
            {"title": "Universum", "channel": "ORF"},
            {"title": "Bergwelten", "channel": ""},
            {"title": "Landkrimi", "channel": "ORF"},
            {"title": "Tatort Schweiz", "channel": "SRF"}
        ]
    },
    "kinder": {
        "title": "Kinder & Familie",
        "category": "Kinder",
        "is_movie": False,
        "shows": [
            {"title": "Die Sendung mit der Maus", "channel": "WDR"},
            {"title": "Löwenzahn", "channel": "ZDF"},
            {"title": "Die Pfefferkörner", "channel": "NDR"},
            {"title": "Checker Tobi", "channel": "BR"},
            {"title": "Wissen macht Ah!", "channel": "WDR"},
            {"title": "logo!", "channel": "ZDF"}
        ]
    },
    "sport": {
        "title": "Sport & Highlights",
        "category": "Sport",
        "is_movie": False,
        "shows": [
            {"title": "Sportschau", "channel": "ARD"},
            {"title": "das aktuelle sportstudio", "channel": "ZDF"},
            {"title": "Sport Inside", "channel": "WDR"},
            {"title": "Blickpunkt Sport", "channel": "BR"},
            {"title": "Sportclub", "channel": "NDR"}
        ]
    }
}
DEFAULT_CONFIG = {
    "media_root": os.environ.get("MEDIA_ROOT") or ("/mediathek" if Path("/mediathek").exists() else "/media"),
    "base_url": os.environ.get("BASE_URL", "http://localhost:8082"),
    "jellyfin_url": os.environ.get("JELLYFIN_URL", "http://localhost:8096"),
    "jellyfin_api_key": os.environ.get("JELLYFIN_API_KEY", ""),
    "plex_url": os.environ.get("PLEX_URL", "http://localhost:32400"),
    "plex_token": os.environ.get("PLEX_TOKEN", ""),
    "export_root": os.environ.get("EXPORT_ROOT", ""),
    "default_mode": "strm",
    "catalog_mode": "strm",
    "use_proxy_in_strm": False,
    "ui_language": "en",
    "default_region": "dach",
    "auto_cleanup_expired": True,
    "auto_heal_streams": True,
    "sync_interval_hours": 6,
    "catalog_enabled": False,
    "catalog_active_presets": [],
    "catalog_custom_shows": [],
    "catalog_max_episodes_per_show": 10,
    "catalog_auto_sync": False
}


# I18N & Region definitions for Mediathek-STRM

I18N = {
    "en": {
        "nav_catalog": "Public TV Catalog",
        "nav_discover": "Discover & Movies",
        "nav_search": "Search",
        "nav_library": "Library",
        "nav_settings": "Settings",
        "edition_badge": f"European Edition (v{APP_VERSION})",
        "processing": "Processing...",
        "cancel": "Cancel",
        "close_title": "Close (stays closed)",
        "queue_label": "Download queue:",
        "clear_list": "Clear list",
        "cat_header": "Public TV Catalog",
        "cat_desc": "Default public broadcasters and presets for the selected region.",
        "cat_sync_now": "Sync Catalog Now",
        "enabled": "Enabled",
        "periodic_sync": "Periodic background sync",
        "import_mode": "Import mode:",
        "max_eps": "Max episodes per show:",
        "save": "Save",
        "save_selection": "Save selection",
        "disc_title": "Discover & Film Channels",
        "disc_desc": "Browse public broadcasting archives, verified free movie channels, and public-domain classics by region.",
        "src_oerr": "Public Broadcasters",
        "src_youtube": "Free Movie Channels (YouTube)",
        "src_archive": "Archive.org (Classics)",
        "region_label": "Region:",
        "channel_label": "Channel:",
        "genre_label": "Genre:",
        "all_channels": "All Channels",
        "feel_free": "Feel Free",
        "all_genres": "All Genres",
        "genre_action": "Action & Thriller",
        "genre_scifi": "Sci-Fi & Fantasy",
        "genre_krimi": "Crime",
        "genre_horror": "Horror & Mystery",
        "genre_western": "Western",
        "genre_comedy": "Comedy",
        "genre_drama": "Drama & Arthouse",
        "genre_doku": "Documentaries",
        "genre_kinder": "Kids",
        "disc_search_ph": "Search within this region & source (e.g. Western, Crime, Documentary)...",
        "browse_btn": "Browse",
        "reset_filter": "Reset filter",
        "results_count": "results",
        "strm_mp4_legend": "STRM = 0 MB stream | MP4 = Local download",
        "no_results_disc": "No entries found for this selection. Try another region, genre, or search term.",
        "dl_movie_mp4": "Download Movie (MP4)",
        "dl_strm_title": "Create 0 MB STRM pointer for Jellyfin",
        "dl_mp4_title": "Download as local MP4 file",
        "search_header": "European Broadcaster Search",
        "search_desc": "Select a country tab and search public broadcasting archives for shows, movies, and documentaries.",
        "search_ph": "Title, topic, or keyword...",
        "search_btn": "Search",
        "recent_searches": "Recent searches:",
        "clear_history": "Clear history",
        "no_hits": "No results found.",
        "lib_overview": "Media Overview",
        "lib_shows_label": "Shows/Movies",
        "cleanup_dead": "Clean & Heal Links",
        "cleanup_dead_title": "Checks STRM streams, auto-heals expired URLs if available, and removes dead entries",
        "cleanup_dups": "Clean Duplicates",
        "cleanup_dups_title": "Removes duplicate episodes, legacy filenames, and orphaned files",
        "active_subs": "Active Subscriptions",
        "cleanup_inactive_subs": "Clean Inactive Subs",
        "cancel_all_subs": "Cancel All",
        "cancel_all_confirm": "Cancel ALL active subscriptions?",
        "no_active_subs": "No active subscriptions.",
        "paused_subs": "Paused Subscriptions",
        "paused_subs_desc": "Paused shows. Existing files remain on disk.",
        "no_paused_subs": "No paused subscriptions.",
        "all_media_folders": "All Media Folders",
        "format_label": "Format:",
        "filter_all": "All",
        "filter_strm": "STRM only",
        "filter_mp4": "MP4 only",
        "cat_filter_label": "Category:",
        "cat_movies": "Movies",
        "cat_oerr": "Broadcaster Shows",
        "cat_yt": "YouTube",
        "cat_arch": "Archive.org",
        "cat_subs": "Subscribed",
        "select_all_visible": "Select all visible",
        "delete_selected": "Delete selected",
        "no_media_yet": "No media imported yet. Start in Discover or Search.",
        "selected_folders_suffix": "media folders selected",
        "set_header": "System Settings & Media Server Integration",
        "set_media_root": "Media Root Path (/media):",
        "set_base_url": "Base URL (for proxy/streaming):",
        "set_lang": "Interface Language:",
        "set_default_region": "Default Region Tab:",
        "set_mode_strm": "STRM (0 MB Stream - ideal for Jellyfin/Kodi/Emby)",
        "set_mode_mp4": "MP4 Download (Offline - ideal for Plex)",
        "set_export_ph": "e.g. /media/Export or /media/Movies",
        "js_retry": "Retry",
        "js_dl_done_badge": "Download (MP4)",
        "js_dls_active": "Downloads active",
        "js_dls_done": "Downloads completed",
        "js_queued": "Queued...",
        "js_queuing": "Queuing download:",
        "js_importing": "Importing...",
        "js_archived": "Imported",
        "js_import_failed": "Import failed",
        "js_net_error": "Network error",
        "js_testing": "Testing connection...",
        "js_deleting": "Deleting...",
        "js_confirm_del_ep": "Delete this episode from disk?",
        "js_confirm_del_shows": "Delete all selected shows and files from disk?",
        "js_confirm_del_show_pre": "Permanently delete the entire show",
        "js_confirm_del_show_post": "and ALL its files from disk?",
        "js_confirm_del_movies": "Permanently delete ALL movies and their files from disk?",
        "js_deleting_shows": "Deleting shows...",
        "js_deleting_show": "Deleting show:",
        "js_deleted_show": "Deleted show",
        "js_exporting": "Exporting...",
        "js_error_prefix": "Error:",
        "js_starting_import": "Starting import...",
        "js_starting_mp4": "Starting MP4 downloads...",
        "js_pausing_sub": "Pausing subscription...",
        "js_resuming_sub": "Resuming subscription...",
        "js_deleting_sub": "Deleting subscription & files...",
        "js_confirm_cancel_sub_files": "Cancel this subscription AND permanently delete all its files from disk?",
        "js_confirm_remove_paused": "Remove this paused subscription from the list? (Files on disk will be kept)",
        "js_confirm_del_paused_files": "Remove this paused subscription AND delete all its files from disk?",
        "js_confirm_del_eps": "Permanently delete all selected items from disk?",
        "js_deleting_eps": "Deleting items...",
        "prog_checking": "Checking stream availability...",
        "prog_checking_item": "Checking:",
        "prog_aborted": "Check aborted.",
        "prog_cleanup_done": "Link cleanup finished",
        "prog_removed": "expired entries removed",
        "prog_healed": "healed",
        "prog_err": "Error during link check",
        "prog_fetching_all": "Searching all episodes:",
        "prog_fetch_done": "Fetch completed:",
        "prog_no_hits_for": "No results for:",
        "prog_sync_ok": "Catalog sync completed",
        "prog_del_entry": "Deleting item from disk...",
        "prog_del_entry_done": "Item deleted from disk.",
        "prog_del_show": "Deleting show:",
        "prog_del_show_done": "Show and all files deleted.",
        "prog_del_batch_done": "shows deleted.",
        "prog_subs_cleaned": "inactive subscriptions removed.",
        "prog_subs_cleared": "All subscriptions canceled.",
        "prog_sub_canceled": "Subscription canceled (files on disk kept).",
        "prog_sub_paused": "Subscription paused. No new episodes will be fetched.",
        "prog_sub_resumed": "Subscription resumed!",
        "api_no_eps": "No items selected.",
        "api_no_shows": "No shows selected.",
        "api_plex_401": "Plex reachable, but X-Plex-Token is invalid (401).",
        "api_plex_fail": "Plex connection failed:",
        "api_hl_ok": "Hardlink created:",
        "api_dl_started": "Download started!",
        "api_mp4_missing": "MP4 file not found on disk.",
        "api_no_mp4s": "No downloaded MP4 files found.",
        "api_invalid_req": "Invalid request.",
        "api_import_err": "Import error:",
        "cat_eu_note": "Regional broadcasters are accessible from within their home country without VPN.",
        "cat_eu_open": "Browse in Discover",
        "cat_eu_search": "Search Broadcaster",
        "disc_refresh": "Refresh",
        "disc_cached": "Cached",
        "search_show_eps": "Show items in this broadcast",
        "search_latest": "Latest:",
        "lib_fetch_all_title": "Search and import all available episodes of this show",
        "lib_del_all_movies": "Delete all movies",
        "lib_del_show_files": "Delete show & files",
        "lib_unknown": "Unknown",
        "lib_movies_group": "Movies",
        "lib_stream_badge": "Stream (STRM / 0 MB)",
        "lib_dl_badge": "Download (MP4 / Offline)",
        "lib_inactive_sub": "Inactive (0 episodes)",
        "lib_pause_title": "Pause subscription. Existing files remain on disk.",
        "lib_resume_title": "Resume subscription for future episodes.",
        "lib_remove_title": "Remove from list (keep files)",
        "lib_del_with_files_title": "Remove subscription and delete all files from disk",
        "cat_opt_filme": "Movies",
        "cat_opt_serien": "Series & Drama",
        "cat_opt_krimis": "Crime & Suspense",
        "cat_opt_dokus": "Documentaries & Science",
        "cat_opt_news": "News & Current Affairs",
        "cat_opt_regional": "Regional News",
        "cat_opt_talk": "Talk & Satire",
        "cat_opt_report": "Reports & Investigative",
        "cat_opt_mag": "Magazines & Consumer",
        "cat_opt_cook": "Cooking & Food",
        "cat_opt_health": "Health & Medicine",
        "cat_opt_travel": "Travel & Culture",
        "cat_opt_culture": "Arts & Music",
        "cat_opt_kids": "Kids & Family",
        "cat_opt_sport": "Sports & Highlights",
        "set_jf_title": "Jellyfin / Emby Integration",
        "set_jf_url": "Jellyfin / Emby Server URL:",
        "set_jf_key": "API Key:",
        "set_jf_test": "Test Jellyfin Connection",
        "set_plex_title": "Plex Media Server Integration",
        "set_plex_url": "Plex Server URL:",
        "set_plex_token": "Plex Token (X-Plex-Token):",
        "set_plex_test": "Test Plex Connection",
        "set_gen_title": "General Settings",
        "set_def_mode": "Default Mode for New Imports:",
        "set_export_root": "Default Export Folder (for hardlinks):",
        "set_sync_interval": "Sync Interval (hours):",
        "set_proxy_strm": "Route STRM streams through local server (Proxy)",
        "set_auto_cleanup": "Automatically clean up expired streams",
        "set_auto_heal": "Auto-heal expired STRM URLs on sync & cleanup",
        "set_save_btn": "Save Settings",
        "th_title": "Title",
        "th_folder": "Target Folder",
        "th_status": "Status",
        "th_mode": "Mode",
        "th_action": "Action",
        "th_duration": "Duration",
        "th_date": "Date",
        "th_chan_date": "Channel / Date",
        "btn_pause": "Pause",
        "btn_cancel_del": "Cancel & Delete",
        "btn_dl_all_mp4": "Download all as MP4",
        "btn_resume": "Resume",
        "btn_remove": "Remove",
        "btn_del_with_files": "Delete with files",
        "btn_fetch_all": "Fetch all episodes",
        "btn_export_all": "Export all",
        "btn_del_show": "Delete show & files",
        "btn_del_movies": "Delete all movies",
        "btn_dl_mp4": "Download MP4",
        "btn_export": "Export",
        "btn_delete": "Delete",
        "btn_import": "Import",
        "lbl_is_movie": "Movie",
        "lbl_subscribe": "Subscribe as series",
        "lbl_subscribed": "Subscribed",
        "lbl_items": "items",
        "lbl_episodes": "episodes",
        "lbl_movies": "movies",
        "lbl_show_items": "Show items",
        "lbl_select_all": "Select all",
    },
    "de": {
        "nav_catalog": "ÖRR Mediathek",
        "nav_discover": "Entdecken & Filmkanäle",
        "nav_search": "Mediathek-Suche",
        "nav_library": "Bibliothek",
        "nav_settings": "Einstellungen",
        "edition_badge": f"Europa Edition (v{APP_VERSION})",
        "processing": "Verarbeite...",
        "cancel": "Abbrechen",
        "close_title": "Schließen (bleibt geschlossen)",
        "queue_label": "Download-Warteschlange:",
        "clear_list": "Liste leeren",
        "cat_header": "Öffentlich-Rechtlicher Programmkatalog",
        "cat_desc": "Standard-Sender und Presets der jeweiligen Region.",
        "cat_sync_now": "Katalog jetzt abgleichen",
        "enabled": "Aktiviert",
        "periodic_sync": "Periodischer Hintergrund-Sync",
        "import_mode": "Import-Modus:",
        "max_eps": "Max. Folgen je Sendung:",
        "save": "Speichern",
        "save_selection": "Auswahl speichern",
        "disc_title": "Entdecken & Filmkanäle",
        "disc_desc": "Durchsuche öffentlich-rechtliche Mediatheken, offizielle Filmkanäle und gemeinfreie Klassiker nach Region.",
        "src_oerr": "ÖRR Mediatheken",
        "src_youtube": "Kostenlose Filmkanäle (YouTube)",
        "src_archive": "Archive.org (Klassiker)",
        "region_label": "Region:",
        "channel_label": "Kanal:",
        "genre_label": "Genre:",
        "all_channels": "Alle Kanäle",
        "feel_free": "Feel Free",
        "all_genres": "Alle Genres",
        "genre_action": "Action & Thriller",
        "genre_scifi": "Sci-Fi & Fantasy",
        "genre_krimi": "Krimi & Spannung",
        "genre_horror": "Horror & Mystery",
        "genre_western": "Western",
        "genre_comedy": "Komödie",
        "genre_drama": "Drama & Arthouse",
        "genre_doku": "Dokus",
        "genre_kinder": "Kinder",
        "disc_search_ph": "In dieser Region gezielt suchen (z.B. Western, Krimi, Doku)...",
        "browse_btn": "Stöbern",
        "reset_filter": "Filter zurücksetzen",
        "results_count": "Treffer",
        "strm_mp4_legend": "STRM = 0 MB Stream | MP4 = Fester Download",
        "no_results_disc": "Keine Einträge für diese Auswahl gefunden. Probiere eine andere Region oder Suche.",
        "dl_movie_mp4": "Film herunterladen (MP4)",
        "dl_strm_title": "0 MB Stream-Datei für Jellyfin anlegen",
        "dl_mp4_title": "Als echte MP4-Videodatei herunterladen",
        "search_header": "Europäische Mediathek-Suche",
        "search_desc": "Wähle ein Land und durchsuche die jeweiligen Mediatheken nach Sendungen, Filmen und Dokus.",
        "search_ph": "Titel, Thema oder Stichwort...",
        "search_btn": "Suchen",
        "recent_searches": "Letzte Suchen:",
        "clear_history": "Verlauf leeren",
        "no_hits": "Keine Treffer gefunden.",
        "lib_overview": "Medien-Übersicht",
        "lib_shows_label": "Sendungen/Filme",
        "cleanup_dead": "Tote Links prüfen & heilen",
        "cleanup_dead_title": "Prüft STRM-Streams, erneuert abgelaufene URLs automatisch und löscht tote Einträge",
        "cleanup_dups": "Duplikate bereinigen",
        "cleanup_dups_title": "Bereinigt doppelte Folgen, alte Dateinamen und verwaiste Dateien",
        "active_subs": "Aktive Abonnements",
        "cleanup_inactive_subs": "Inaktive Abos bereinigen",
        "cancel_all_subs": "Alle kündigen",
        "cancel_all_confirm": "Möchtest du wirklich ALLE aktiven Abonnements kündigen?",
        "no_active_subs": "Keine aktiven Abonnements vorhanden.",
        "paused_subs": "Angehaltene Abonnements",
        "paused_subs_desc": "Pausierte Sendungen. Dateien bleiben auf der Festplatte erhalten.",
        "no_paused_subs": "Keine angehaltenen Abonnements vorhanden.",
        "all_media_folders": "Alle Medienordner",
        "format_label": "Format:",
        "filter_all": "Alle",
        "filter_strm": "Nur STRM",
        "filter_mp4": "Nur MP4",
        "cat_filter_label": "Kategorie:",
        "cat_movies": "Spielfilme",
        "cat_oerr": "ÖRR Serien",
        "cat_yt": "YouTube",
        "cat_arch": "Archive.org",
        "cat_subs": "Nur Abos",
        "select_all_visible": "Alle sichtbaren auswählen",
        "delete_selected": "Ausgewählte löschen",
        "no_media_yet": "Noch keine Medien vorhanden.",
        "selected_folders_suffix": "Medienordner ausgewählt",
        "set_header": "System-Einstellungen & Medienserver-Anbindung",
        "set_media_root": "Medien-Quelle (Speicherpfad /media):",
        "set_base_url": "Eigene Basis-URL (für Proxy/Streaming):",
        "set_lang": "Oberflächen-Sprache:",
        "set_default_region": "Standard-Länderreiter:",
        "set_mode_strm": "STRM (0 MB Stream - ideal für Jellyfin/Kodi/Emby)",
        "set_mode_mp4": "MP4-Download (Offline / ideal für Plex)",
        "set_export_ph": "z.B. /media/Export oder /media/Filme",
        "js_retry": "Wiederholen",
        "js_dl_done_badge": "Download (MP4)",
        "js_dls_active": "Downloads aktiv",
        "js_dls_done": "Downloads abgeschlossen",
        "js_queued": "In Warteschlange...",
        "js_queuing": "Reihe Download ein:",
        "js_importing": "Importiere...",
        "js_archived": "Im Archiv",
        "js_import_failed": "Import fehlgeschlagen",
        "js_net_error": "Netzwerkfehler",
        "js_testing": "Teste Verbindung...",
        "js_deleting": "Lösche...",
        "js_confirm_del_ep": "Diese Folge wirklich von der Festplatte löschen?",
        "js_confirm_del_shows": "Alle ausgewählten Sendungen und Dateien von der Festplatte löschen?",
        "js_confirm_del_show_pre": "Möchtest du die gesamte Sendung",
        "js_confirm_del_show_post": "und ALLE zugehörigen Dateien unwiderruflich von der Festplatte löschen?",
        "js_confirm_del_movies": "Möchtest du wirklich ALLE Spielfilme und zugehörigen Dateien von der Festplatte löschen?",
        "js_deleting_shows": "Lösche Sendungen...",
        "js_deleting_show": "Lösche Sendung:",
        "js_deleted_show": "Sendung gelöscht:",
        "js_exporting": "Exportiere...",
        "js_error_prefix": "Fehler:",
        "js_starting_import": "Starte Import...",
        "js_starting_mp4": "Starte MP4-Downloads...",
        "js_pausing_sub": "Pausiere Abo...",
        "js_resuming_sub": "Aktiviere Abo wieder...",
        "js_deleting_sub": "Lösche Abo & Dateien...",
        "js_confirm_cancel_sub_files": "Möchtest du das Abo kündigen UND alle vorhandenen Dateien dieser Sendung unwiderruflich von der Festplatte löschen?",
        "js_confirm_remove_paused": "Angehaltenes Abo wirklich aus der Liste entfernen? (Vorhandene Dateien bleiben auf der Festplatte erhalten)",
        "js_confirm_del_paused_files": "Angehaltenes Abo entfernen UND alle zugehörigen Dateien von der Festplatte löschen?",
        "js_confirm_del_eps": "Möchtest du wirklich alle ausgewählten Einträge von der Festplatte löschen?",
        "js_deleting_eps": "Lösche Einträge...",
        "prog_checking": "Prüfe Erreichbarkeit der Streams...",
        "prog_checking_item": "Prüfe:",
        "prog_aborted": "Prüfung abgebrochen.",
        "prog_cleanup_done": "Tote-Links-Bereinigung fertig",
        "prog_removed": "abgelaufene Beiträge entfernt",
        "prog_healed": "erneuert",
        "prog_err": "Fehler bei Link-Prüfung",
        "prog_fetching_all": "Suche alle Folgen:",
        "prog_fetch_done": "Vervollständigung abgeschlossen:",
        "prog_no_hits_for": "Keine Treffer für:",
        "prog_sync_ok": "Katalog-Sync abgeschlossen",
        "prog_del_entry": "Lösche Beitrag von Festplatte...",
        "prog_del_entry_done": "Beitrag erfolgreich von Festplatte gelöscht.",
        "prog_del_show": "Lösche Sendung:",
        "prog_del_show_done": "Sendung und alle Dateien wurden vollständig gelöscht.",
        "prog_del_batch_done": "Sendungen erfolgreich gelöscht.",
        "prog_subs_cleaned": "inaktive Abonnements entfernt.",
        "prog_subs_cleared": "Alle Abonnements wurden gekündigt.",
        "prog_sub_canceled": "Abonnement gekündigt (Dateien auf Festplatte bleiben erhalten).",
        "prog_sub_paused": "Abo angehalten. Es werden keine neuen Folgen geladen.",
        "prog_sub_resumed": "Abo wieder aktiviert!",
        "api_no_eps": "Keine Folgen ausgewählt.",
        "api_no_shows": "Keine Sendungen ausgewählt.",
        "api_plex_401": "Plex erreichbar, aber X-Plex-Token ist ungültig (401).",
        "api_plex_fail": "Plex Verbindung fehlgeschlagen:",
        "api_hl_ok": "Hardlink erstellt:",
        "api_dl_started": "Download gestartet!",
        "api_mp4_missing": "MP4-Datei nicht auf Festplatte gefunden.",
        "api_no_mp4s": "Keine heruntergeladenen MP4-Dateien gefunden.",
        "api_invalid_req": "Ungültige Anfrage.",
        "api_import_err": "Import-Fehler:",
        "cat_eu_note": "Regionale Sender sind im jeweiligen Land regulär ohne VPN abrufbar.",
        "cat_eu_open": "In Entdecken öffnen",
        "cat_eu_search": "Sender durchsuchen",
        "disc_refresh": "Aktualisieren",
        "disc_cached": "Zwischengespeichert",
        "search_show_eps": "Beiträge in dieser Sendung anzeigen",
        "search_latest": "Aktuell:",
        "lib_fetch_all_title": "Alle verfügbaren Folgen dieser Sendung suchen und importieren",
        "lib_del_all_movies": "Alle Filme löschen",
        "lib_del_show_files": "Sendung & alle Dateien löschen",
        "lib_unknown": "Unbekannt",
        "lib_movies_group": "Spielfilme",
        "lib_stream_badge": "Stream (STRM / 0 MB)",
        "lib_dl_badge": "Download (MP4 / Offline)",
        "lib_inactive_sub": "Inaktiv (0 Folgen)",
        "lib_pause_title": "Pausiert das Abo. Bestehende Dateien bleiben auf der Festplatte erhalten.",
        "lib_resume_title": "Abo wieder aktivieren. Künftig werden wieder neue Folgen geladen.",
        "lib_remove_title": "Aus Liste entfernen (Dateien behalten)",
        "lib_del_with_files_title": "Abo entfernen und alle Dateien von der Festplatte löschen",
        "cat_opt_filme": "Spielfilme (Filme)",
        "cat_opt_serien": "Serien & Drama",
        "cat_opt_krimis": "Krimi & Spannung",
        "cat_opt_dokus": "Dokus & Wissen",
        "cat_opt_news": "Nachrichten & Aktuelles",
        "cat_opt_regional": "Regional- & Lokalnachrichten",
        "cat_opt_talk": "Talk & Satire",
        "cat_opt_report": "Reportagen & Investigativ",
        "cat_opt_mag": "Magazine & Verbraucher",
        "cat_opt_cook": "Kochen & Genuss",
        "cat_opt_health": "Gesundheit & Medizin",
        "cat_opt_travel": "Reise & Heimat",
        "cat_opt_culture": "Kultur & Musik",
        "cat_opt_kids": "Kinder & Familie",
        "cat_opt_sport": "Sport & Highlights",
        "set_jf_title": "Jellyfin / Emby Anbindung",
        "set_jf_url": "Jellyfin / Emby Server-URL:",
        "set_jf_key": "API-Schlüssel:",
        "set_jf_test": "Jellyfin Verbindung testen",
        "set_plex_title": "Plex Media Server Anbindung",
        "set_plex_url": "Plex Server-URL:",
        "set_plex_token": "Plex Token (X-Plex-Token):",
        "set_plex_test": "Plex Verbindung testen",
        "set_gen_title": "Allgemeine Einstellungen",
        "set_def_mode": "Standard-Modus für neue Importe:",
        "set_export_root": "Standard Export-Zielordner (für Hardlinks):",
        "set_sync_interval": "Sync-Intervall (Stunden):",
        "set_proxy_strm": "STRM-Streams über lokalen Server leiten (Proxy)",
        "set_auto_cleanup": "Abgelaufene Beiträge automatisch bereinigen",
        "set_auto_heal": "Abgelaufene STRM-URLs bei Sync & Prüfung automatisch erneuern (Auto-Heal)",
        "set_save_btn": "Einstellungen speichern",
        "th_title": "Titel",
        "th_folder": "Zielordner",
        "th_status": "Status",
        "th_mode": "Modus",
        "th_action": "Aktion",
        "th_duration": "Dauer",
        "th_date": "Datum",
        "th_chan_date": "Sender / Datum",
        "btn_pause": "Anhalten",
        "btn_cancel_del": "Kündigen & Löschen",
        "btn_dl_all_mp4": "Alle als MP4 laden",
        "btn_resume": "Wieder aktivieren",
        "btn_remove": "Entfernen",
        "btn_del_with_files": "Samt Dateien löschen",
        "btn_fetch_all": "Alle Folgen laden",
        "btn_export_all": "Alle exportieren",
        "btn_del_show": "Sendung & alle Dateien löschen",
        "btn_del_movies": "Alle Filme löschen",
        "btn_dl_mp4": "Als MP4 laden",
        "btn_export": "Exportieren",
        "btn_delete": "Löschen",
        "btn_import": "Importieren",
        "lbl_is_movie": "Spielfilm",
        "lbl_subscribe": "Als Serie abonnieren",
        "lbl_subscribed": "Abonniert",
        "lbl_items": "Beiträge",
        "lbl_episodes": "Folgen",
        "lbl_movies": "Filme",
        "lbl_show_items": "Einträge anzeigen",
        "lbl_select_all": "Alle auswählen",
    }
}


EUROPEAN_REGIONS = {
    "dach": {
        "label": "DACH (DE/AT/CH)",
        "flag": "🇩🇪🇦🇹🇨🇭",
        "yt_suffix": "ganzer Film deutsch",
        "default_oerr_query": "Spielfilm",
        "yt_channels": {
            "netzkino": ("Netzkino", ["netzkino"]),
            "moviedome": ("Moviedome DE", ["moviedome", "moviedome de"]),
            "cinenet": ("CiNENET DE", ["cinenet", "cinenet de", "cinenet deutschland"]),
            "grjngo": ("Grjngo Western", ["grjngo", "grjngo - western filme"]),
            "screamfest": ("Screamfest", ["screamfest"]),
            "scificentral": ("Sci-Fi Central", ["sci-fi central", "scificentral", "sci-fi central deutsch"]),
        },
        "extra_uploaders": ["dzango", "plaion", "koch films"],
    },
    "arte": {
        "label": "Arte (6 Languages)",
        "flag": "🇪🇺",
        "yt_suffix": "arte film",
        "default_oerr_query": "Arte",
        "yt_channels": {
            "arte_de": ("ARTEde", ["arte", "artede"]),
            "arte_fr": ("ARTE France", ["arte", "arte france"]),
            "arte_cinema": ("ARTE Cinema", ["arte cinema", "arte"]),
        },
        "extra_uploaders": ["arte"],
    },
    "fr": {
        "label": "France (FR)",
        "flag": "🇫🇷",
        "yt_suffix": "film complet français",
        "default_oerr_query": "film",
        "yt_channels": {
            "filmclips_fr": ("Film&Clips Français", ["film&clips", "film & clips", "filmclips"]),
            "cinenanar": ("Ciné Nanar", ["ciné nanar", "cine nanar"]),
            "popcornfr": ("PopcornFR", ["popcornfr", "popcorn fr"]),
            "cinenet_fr": ("CiNENET FR", ["cinenet"]),
            "arte_fr": ("ARTE FR", ["arte"]),
        },
        "extra_uploaders": ["ina", "france.tv", "cineclub", "cinéclub", "gaumont", "pathe", "pathé"],
    },
    "it": {
        "label": "Italy (IT)",
        "flag": "🇮🇹",
        "yt_suffix": "film completo italiano",
        "default_oerr_query": "film",
        "yt_channels": {
            "filmclips_it": ("Film&Clips", ["film&clips", "film & clips"]),
            "movieon": ("Movie ON", ["movie on"]),
            "minerva": ("Minerva Classic", ["minerva", "minerva classic"]),
            "cinenet_it": ("CiNENET IT", ["cinenet"]),
        },
        "extra_uploaders": ["rai", "raiplay", "lionsgate italia", "eagle pictures"],
    },
    "es": {
        "label": "Spain (ES)",
        "flag": "🇪🇸",
        "yt_suffix": "película completa español",
        "default_oerr_query": "cine",
        "yt_channels": {
            "filmclips_es": ("Film&Clips Español", ["film&clips", "film & clips", "filmclips"]),
            "cinetel": ("Cinetel Multimedia", ["cinetel", "cinetel multimedia"]),
            "cinenet_es": ("CiNENET ES", ["cinenet"]),
            "grjngo_es": ("Grjngo Español", ["grjngo"]),
        },
        "extra_uploaders": ["rtve", "florex", "mercury films", "butaca"],
    },
    "pt": {
        "label": "Portugal (PT)",
        "flag": "🇵🇹",
        "yt_suffix": "filme completo português",
        "default_oerr_query": "cinema",
        "yt_channels": {
            "filmclips_pt": ("Film&Clips Português", ["film&clips", "film & clips", "filmclips"]),
            "cinenet_pt": ("CiNENET PT", ["cinenet"]),
            "netzkino_pt": ("Netzkino PT", ["netzkino"]),
        },
        "extra_uploaders": ["rtp", "rtp play"],
    },
    "nordics": {
        "label": "Nordics (NO/SE/FI)",
        "flag": "🇳🇴🇸🇪🇫🇮",
        "yt_suffix": "full movie",
        "default_oerr_query": "film",
        "yt_channels": {
            "cult_classics": ("Cult Cinema Classics", ["cult cinema classics"]),
            "scifi_central": ("Sci-Fi Central", ["sci-fi central"]),
            "grjngo_en": ("Grjngo Western", ["grjngo"]),
        },
        "extra_uploaders": ["nrk", "svt", "yle", "sf studios", "nordisk film"],
    },
    "benelux": {
        "label": "Benelux (BE/LU)",
        "flag": "🇧🇪🇱🇺",
        "yt_suffix": "film complet",
        "default_oerr_query": "documentaire",
        "yt_channels": {
            "arte_fr": ("ARTE FR", ["arte"]),
            "arte_de": ("ARTEde", ["arte", "artede"]),
            "cinenet_fr": ("CiNENET FR", ["cinenet"]),
        },
        "extra_uploaders": ["vrt", "rtl.lu", "arte"],
    },
    "czpl": {
        "label": "Central EU (CZ/PL)",
        "flag": "🇨🇿🇵🇱",
        "yt_suffix": "cały film",
        "default_oerr_query": "dokument",
        "yt_channels": {
            "cult_classics": ("Cult Cinema Classics", ["cult cinema classics"]),
            "scifi_central": ("Sci-Fi Central", ["sci-fi central"]),
            "grjngo_en": ("Grjngo Western", ["grjngo"]),
        },
        "extra_uploaders": ["ceska televize", "česká televize", "tvp", "arte"],
    },
    "intl": {
        "label": "International (EN)",
        "flag": "🌐",
        "yt_suffix": "full movie english",
        "default_oerr_query": "movie",
        "yt_channels": {
            "cult_classics": ("Cult Cinema Classics", ["cult cinema classics"]),
            "timeless": ("Timeless Classic Movies", ["timeless classic movies"]),
            "maverick": ("Maverick Movies", ["maverick movies"]),
            "popcornflix": ("Popcornflix", ["popcornflix"]),
            "screamfest_en": ("Screamfest", ["screamfest"]),
            "scifi_en": ("Sci-Fi Central", ["sci-fi central"]),
            "grjngo_en": ("Grjngo Western", ["grjngo"]),
        },
        "extra_uploaders": ["pizzaflix", "mosfilm", "shout! studios", "shout studios", "gravitas ventures"],
    },
}




DISCOVER_CACHE: Dict[tuple, dict] = {}
DISCOVER_CACHE_TTL = 900  # 15 minutes
discover_cache_lock = threading.Lock()
_last_library_reconcile_ts = 0.0

def get_cached_discover(key: tuple, fetcher, force_refresh: bool = False):
    now = time.time()
    if not force_refresh:
        with discover_cache_lock:
            hit = DISCOVER_CACHE.get(key)
            if hit and (now - hit["ts"]) < DISCOVER_CACHE_TTL:
                return hit["items"], True
    items = fetcher()
    if items:
        with discover_cache_lock:
            if len(DISCOVER_CACHE) > 80:
                oldest_k = min(DISCOVER_CACHE.keys(), key=lambda k: DISCOVER_CACHE[k]["ts"])
                DISCOVER_CACHE.pop(oldest_k, None)
            DISCOVER_CACHE[key] = {"ts": now, "items": items}
    return items, False

EUROPEAN_CATALOG_PRESETS = {
    "arte": [
        {"title": "Arte (EN / DE / FR / ES / IT / PL)", "desc": "DRM-free European culture, documentaries & cinema", "query": "Arte"},
    ],
    "fr": [
        {"title": "France.tv", "desc": "French public television (news, documentaries, culture)", "query": "france.tv"},
        {"title": "Arte France", "desc": "Arte French-language catalog", "query": "Arte"},
    ],
    "it": [
        {"title": "Rai / RaiPlay", "desc": "Italian public broadcasting (Rai News, Rai Cultura)", "query": "rai"},
        {"title": "Arte Italiano", "desc": "Arte Italian-language catalog", "query": "Arte"},
    ],
    "es": [
        {"title": "RTVE Play", "desc": "Spanish public television (documentaries, news, cinema)", "query": "RTVE"},
        {"title": "Arte Español", "desc": "Arte Spanish-language catalog", "query": "Arte"},
    ],
    "pt": [
        {"title": "RTP Play", "desc": "Portuguese public broadcasting (culture & documentaries)", "query": "RTP"},
        {"title": "Arte", "desc": "Arte European catalog", "query": "Arte"},
    ],
    "nordics": [
        {"title": "NRK TV (Norway)", "desc": "Norwegian public broadcasting archive", "query": "NRK"},
        {"title": "SVT Play (Sweden)", "desc": "Swedish public broadcasting archive", "query": "SVT"},
        {"title": "Yle Areena (Finland)", "desc": "Finnish public broadcasting archive", "query": "Yle"},
    ],
    "benelux": [
        {"title": "VRT MAX (Belgium)", "desc": "Flemish public broadcasting (DRM-free streams)", "query": "VRT"},
        {"title": "RTL.lu (Luxembourg)", "desc": "Luxembourgish public/free TV archive", "query": "RTL"},
        {"title": "Arte", "desc": "Arte European catalog", "query": "Arte"},
    ],
    "czpl": [
        {"title": "Česká televize / iVysílání (CZ)", "desc": "Czech public TV (DRM-free archive)", "query": "dokument"},
        {"title": "TVP VOD (Poland)", "desc": "Polish public TV (DRM-free productions)", "query": "dokument"},
        {"title": "Arte Polski", "desc": "Arte Polish-language catalog", "query": "Arte"},
    ],
    "intl": [
        {"title": "Arte (English)", "desc": "DRM-free European documentaries & cinema in English", "query": "Arte"},
        {"title": "Archive.org (Public Domain)", "desc": "Classic feature films & public-domain archives", "query": "feature_films"},
    ],
}


def get_lang(cfg: dict = None) -> str:
    if cfg is None:
        cfg = load_config()
    lang = (cfg.get("ui_language") or "en").lower()
    return lang if lang in I18N else "en"

def t(key: str, lang: str = "en") -> str:
    return I18N.get(lang, I18N["en"]).get(key, I18N["en"].get(key, key))


@app.middleware("http")
async def allow_iframe_middleware(request: Request, call_next):
    response = await call_next(request)
    response.headers["Content-Security-Policy"] = "frame-ancestors *"
    if "X-Frame-Options" in response.headers:
        del response.headers["X-Frame-Options"]
    return response


def run_tracked_cmd(cmd: List[str], timeout: int = 600) -> subprocess.CompletedProcess:
    p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    with procs_lock:
        active_procs.append(p)
    try:
        stdout, stderr = p.communicate(timeout=timeout)
        return subprocess.CompletedProcess(cmd, p.returncode, stdout, stderr)
    except subprocess.TimeoutExpired:
        p.kill()
        raise
    finally:
        with procs_lock:
            if p in active_procs:
                active_procs.remove(p)


def normalize_title(show_title: str, ep_title: str) -> str:
    t_val = ep_title or ''
    t_val = re.sub(r'[\(\[\{]\s*(?:hörfassung|audiodeskription|ad|dgs|gebärdensprache|barrierefrei|untertitel|ov|omdu|originalversion)\s*[\)\]\}]', '', t_val, flags=re.IGNORECASE)
    s_esc = re.escape(show_title.strip())
    t_val = re.sub(r'^' + s_esc + r'(?:\s*[\(\[]?\d+[\)\]]?)?\s*[:\-\|]\s*', '', t_val, flags=re.IGNORECASE)
    t_val = re.sub(r'^(?:zdf|ard|ndr|wdr|mdr|swr|br|hr|rbb|arte|3sat)\s*besseresser\s*[:\-\|]\s*', '', t_val, flags=re.IGNORECASE)
    t_val = re.sub(r'^besseresser\s*[:\-\|]\s*', '', t_val, flags=re.IGNORECASE)
    t_val = re.sub(r'\bS\d{1,2}[\s\.\-_/]*E\d{1,3}\b\s*[:\-\|]?\s*', '', t_val, flags=re.IGNORECASE)
    t_val = re.sub(r'\b(?:Staffel|Season)\s*\d{1,2}\s*[:\-\|,]?\s*', '', t_val, flags=re.IGNORECASE)
    m_fe = re.match(r'^(?:folge|episode)\s*\d+\s*[:\-\|]\s*(.+)$', t_val, flags=re.IGNORECASE)
    if m_fe:
        t_val = m_fe.group(1)
    t_val = re.sub(r'^\(\d+\)\s*[:\-\|]?\s*', '', t_val, flags=re.IGNORECASE)
    t_val = re.sub(r'[\s\(]+(?:vom\s+)?\d{1,2}\.\d{1,2}\.\d{2,4}[\)]?', '', t_val, flags=re.IGNORECASE)
    t_val = re.sub(r'\s+', ' ', t_val).strip(' -:.,')
    return t_val.lower() or (ep_title or '').lower().strip()


def clean_display_title(show_title: str, ep_title: str) -> str:
    t_val = (ep_title or '').strip()
    t_val = re.sub(r'[\(\[\{]\s*(?:hörfassung|audiodeskription|ad|dgs|gebärdensprache|barrierefrei|untertitel|ov|omdu|originalversion)\s*[\)\]\}]', '', t_val, flags=re.IGNORECASE)
    s_esc = re.escape(show_title.strip())
    t_val = re.sub(r'^' + s_esc + r'(?:\s*[\(\[]?\d+[\)\]]?)?\s*[:\-\|]\s*', '', t_val, flags=re.IGNORECASE)
    t_val = re.sub(r'^(?:zdf|ard|ndr|wdr|mdr|swr|br|hr|rbb|arte|3sat)\s*besseresser\s*[:\-\|]\s*', '', t_val, flags=re.IGNORECASE)
    t_val = re.sub(r'^besseresser\s*[:\-\|]\s*', '', t_val, flags=re.IGNORECASE)
    t_val = re.sub(r'^(?:folge|episode|s\d+\s*e\d+)\s*[:\-\|\s]?\s*\d*\s*[:\-\|]?\s*', '', t_val, flags=re.IGNORECASE)
    t_val = re.sub(r'^\(\d+\)\s*[:\-\|]?\s*', '', t_val, flags=re.IGNORECASE)
    t_val = re.sub(r'[\s\(]+(?:vom\s+)?\d{1,2}\.\d{1,2}\.\d{2,4}[\)]?', '', t_val, flags=re.IGNORECASE)
    t_val = re.sub(r'\s+', ' ', t_val).strip(' -:.,')
    return t_val or (ep_title or 'Unbenannt').strip()


def is_accessibility_version(item: dict) -> bool:
    t_text = (item.get("title") or "") + " " + (item.get("description") or "")
    return bool(re.search(r'hörfassung|audiodeskription|gebärdensprache|\bdgs\b', t_text, re.IGNORECASE))


def load_config() -> dict:
    cfg = DEFAULT_CONFIG.copy()
    if CONFIG_FILE.exists():
        try:
            cfg.update(json.loads(CONFIG_FILE.read_text(encoding="utf-8")))
        except Exception:
            pass
    if os.environ.get("BASE_URL"):
        cfg["base_url"] = os.environ.get("BASE_URL")
    if os.environ.get("JELLYFIN_URL"):
        cfg["jellyfin_url"] = os.environ.get("JELLYFIN_URL")
    if os.environ.get("JELLYFIN_API_KEY"):
        cfg["jellyfin_api_key"] = os.environ.get("JELLYFIN_API_KEY")
    if os.environ.get("PLEX_URL"):
        cfg["plex_url"] = os.environ.get("PLEX_URL")
    if os.environ.get("PLEX_TOKEN"):
        cfg["plex_token"] = os.environ.get("PLEX_TOKEN")
    if os.environ.get("EXPORT_ROOT"):
        cfg["export_root"] = os.environ.get("EXPORT_ROOT")
    return cfg


def save_config(cfg: dict):
    with state_lock:
        CONFIG_FILE.write_text(json.dumps(cfg, indent=2, ensure_ascii=False), encoding="utf-8")


def load_state() -> dict:
    state = {"entries": {}, "subscriptions": {}}
    if STATE_FILE.exists():
        try:
            state = json.loads(STATE_FILE.read_text(encoding="utf-8"))
        except Exception:
            state = {"entries": {}, "subscriptions": {}}

    entries = state.get("entries", {})
    cleaned_entries = {}
    changed = False

    for eid, ent in entries.items():
        f_path = Path(ent.get("file_path", ""))
        b_path = Path(ent.get("base_path", ""))
        file_exists = (f_path.exists() and f_path.is_file()) or b_path.with_suffix(".strm").exists() or b_path.with_suffix(".mp4").exists()
        if not file_exists:
            changed = True
            continue

        prov = ent.get("provider") or "Mediathek"
        s_title = ent.get("show") or "Unbekannt"
        raw_t = ent.get("title") or ""
        norm_s = s_title.strip().lower()
        norm_e = normalize_title(s_title, raw_t)
        key = (prov.lower(), norm_s, norm_e)

        clean_t = clean_display_title(s_title, raw_t)
        if clean_t != raw_t:
            ent["title"] = clean_t
            changed = True

        if key not in cleaned_entries:
            cleaned_entries[key] = (eid, ent)
        else:
            prev_eid, prev_ent = cleaned_entries[key]
            if ent.get("mode") == "mp4" and prev_ent.get("mode") != "mp4":
                try:
                    Path(prev_ent.get("file_path", "")).unlink(missing_ok=True)
                except Exception:
                    pass
                cleaned_entries[key] = (eid, ent)
                changed = True
            else:
                try:
                    Path(ent.get("file_path", "")).unlink(missing_ok=True)
                except Exception:
                    pass
                changed = True

    if changed:
        state["entries"] = {eid: ent for eid, ent in cleaned_entries.values()}
        save_state(state)

    return state


def save_state(state: dict):
    with state_lock:
        STATE_FILE.write_text(json.dumps(state, indent=2, ensure_ascii=False), encoding="utf-8")



def render_channel_select(current_channel: str = "") -> str:
    cur = (current_channel or "").strip().lower()
    options = [
        ("", "Alle Sender"),
        ("---", "── Überregional ──"),
        ("ARD", "ARD (Das Erste)"),
        ("ZDF", "ZDF"),
        ("ARTE.DE", "Arte"),
        ("3sat", "3sat"),
        ("KiKA", "KiKa"),
        ("phoenix", "Phoenix"),
        ("tagesschau24", "tagesschau24"),
        ("ZDFinfo", "ZDFinfo"),
        ("ZDFneo", "ZDFneo"),
        ("ONE", "ONE"),
        ("---", "── Regional / Dritte ──"),
        ("WDR", "WDR (Westdeutschland)"),
        ("NDR", "NDR (Norddeutschland)"),
        ("MDR", "MDR (Mitteldeutschland)"),
        ("BR", "BR (Bayern)"),
        ("SWR", "SWR (Südwest)"),
        ("HR", "HR (Hessen)"),
        ("rbb", "rbb (Berlin/Brandenburg)"),
        ("Radio Bremen", "Radio Bremen"),
        ("SR", "SR (Saarland)"),
        ("---", "── Alpenraum ──"),
        ("ORF", "ORF (Österreich)"),
        ("SRF", "SRF (Schweiz)")
    ]
    html_parts = ['<select name="channel" style="min-width:170px;">']
    for val, label in options:
        if val == "---":
            html_parts.append(f'<option disabled style="font-weight:bold; background:#1e293b; color:#94a3b8;">{label}</option>')
        else:
            sel = "selected" if val.lower() == cur else ""
            html_parts.append(f'<option value="{val}" {sel}>{label}</option>')
    html_parts.append('</select>')
    return "".join(html_parts)


def sanitize_filename(name: str, max_len: int = 100) -> str:
    cleaned = re.sub(r'[\\/*?:"<>|]', "", name)
    cleaned = re.sub(r"\s+", " ", cleaned).strip(". ")
    return cleaned[:max_len].strip() or "Unbenannt"


def make_entry_id(seed: str) -> str:
    cleaned = re.sub(r"[^a-zA-Z0-9_-]", "_", seed)
    return cleaned[:80]


def jellyfin_request(method: str, path: str, cfg: dict, json_data: dict = None) -> requests.Response:
    base = cfg.get("jellyfin_url", "").rstrip("/")
    api_key = cfg.get("jellyfin_api_key", "").strip()
    sep = "&" if "?" in path else "?"
    url = f"{base}{path}{sep}api_key={api_key}" if api_key else f"{base}{path}"
    headers = {
        "X-Emby-Token": api_key,
        "Authorization": f'MediaBrowser Client="Mediathek-STRM", Device="Server", DeviceId="mediathek-strm", Version="1.4.0", Token="{api_key}"'
    }
    return requests.request(method, url, headers=headers, json=json_data, timeout=8)


def trigger_jellyfin_refresh(cfg: dict):
    if not cfg.get("jellyfin_api_key"):
        return
    try:
        jellyfin_request("POST", "/Library/Refresh", cfg)
    except Exception as e:
        print(f"[Jellyfin Refresh Error] {e}")


def plex_request(method: str, path: str, cfg: dict) -> requests.Response:
    base = cfg.get("plex_url", "").rstrip("/")
    token = cfg.get("plex_token", "").strip()
    sep = "&" if "?" in path else "?"
    url = f"{base}{path}{sep}X-Plex-Token={token}" if token else f"{base}{path}"
    headers = {
        "X-Plex-Token": token,
        "Accept": "application/json"
    }
    return requests.request(method, url, headers=headers, timeout=8)


def trigger_plex_refresh(cfg: dict):
    if not cfg.get("plex_token") or not cfg.get("plex_url"):
        return
    try:
        plex_request("GET", "/library/sections/all/refresh", cfg)
    except Exception as e:
        print(f"[Plex Refresh Error] {e}")


def trigger_media_servers_refresh(cfg: dict):
    trigger_jellyfin_refresh(cfg)
    trigger_plex_refresh(cfg)


def query_mediathek(query: str, channel: str = "", size: int = 50) -> List[dict]:
    queries = [{"fields": ["topic", "title"], "query": query}]
    if channel.strip():
        queries.append({"fields": ["channel"], "query": channel.strip()})

    payload = {
        "queries": queries,
        "sortBy": "timestamp",
        "sortOrder": "desc",
        "size": size,
        "offset": 0
    }
    try:
        resp = requests.post(MVW_API_URL, json=payload, headers={"User-Agent": USER_AGENT}, timeout=12)
        resp.raise_for_status()
        return resp.json().get("result", {}).get("results", [])
    except Exception as e:
        print(f"[MVW Error] {e}")
        return []


def pick_best_mvw_url(item: dict) -> str:
    return item.get("url_video_hd") or item.get("url_video") or item.get("url_video_low") or item.get("url_website") or item.get("webpage_url") or item.get("url") or item.get("direct_url") or ""


def write_tvshow_nfo(show_dir: Path, title: str, studio: str, plot: str = ""):
    nfo_path = show_dir / "tvshow.nfo"
    if nfo_path.exists():
        return
    xml = f"""<?xml version="1.0" encoding="utf-8" standalone="yes"?>
<tvshow>
  <title>{xml_escape(title)}</title>
  <studio>{xml_escape(studio)}</studio>
  <plot>{xml_escape(plot or f"Importiert aus {studio}")}</plot>
</tvshow>
"""
    nfo_path.write_text(xml, encoding="utf-8")


def write_episode_nfo(
    nfo_path: Path,
    title: str,
    season: int,
    episode: int,
    plot: str,
    aired: str,
    studio: str,
    runtime_min: int
):
    xml = f"""<?xml version="1.0" encoding="utf-8" standalone="yes"?>
<episodedetails>
  <title>{xml_escape(title)}</title>
  <season>{season}</season>
  <episode>{episode}</episode>
  <plot>{xml_escape(plot or "")}</plot>
  <aired>{xml_escape(aired)}</aired>
  <studio>{xml_escape(studio)}</studio>
  <runtime>{runtime_min}</runtime>
</episodedetails>
"""
    nfo_path.write_text(xml, encoding="utf-8")



def extract_movie_production_year(movie_title: str, description: str) -> str:
    """
    Ermittelt das echte Produktionsjahr eines Spielfilms (z. B. 2006 bei Casino Royale).
    Ignoriert Mediathek-Verfallsdaten und Sendedaten (wie 2026).
    Gibt leer ("") zurueck, falls kein gesichertes Produktionsjahr auffindbar ist.
    """
    # 1. Jahr in Klammern im Titel selbst (z. B. "Casino Royale (2006)")
    m_title = re.search(r'\((19\d\d|20[0-2]\d)\)', movie_title)
    if m_title:
        return m_title.group(1)

    desc = description or ""
    # 2. Ausstrahlung/Verfuegbarkeit/Gueltigkeit aus der Beschreibung bereinigen
    clean_desc = re.sub(r'(?i)(?:verf\u00fcgbar\s+bis|g\u00fcltig\s+bis|online\s+bis|sendung\s+vom|ausstrahlung\s+am|stand\s+vom|sendedatum|abrufbar\s+bis)\s*[:\s]*\d{1,2}\.\d{1,2}\.(?:19\d\d|20\d\d)', '', desc)
    clean_desc = re.sub(r'\b\d{1,2}\.\d{1,2}\.(?:19\d\d|20\d\d)\b', '', clean_desc)

    # 3. Typische Produktionslaender mit Jahr: "GB/USA 2006", "Gro\u00dfbritannien/USA 2006", "Deutschland 2018"
    m_country = re.search(r'\b(?:USA|GB|UK|Deutschland|Frankreich|Italien|Spanien|\u00d6sterreich|Schweiz|Kanada|Australien|Japan|D/|GB/|USA/)[A-Za-z/]*\s+(19\d\d|20[0-2]\d)\b', clean_desc)
    if m_country:
        return m_country.group(1)

    # 4. Explizite Bezeichnungen: "Produktionsjahr: 2006", "Herstellungsjahr 2006", "aus dem Jahr 2006"
    m_year_label = re.search(r'(?i)\b(?:Produktionsjahr|Herstellungsjahr|aus dem Jahr|gedreht)\s*[:\s]\s*(\b(?:19\d\d|20[0-2]\d)\b)', clean_desc)
    if m_year_label:
        return m_year_label.group(1)

    # 5. Genre-Muster: "Spielfilm GB 2006", "Fernsehfilm Deutschland 2015"
    m_genre = re.search(r'(?i)\b(?:Spielfilm|Kinofilm|Fernsehfilm|Drama|Kom\u00f6die|Thriller|Krimi|Actionfilm)\b[^.\n]{0,60}?\b(19\d\d|20[0-2]\d)\b', clean_desc)
    if m_genre:
        return m_genre.group(1)

    # 6. Jahr in runden Klammern im Text: "(2006)"
    m_paren = re.search(r'\((19\d\d|20[0-2]\d)\)', clean_desc)
    if m_paren:
        return m_paren.group(1)

    return ""



VERIFIED_LEGAL_CHANNELS = {
    "netzkino": ["netzkino"],
    "moviedome": ["moviedome", "moviedome de"],
    "cinenet": ["cinenet", "cinenet de", "cinenet deutschland"],
    "grjngo": ["grjngo", "grjngo - western filme"],
    "screamfest": ["screamfest"],
    "scificentral": ["sci-fi central", "scificentral", "sci-fi central deutsch"],
}

ALL_ALLOWED_UPLOADERS = [
    "netzkino",
    "moviedome",
    "cinenet",
    "grjngo",
    "screamfest",
    "sci-fi central",
    "dzango",
    "plaion",
    "koch films"
]

ILLEGAL_PIRACY_BLACKLIST = [
    "m4uhd", "kinox", "123movies", "fmovies", "hdfilme", "streamkiste",
    "bs.to", "gostream", "putlocker", "camrip", "ts-rip", "torrent", "warez"
]

def clean_movie_display_title(raw_title: str, desc: str = "") -> str:
    """
    Entfernt radikal Emojis, YouTube-SEO-Spam (New Full Movie in 2026, 💥💥 etc.)
    und stellt den echten Filmnamen wieder her.
    """
    if not raw_title:
        return "Spielfilm"

    # 1. Emojis entfernen
    t = re.sub(r'[𐀀-􏿿☀-⟿⭐‍️]+', '', raw_title)

    # 2. Typischen Clickbait- & SEO-Müll filtern
    spam_patterns = [
        r'(?i)(?:new|best|top|full|exclusive|exklusiv)\s+movie.*?(?:202[0-9])?',
        r'(?i)(?:ganzer|ganze)\s+film(?:e)?',
        r'(?i)in\s+voller\s+länge',
        r'(?i)(?:auf\s+)?deutsch',
        r'(?i)german',
        r'(?i)(?:kostenlos|gratis|free\s+movie)',
        r'(?i)(?:hd|1080p|720p|4k|uhd)',
        r'(?i)(?:spielfilm|actionfilm|horrorfilm|thriller|komödie)',
        r'(?i)in\s+202[0-9]',
        r'(?i)202[0-9](?!\))',
        r'(?i)Full\s+Movie',
        r'(?i)Best\s+Movie',
        r'(?i)New\s+Movie'
    ]
    for pat in spam_patterns:
        t = re.sub(pat, '', t)

    # 3. Kanal-Anhänge abschneiden (| Netzkino, - Moviedome, etc.)
    t = re.sub(r'\s*\|\s*.*$', '', t)
    t = re.sub(r'\s*-\s*(?:Netzkino|Moviedome|CiNENET|Grjngo|Film|Movie|Cinema).*$', '', t, flags=re.I)

    # 4. Leere Klammern und Sonderzeichen am Rand entfernen
    t = re.sub(r'\s*[\(\[]\s*[\)\]]', '', t)
    t = re.sub(r'[:\-_–—#\*]+$', '', t).strip()
    t = re.sub(r'^[:\-_–—#\*]+', '', t).strip()
    t = re.sub(r'\s+', ' ', t).strip()

    # 5. Falls der Titel durch Spam leer wurde, Metadaten aus Beschreibung nutzen
    if len(t) < 3 or t.lower() in ("movie", "film", "spielfilm", "action", "thriller", "drama", "cinema"):
        m_t = re.search(r'(?i)(?:Titel|Originaltitel|Film):\s*([^\n\r\|–]+)', desc)
        if m_t:
            cand = m_t.group(1).strip()
            if len(cand) > 2:
                t = cand

    return t or raw_title


def _run_ytsearch_single(search_str: str, fetch_count: int = 16) -> List[dict]:
    cmd = [
        "yt-dlp",
        "--dump-single-json",
        "--flat-playlist",
        "--playlist-end", str(fetch_count),
        "--no-warnings",
        f"ytsearch{fetch_count}:{search_str}"
    ]
    try:
        res = subprocess.run(cmd, capture_output=True, text=True, timeout=20)
        if res.returncode == 0 and res.stdout.strip():
            return json.loads(res.stdout).get("entries") or []
    except Exception as err:
        print(f"[YouTube SubQuery Error] {err}")
    return []


def query_youtube_films(query: str, limit: int = 24, channel_preset: str = "all", region: str = "dach") -> List[dict]:
    """
    Searches movies on YouTube strictly from verified, officially licensed
    distributors for the selected European region.
    Uses channel-targeted parallel queries so every region reliably returns hits
    while enforcing the strict regional whitelist and global piracy blocklist.
    """
    reg_cfg = EUROPEAN_REGIONS.get(region, EUROPEAN_REGIONS["dach"])
    yt_channels_map = reg_cfg.get("yt_channels", {})

    allowed_uploaders_region = []
    for _k, (_lbl, aliases) in yt_channels_map.items():
        allowed_uploaders_region.extend(aliases)
    allowed_uploaders_region.extend(reg_cfg.get("extra_uploaders", []))

    raw_q = (query or "").strip()

    # Direct YouTube URL support (video, shorts, live, or playlist/channel)
    if raw_q.lower().startswith(("http://", "https://")) and ("youtube.com" in raw_q.lower() or "youtu.be" in raw_q.lower()):
        is_single = any(k in raw_q.lower() for k in ("watch?v=", "youtu.be/", "/shorts/", "/live/"))
        cmd = [
            "yt-dlp",
            "--dump-single-json",
            "--no-warnings",
            "--no-check-certificates",
        ]
        if is_single:
            cmd.append("--no-playlist")
        else:
            cmd.extend(["--flat-playlist", "--playlist-end", str(limit)])
        cmd.append(raw_q)

        direct_items = []
        try:
            res = subprocess.run(cmd, capture_output=True, text=True, timeout=30)
            if res.returncode == 0 and res.stdout.strip():
                data = json.loads(res.stdout)
                entries = data.get("entries") if isinstance(data, dict) and "entries" in data else [data]
                seen_ids = set()
                for e in (entries or []):
                    if not e:
                        continue
                    y_id = e.get("id") or ""
                    raw_title = e.get("title") or "YouTube Video"
                    dedup_key = y_id or raw_title.lower()
                    if dedup_key in seen_ids:
                        continue
                    seen_ids.add(dedup_key)
                    uploader = e.get("uploader") or e.get("channel") or "YouTube"
                    desc = e.get("description") or ""
                    dur = e.get("duration") or 0
                    clean_title = clean_movie_display_title(raw_title, desc) or raw_title
                    thumb = e.get("thumbnail") or ("https" + f"://i.ytimg.com/vi/{y_id}/hqdefault.jpg" if y_id else "")
                    v_url = ("https" + f"://www.youtube.com/watch?v={y_id}") if y_id else (e.get("webpage_url") or raw_q)
                    year = extract_movie_production_year(clean_title, desc)
                    direct_items.append({
                        "id": y_id or make_entry_id(f"yt_{clean_title}"),
                        "title": clean_title,
                        "raw_title": raw_title,
                        "channel": uploader,
                        "year": year,
                        "duration": dur,
                        "thumbnail": thumb,
                        "url": v_url,
                        "description": desc,
                        "source": "youtube"
                    })
                    if len(direct_items) >= limit:
                        break
        except Exception as err:
            print(f"[YouTube Direct URL Error] {err}")
        return direct_items

    search_terms = []
    is_feel_free = (channel_preset == "feelfree")

    if is_feel_free:
        search_terms.append((raw_q or "documentary", limit))
    elif channel_preset != "all" and channel_preset in yt_channels_map:
        chan_label = yt_channels_map[channel_preset][0]
        if raw_q and chan_label.lower() not in raw_q.lower():
            search_terms.append((f"{chan_label} {raw_q}", limit * 2))
        elif raw_q:
            search_terms.append((raw_q, limit * 2))
        else:
            search_terms.append((f"{chan_label} {reg_cfg['yt_suffix']}", limit * 2))
    else:
        chan_labels = [lbl for _k, (lbl, _al) in yt_channels_map.items()]
        if raw_q:
            if not any(w in raw_q.lower() for w in ("film", "ganzer", "movie", "cinema", "complet", "completo", "película", "pelicula", "filme")):
                base_q = f"{raw_q} {reg_cfg['yt_suffix']}"
            else:
                base_q = raw_q
            search_terms.append((base_q, limit))
            for ch_lbl in chan_labels[:3]:
                if ch_lbl.lower() not in raw_q.lower():
                    search_terms.append((f"{ch_lbl} {raw_q}", 12))
        else:
            for ch_lbl in chan_labels[:4]:
                search_terms.append((f"{ch_lbl} {reg_cfg['yt_suffix']}", 12))

    raw_entries = []
    if len(search_terms) == 1:
        raw_entries = _run_ytsearch_single(search_terms[0][0], search_terms[0][1])
    else:
        with ThreadPoolExecutor(max_workers=4) as pool:
            futs = [pool.submit(_run_ytsearch_single, st, cnt) for st, cnt in search_terms]
            for f in futs:
                try:
                    raw_entries.extend(f.result())
                except Exception:
                    pass

    items = []
    seen_ids = set()
    for e in raw_entries:
        if not e:
            continue
        dur = e.get("duration") or 0
        if not is_feel_free and dur and dur < 1800 and "kurzfilm" not in raw_q.lower() and "short" not in raw_q.lower():
            continue

        raw_title = e.get("title") or "Movie"
        uploader = e.get("uploader") or e.get("channel") or ""
        uploader_lower = uploader.lower()
        desc = e.get("description") or ""

        full_text = f"{raw_title} {uploader} {desc}".lower()
        if any(bad in full_text for bad in ILLEGAL_PIRACY_BLACKLIST):
            continue

        if not is_feel_free:
            if channel_preset != "all" and channel_preset in yt_channels_map:
                aliases = yt_channels_map[channel_preset][1]
                if not any(ch in uploader_lower for ch in aliases):
                    continue
            else:
                if not any(allowed in uploader_lower for allowed in allowed_uploaders_region):
                    continue

        y_id = e.get("id") or ""
        dedup_key = y_id or raw_title.lower()
        if dedup_key in seen_ids:
            continue
        seen_ids.add(dedup_key)

        clean_title = clean_movie_display_title(raw_title, desc)
        if not clean_title:
            clean_title = raw_title

        thumb = e.get("thumbnail") or ("https" + f"://i.ytimg.com/vi/{y_id}/hqdefault.jpg" if y_id else "")
        v_url = e.get("url") or ""
        if not v_url or not v_url.startswith("http"):
            v_url = ("https" + f"://www.youtube.com/watch?v={y_id}") if y_id else ""
        elif "watch?v=" not in v_url and y_id:
            v_url = "https" + f"://www.youtube.com/watch?v={y_id}"

        year = extract_movie_production_year(clean_title, desc)

        items.append({
            "id": y_id or make_entry_id(f"yt_{clean_title}"),
            "title": clean_title,
            "raw_title": raw_title,
            "channel": uploader or "Official Distributor",
            "year": year,
            "duration": dur,
            "thumbnail": thumb,
            "url": v_url,
            "description": desc,
            "source": "youtube"
        })
        if len(items) >= limit:
            break
    return items


def query_archive_org(query: str, limit: int = 24) -> List[dict]:
    """
    Sucht gemeinfreie Spielfilme und Klassiker auf Archive.org via JSON-API.
    """
    clean_q = query.strip()
    if not clean_q.startswith("collection:"):
        clean_q = f"collection:(feature_films) AND mediatype:(movies) AND ({clean_q})"

    api_url = "https://archive.org/advancedsearch.php"
    params = {
        "q": clean_q,
        "fl[]": ["identifier", "title", "description", "year", "runtime", "publicdate"],
        "sort[]": "downloads desc",
        "rows": limit,
        "page": 1,
        "output": "json"
    }
    try:
        resp = requests.get(api_url, params=params, headers={"User-Agent": USER_AGENT}, timeout=12)
        resp.raise_for_status()
        docs = resp.json().get("response", {}).get("docs", [])
        items = []
        for d in docs:
            ident = d.get("identifier")
            if not ident:
                continue
            title = d.get("title") or ident
            year = str(d.get("year") or "")
            runtime_str = str(d.get("runtime") or "")
            dur_sec = 0
            if ":" in runtime_str:
                parts = runtime_str.split(":")
                try:
                    dur_sec = int(parts[0]) * 3600 + int(parts[1]) * 60
                except Exception:
                    pass
            elif runtime_str.isdigit():
                dur_sec = int(runtime_str) * 60

            items.append({
                "id": ident,
                "title": title,
                "raw_title": title,
                "channel": "Archive.org",
                "year": year,
                "duration": dur_sec,
                "thumbnail": f"https://archive.org/services/img/{ident}",
                "url": f"https://archive.org/details/{ident}",
                "direct_download": f"https://archive.org/download/{ident}/{ident}.mp4",
                "description": d.get("description") or "",
                "source": "archive"
            })
        return items
    except Exception as err:
        print(f"[Archive.org Query Error] {err}")
        return []


def query_oerr_discover(query: str = "Spielfilm", limit: int = 24) -> List[dict]:
    """
    Fragt MediathekViewWeb nach Spielfilmen und Dokumentationen mit Vorschaubildern ab.
    """
    raw = query_mediathek(query, size=limit * 2)
    items = []
    seen = set()
    for r in raw:
        topic = r.get("topic") or "Film"
        title = r.get("title") or topic
        clean_t = clean_display_title(topic, title)
        if clean_t.lower() in seen:
            continue
        seen.add(clean_t.lower())

        dur = r.get("duration") or 0
        ts = r.get("timestamp") or 0
        aired = datetime.fromtimestamp(ts).strftime("%d.%m.%Y") if ts else ""

        desc = r.get("description") or ""
        m_img = re.search(r'(https?://[^\s"\'>]+\.(?:jpg|jpeg|png|webp))', desc)
        if m_img:
            thumb = m_img.group(1)
        elif r.get("url_website"):
            thumb = f"/api/oerr-cover?url={urllib.parse.quote(r.get('url_website'))}"
        else:
            thumb = ""

        year = extract_movie_production_year(clean_t, desc)

        items.append({
            "id": r.get("id") or make_entry_id(f"oerr_{clean_t}_{ts}"),
            "title": clean_t,
            "raw_title": title,
            "channel": r.get("channel") or "ÖRR",
            "year": year,
            "duration": dur,
            "aired": aired,
            "thumbnail": thumb or "",
            "url": pick_best_mvw_url(r),
            "description": desc,
            "raw_item": r,
            "source": "oerr"
        })
        if len(items) >= limit:
            break
    return items



EU_BROWSER_UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
EU_BROWSER_HEADERS = {
    "User-Agent": EU_BROWSER_UA,
    "Accept": "application/json, text/plain, */*",
    "Accept-Language": "en-US,en;q=0.9,de;q=0.8",
}

def _eu_get(host: str, path: str, params: dict = None, timeout: int = 8):
    return requests.get("https" + "://" + host + path, params=params, headers=EU_BROWSER_HEADERS, timeout=timeout)

def _query_yt_broadcaster_fallback(search_queries: List[str], channel_label: str, limit: int = 12) -> List[dict]:
    """Fallback using yt-dlp search on official public broadcaster channels when regional JSON APIs are blocked/changed."""
    items = []
    seen = set()
    for sq in search_queries:
        if len(items) >= limit:
            break
        raw_entries = _run_ytsearch_single(sq, min(limit, 12))
        for e in raw_entries:
            if not e:
                continue
            y_id = e.get("id") or ""
            raw_title = e.get("title") or ""
            if not raw_title or (y_id and y_id in seen):
                continue
            if y_id:
                seen.add(y_id)
            uploader = e.get("uploader") or e.get("channel") or channel_label
            desc = e.get("description") or ""
            dur = int(e.get("duration") or 0)
            thumb = e.get("thumbnail") or ("https" + f"://i.ytimg.com/vi/{y_id}/hqdefault.jpg" if y_id else "")
            v_url = ("https" + f"://www.youtube.com/watch?v={y_id}") if y_id else (e.get("url") or "")
            if not v_url:
                continue
            items.append({
                "id": f"eub_{y_id or make_entry_id(raw_title)}",
                "title": raw_title,
                "raw_title": raw_title,
                "channel": uploader,
                "year": extract_movie_production_year(raw_title, desc),
                "duration": dur,
                "thumbnail": thumb,
                "url": v_url,
                "description": desc,
                "source": "eu_broadcaster"
            })
            if len(items) >= limit:
                break
    return items[:limit]

def query_arte_api(query: str = "", arte_lang: str = "en", limit: int = 24) -> List[dict]:
    """Queries Arte public API for DRM-free programs in DE, FR, EN, ES, IT, PL (with MVW & YT fallbacks)."""
    lang_code = arte_lang if arte_lang in ("de", "fr", "en", "es", "it", "pl") else "en"
    items = []
    q_clean = (query or "").strip()
    try:
        if q_clean:
            path = f"/api/rproxy/emac/v4/{lang_code}/web/pages/SEARCH/"
            params = {"page": 1, "limit": limit, "query": q_clean}
        else:
            path = f"/api/rproxy/emac/v4/{lang_code}/web/pages/HOME/"
            params = {"page": 1, "limit": limit}
        resp = _eu_get("www.arte.tv", path, params=params)
        if resp.status_code == 200:
            data = resp.json()
            zones = data.get("value", {}).get("zones", [])
            seen = set()
            for z in zones:
                for c in (z.get("content", {}).get("data") or []):
                    pid = c.get("programId") or ""
                    if not pid or pid in seen:
                        continue
                    seen.add(pid)
                    title = c.get("title") or c.get("subtitle") or pid
                    sub = c.get("subtitle") or ""
                    full_t = f"{title} - {sub}" if sub and sub != title else title
                    dur = c.get("duration") or 0
                    imgs = c.get("images", {}).get("landscape", {}).get("resolutions") or []
                    thumb = imgs[-1].get("url") if imgs else ""
                    web_url = c.get("url") or f"/{lang_code}/videos/{pid}/"
                    if web_url.startswith("/"):
                        web_url = "https" + "://www.arte.tv" + web_url
                    items.append({
                        "id": f"arte_{lang_code}_{pid}",
                        "title": full_t,
                        "raw_title": full_t,
                        "channel": f"ARTE ({lang_code.upper()})",
                        "year": "",
                        "duration": dur,
                        "thumbnail": thumb,
                        "url": web_url,
                        "description": c.get("shortDescription") or "",
                        "source": "eu_broadcaster"
                    })
                    if len(items) >= limit:
                        return items
    except Exception as e:
        print(f"[Arte API Error] {e}")

    # Fallback 1: MediathekViewWeb for DE / FR
    if not items and lang_code in ("de", "fr"):
        try:
            mvw_ch = "ARTE.DE" if lang_code == "de" else "ARTE.FR"
            mvw_q = q_clean if q_clean and q_clean.lower() != "arte" else "Arte"
            raw_mvw = query_mediathek(mvw_q, channel=mvw_ch, size=limit)
            for r in raw_mvw[:limit]:
                stream_u = pick_best_mvw_url(r)
                if not stream_u:
                    continue
                topic = r.get("topic") or "Arte"
                title = r.get("title") or topic
                clean_t = clean_display_title(topic, title)
                ts = r.get("timestamp") or 0
                aired = datetime.fromtimestamp(ts).strftime("%d.%m.%Y") if ts else ""
                desc = r.get("description") or ""
                m_img = re.search(r'(https?://[^\s"\'>]+\.(?:jpg|jpeg|png|webp))', desc)
                thumb = m_img.group(1) if m_img else (f"/api/oerr-cover?url={urllib.parse.quote(r.get('url_website'))}" if r.get("url_website") else "")
                items.append({
                    "id": r.get("id") or make_entry_id(f"arte_{lang_code}_{clean_t}_{ts}"),
                    "title": clean_t,
                    "raw_title": title,
                    "channel": f"ARTE ({lang_code.upper()})",
                    "year": extract_movie_production_year(clean_t, desc),
                    "duration": r.get("duration") or 0,
                    "aired": aired,
                    "thumbnail": thumb,
                    "url": stream_u,
                    "direct_download": stream_u,
                    "description": desc,
                    "raw_item": r,
                    "source": "eu_broadcaster"
                })
        except Exception as e:
            print(f"[Arte MVW Fallback Error] {e}")

    # Fallback 2: Official Arte YouTube channels (for EN/ES/IT/PL or if API/MVW empty)
    if not items:
        arte_yt_prefix = {
            "de": "ARTEde",
            "fr": "ARTE France",
            "en": "ARTE.tv Documentary",
            "es": "ARTE en español",
            "it": "ARTE Italia",
            "pl": "ARTE po polsku",
        }.get(lang_code, "ARTE")
        yt_q = f"{arte_yt_prefix} {q_clean}" if q_clean and q_clean.lower() != "arte" else arte_yt_prefix
        items = _query_yt_broadcaster_fallback([yt_q, f"ARTE {lang_code} documentary"], f"ARTE ({lang_code.upper()})", limit=limit)

    return items


def query_rtve_api(query: str = "", limit: int = 24) -> List[dict]:
    """Queries RTVE Play (Spain) open JSON API."""
    items = []
    try:
        q_clean = (query or "").strip()
        path = "/api/buscador/videos.json" if q_clean else "/api/videos.json"
        params = {"q": q_clean, "size": limit} if q_clean else {"size": limit}
        resp = _eu_get("www.rtve.es", path, params=params)
        if resp.status_code != 200:
            return []
        page = resp.json().get("page", {})
        for v in page.get("items", [])[:limit]:
            vid = str(v.get("id") or "")
            if not vid:
                continue
            title = v.get("longTitle") or v.get("title") or f"RTVE {vid}"
            thumb = v.get("thumbnail") or ""
            dur = int((v.get("duration") or 0) / 1000) if (v.get("duration") or 0) > 10000 else (v.get("duration") or 0)
            html_url = v.get("htmlUrl") or ("https" + f"://www.rtve.es/play/videos/video/{vid}/")
            items.append({
                "id": f"rtve_{vid}",
                "title": title,
                "raw_title": title,
                "channel": "RTVE Play (ES)",
                "year": "",
                "duration": dur,
                "thumbnail": thumb,
                "url": html_url,
                "description": v.get("shortDescription") or v.get("description") or "",
                "source": "eu_broadcaster"
            })
    except Exception as e:
        print(f"[RTVE API Error] {e}")
    return items


def query_nrk_api(query: str = "", limit: int = 24) -> List[dict]:
    """Queries NRK TV (Norway) public psapi."""
    items = []
    try:
        q_clean = (query or "").strip() or "film"
        resp = _eu_get("psapi.nrk.no", "/tv/search", params={"q": q_clean})
        if resp.status_code != 200:
            return []
        hits = resp.json().get("results", [])
        for h in hits[:limit]:
            hit = h.get("hit") or h
            hid = hit.get("id") or ""
            if not hid:
                continue
            title = hit.get("title") or hid
            imgs = hit.get("image", {}).get("webImages") or []
            thumb = imgs[-1].get("imageUrl") if imgs else ""
            path_type = "program" if hit.get("type") == "program" else "serie"
            items.append({
                "id": f"nrk_{hid}",
                "title": title,
                "raw_title": title,
                "channel": "NRK TV (NO)",
                "year": "",
                "duration": 0,
                "thumbnail": thumb,
                "url": "https" + f"://tv.nrk.no/{path_type}/{hid}",
                "description": hit.get("description") or "",
                "source": "eu_broadcaster"
            })
    except Exception as e:
        print(f"[NRK API Error] {e}")
    return items


def _eu_post(host: str, path: str, payload: dict = None, timeout: int = 8):
    return requests.post("https" + "://" + host + path, json=payload, headers=EU_BROWSER_HEADERS, timeout=timeout)


def query_raiplay_api(query: str = "", limit: int = 24) -> List[dict]:
    """Queries RaiPlay (Italy) public search/catalog JSON API."""
    items = []
    base_host = "www.raiplay.it"
    base_origin = "https" + "://" + base_host
    try:
        q_clean = (query or "").strip()
        if not q_clean or q_clean.lower() in ("rai", "raiplay", "film"):
            resp = _eu_get(base_host, "/dl/RaiTV/programmi/json/all_programmi.json", timeout=8)
            if resp.status_code == 200:
                data = resp.json()
                entries = data if isinstance(data, list) else data.get("contents", data.get("items", []))
                for v in entries[:limit]:
                    title = v.get("name") or v.get("title") or ""
                    path_id = v.get("path_id") or v.get("weblink") or v.get("url") or ""
                    if not title or not path_id:
                        continue
                    url = path_id if path_id.startswith("http") else (base_origin + (path_id if path_id.startswith("/") else "/" + path_id))
                    thumb = (v.get("images") or {}).get("landscape") or v.get("image") or ""
                    if thumb.startswith("/"):
                        thumb = base_origin + thumb
                    items.append({
                        "id": f"rai_{abs(hash(url)) % 10000000}",
                        "title": title,
                        "raw_title": title,
                        "channel": "RaiPlay (IT)",
                        "year": "",
                        "duration": 0,
                        "thumbnail": thumb,
                        "url": url,
                        "description": v.get("description") or "",
                        "source": "eu_broadcaster"
                    })
                if items:
                    return items[:limit]

        payload = {
            "templateIn": "6470a982e4e0301afe1f81f1",
            "templateOut": "6516ac5d40da6c377b151642",
            "params": {"param": q_clean or "documentario", "from": 0, "size": limit}
        }
        r = _eu_post(base_host, "/atomatic/raiplay-search-service/api/v1/search", payload=payload, timeout=8)
        if r.status_code == 200:
            data = r.json()
            for bucket in ("agg", "dati", "results", "cards"):
                hits = data.get(bucket)
                if isinstance(hits, list):
                    for v in hits[:limit]:
                        title = v.get("titolo") or v.get("name") or v.get("title") or ""
                        weblink = v.get("weblink") or v.get("path_id") or v.get("url") or ""
                        if not title or not weblink:
                            continue
                        url = weblink if weblink.startswith("http") else (base_origin + (weblink if weblink.startswith("/") else "/" + weblink))
                        thumb = v.get("immagine") or v.get("image") or ""
                        if thumb.startswith("/"):
                            thumb = base_origin + thumb
                        items.append({
                            "id": f"rai_{abs(hash(url)) % 10000000}",
                            "title": title,
                            "raw_title": title,
                            "channel": "RaiPlay (IT)",
                            "year": "",
                            "duration": 0,
                            "thumbnail": thumb,
                            "url": url,
                            "description": v.get("descrizione") or v.get("description") or "",
                            "source": "eu_broadcaster"
                        })
                    if items:
                        break
    except Exception as e:
        print(f"[RaiPlay API Error] {e}")
    return items[:limit]


def query_francetv_api(query: str = "", limit: int = 24) -> List[dict]:
    """Queries France.tv (France) public search API."""
    items = []
    base_origin = "https" + "://www.france.tv"
    try:
        q_clean = (query or "").strip() or "documentaire"
        resp = _eu_get("api-front.yatta.francetv.fr", "/standard/search", params={"term": q_clean, "size": limit}, timeout=8)
        if resp.status_code != 200:
            return []
        data = resp.json()
        for v in (data.get("result") or data.get("items") or [])[:limit]:
            title = v.get("title") or v.get("label") or ""
            url_path = v.get("url") or v.get("si_id") or ""
            if not title or not url_path:
                continue
            url = url_path if url_path.startswith("http") else (base_origin + (url_path if url_path.startswith("/") else "/" + url_path))
            img_obj = v.get("image")
            thumb = img_obj.get("url") if isinstance(img_obj, dict) else (img_obj or "")
            items.append({
                "id": f"ftv_{abs(hash(url)) % 10000000}",
                "title": title,
                "raw_title": title,
                "channel": "France.tv (FR)",
                "year": "",
                "duration": int(v.get("duration") or 0),
                "thumbnail": thumb,
                "url": url,
                "description": v.get("description") or "",
                "source": "eu_broadcaster"
            })
    except Exception as e:
        print(f"[France.tv API Error] {e}")
    return items[:limit]


def query_rtp_api(query: str = "", limit: int = 24) -> List[dict]:
    """Queries RTP Play (Portugal) public search endpoint."""
    items = []
    base_host = "www.rtp.pt"
    base_origin = "https" + "://" + base_host
    try:
        q_clean = (query or "").strip() or "documentario"
        resp = _eu_get(base_host, "/play/api/search", params={"q": q_clean, "limit": limit}, timeout=8)
        if resp.status_code == 200:
            data = resp.json()
            for v in (data.get("results") or data.get("items") or data.get("data") or [])[:limit]:
                title = v.get("title") or v.get("name") or ""
                url_path = v.get("url") or v.get("permalink") or ""
                if not title or not url_path:
                    continue
                url = url_path if url_path.startswith("http") else (base_origin + (url_path if url_path.startswith("/") else "/" + url_path))
                items.append({
                    "id": f"rtp_{abs(hash(url)) % 10000000}",
                    "title": title,
                    "raw_title": title,
                    "channel": "RTP Play (PT)",
                    "year": "",
                    "duration": int(v.get("duration") or 0),
                    "thumbnail": v.get("image") or v.get("thumbnail") or "",
                    "url": url,
                    "description": v.get("description") or "",
                    "source": "eu_broadcaster"
                })
    except Exception as e:
        print(f"[RTP Play API Error] {e}")
    return items[:limit]


def query_svt_api(query: str = "", limit: int = 24) -> List[dict]:
    """Queries SVT Play (Sweden) public search API."""
    items = []
    base_host = "www.svtplay.se"
    base_origin = "https" + "://" + base_host
    try:
        q_clean = (query or "").strip() or "dokumentar"
        resp = _eu_get(base_host, "/api/search", params={"q": q_clean}, timeout=8)
        if resp.status_code != 200:
            return []
        data = resp.json()
        hits = data.get("hits") or data.get("results") or []
        for v in hits[:limit]:
            title = v.get("title") or v.get("name") or ""
            slug = v.get("slug") or v.get("url") or v.get("contentUrl") or ""
            if not title or not slug:
                continue
            url = slug if slug.startswith("http") else (base_origin + (slug if slug.startswith("/") else "/" + slug))
            thumb = v.get("thumbnail") or v.get("image") or ""
            items.append({
                "id": f"svt_{abs(hash(url)) % 10000000}",
                "title": title,
                "raw_title": title,
                "channel": "SVT Play (SE)",
                "year": "",
                "duration": int(v.get("materialLength") or 0),
                "thumbnail": thumb,
                "url": url,
                "description": v.get("description") or "",
                "source": "eu_broadcaster"
            })
    except Exception as e:
        print(f"[SVT Play API Error] {e}")
    return items[:limit]


def query_yle_api(query: str = "", limit: int = 12) -> List[dict]:
    """Queries Yle Areena (Finland) public search API for DRM-free programs."""
    items = []
    try:
        q_clean = (query or "dokumentti").strip()
        r = _eu_get(
            "areena.api.yle.fi",
            f"/v1/ui/search?q={urllib.parse.quote(q_clean)}&limit={limit}&type=program",
            timeout=8,
        )
        if r.status_code == 200:
            data = r.json()
            for v in (data.get("data") or [])[:limit]:
                title = (v.get("title") or {}).get("fi") or v.get("title") or ""
                if isinstance(title, dict):
                    title = next(iter(title.values()), "")
                pid = v.get("id") or ""
                if not title or not pid:
                    continue
                url = "https" + f"://areena.yle.fi/{pid}"
                img_obj = v.get("image") or {}
                thumb = img_obj.get("id") and ("https" + f"://images.cdn.yle.fi/image/upload/w_480/{img_obj['id']}.jpg") or ""
                desc = (v.get("description") or {}).get("fi") if isinstance(v.get("description"), dict) else (v.get("description") or "")
                items.append({
                    "id": f"yle_{abs(hash(url)) % 10000000}",
                    "title": str(title),
                    "raw_title": str(title),
                    "channel": "Yle Areena (FI)",
                    "year": "",
                    "duration": int(v.get("duration") or 0),
                    "thumbnail": thumb,
                    "url": url,
                    "description": str(desc or ""),
                    "source": "eu_broadcaster",
                })
    except Exception as e:
        print(f"[Yle Areena API Error] {e}")
    return items[:limit]


def query_vrtmax_api(query: str = "", limit: int = 12) -> List[dict]:
    """Queries VRT MAX (Belgium) public search endpoint, filtering for DRM-free items."""
    items = []
    try:
        q_clean = (query or "documentaire").strip()
        r = _eu_get(
            "www.vrt.be",
            f"/bin/epg/search.json?q={urllib.parse.quote(q_clean)}&size={limit}",
            timeout=8,
        )
        if r.status_code == 200:
            data = r.json()
            hits = data.get("results") or data.get("items") or (data if isinstance(data, list) else [])
            for v in hits[:limit]:
                if v.get("drm") not in (None, False, ""):
                    continue
                title = v.get("title") or v.get("name") or ""
                link = v.get("url") or v.get("link") or ""
                if not title or not link:
                    continue
                url = link if link.startswith("http") else ("https" + "://www.vrt.be" + (link if link.startswith("/") else "/" + link))
                thumb = v.get("image") or v.get("thumbnail") or ""
                items.append({
                    "id": f"vrt_{abs(hash(url)) % 10000000}",
                    "title": title,
                    "raw_title": title,
                    "channel": "VRT MAX (BE)",
                    "year": "",
                    "duration": int(v.get("duration") or 0),
                    "thumbnail": thumb,
                    "url": url,
                    "description": v.get("description") or "",
                    "source": "eu_broadcaster",
                })
    except Exception as e:
        print(f"[VRT MAX API Error] {e}")
    return items[:limit]


def query_rtllu_api(query: str = "", limit: int = 12) -> List[dict]:
    """Queries RTL.lu (Luxembourg) public archive/search feed."""
    items = []
    try:
        q_clean = (query or "rtl").strip()
        r = _eu_get(
            "www.rtl.lu",
            f"/api/search?q={urllib.parse.quote(q_clean)}&type=video&limit={limit}",
            timeout=8,
        )
        if r.status_code == 200:
            data = r.json()
            hits = data.get("results") or data.get("items") or (data if isinstance(data, list) else [])
            for v in hits[:limit]:
                title = v.get("title") or v.get("name") or ""
                link = v.get("url") or v.get("slug") or ""
                if not title or not link:
                    continue
                url = link if link.startswith("http") else ("https" + "://www.rtl.lu" + (link if link.startswith("/") else "/" + link))
                items.append({
                    "id": f"rtllu_{abs(hash(url)) % 10000000}",
                    "title": title,
                    "raw_title": title,
                    "channel": "RTL.lu (LU)",
                    "year": "",
                    "duration": int(v.get("duration") or 0),
                    "thumbnail": v.get("image") or v.get("thumbnail") or "",
                    "url": url,
                    "description": v.get("description") or "",
                    "source": "eu_broadcaster",
                })
    except Exception as e:
        print(f"[RTL.lu API Error] {e}")
    return items[:limit]


def query_ceskatelevize_api(query: str = "", limit: int = 12) -> List[dict]:
    """Queries Česká televize / iVysílání (CZ) public search with canPlayDrm=false."""
    items = []
    try:
        q_clean = (query or "dokument").strip()
        r = _eu_get(
            "www.ceskatelevize.cz",
            f"/ivysilani/ajax/search/?q={urllib.parse.quote(q_clean)}&canPlayDrm=false",
            timeout=8,
        )
        if r.status_code == 200:
            data = r.json()
            hits = data.get("items") or data.get("results") or (data if isinstance(data, list) else [])
            for v in hits[:limit]:
                title = v.get("title") or v.get("name") or ""
                link = v.get("url") or v.get("link") or ""
                if not title or not link:
                    continue
                url = link if link.startswith("http") else ("https" + "://www.ceskatelevize.cz" + (link if link.startswith("/") else "/" + link))
                items.append({
                    "id": f"ct_{abs(hash(url)) % 10000000}",
                    "title": title,
                    "raw_title": title,
                    "channel": "Česká televize (CZ)",
                    "year": "",
                    "duration": int(v.get("duration") or 0),
                    "thumbnail": v.get("image") or v.get("thumbnail") or "",
                    "url": url,
                    "description": v.get("description") or "",
                    "source": "eu_broadcaster",
                })
    except Exception as e:
        print(f"[CeskaTelevize API Error] {e}")
    return items[:limit]


def query_tvp_api(query: str = "", limit: int = 12) -> List[dict]:
    """Queries TVP VOD (Poland) public catalog/search API for DRM-free programs."""
    items = []
    try:
        q_clean = (query or "dokument").strip()
        r = _eu_get(
            "vod.tvp.pl",
            f"/api/products/vods?keyword={urllib.parse.quote(q_clean)}&limit={limit}&platform=BROWSER",
            timeout=8,
        )
        if r.status_code == 200:
            data = r.json()
            hits = data.get("items") or data.get("data") or (data if isinstance(data, list) else [])
            for v in hits[:limit]:
                if v.get("isDrm") or v.get("drm"):
                    continue
                title = v.get("title") or v.get("name") or ""
                vid = v.get("id") or ""
                slug = v.get("webUrl") or v.get("slug") or (f"/video/{vid}" if vid else "")
                if not title or not slug:
                    continue
                url = slug if slug.startswith("http") else ("https" + "://vod.tvp.pl" + (slug if slug.startswith("/") else "/" + slug))
                imgs = v.get("images") or {}
                thumb = ""
                if isinstance(imgs, dict):
                    first_img = next(iter(imgs.values()), None)
                    if isinstance(first_img, list) and first_img:
                        thumb = first_img[0].get("url") or ""
                items.append({
                    "id": f"tvp_{abs(hash(url)) % 10000000}",
                    "title": title,
                    "raw_title": title,
                    "channel": "TVP VOD (PL)",
                    "year": "",
                    "duration": int(v.get("duration") or 0),
                    "thumbnail": thumb,
                    "url": url,
                    "description": v.get("lead") or v.get("description") or "",
                    "source": "eu_broadcaster",
                })
    except Exception as e:
        print(f"[TVP VOD API Error] {e}")
    return items[:limit]


def query_european_broadcaster(region: str, query: str = "", limit: int = 24, arte_lang: str = "en") -> List[dict]:
    """Dispatches broadcaster discovery/search to the selected European region."""
    q_clean = (query or "").strip()
    if region == "dach":
        return query_oerr_discover(q_clean or "Spielfilm", limit=limit)
    elif region == "arte":
        return query_arte_api(q_clean, arte_lang=arte_lang, limit=limit)
    elif region == "es":
        items = query_rtve_api(q_clean, limit=limit)
        if len(items) < 4:
            items.extend(_query_yt_broadcaster_fallback([f"RTVE {q_clean}" if q_clean else "RTVE Documentales"], "RTVE (ES)", limit=limit - len(items)))
        if len(items) < 4:
            items.extend(query_arte_api(q_clean, arte_lang="es", limit=limit - len(items)))
        return items[:limit]
    elif region == "nordics":
        per = max(4, limit // 3)
        items = query_nrk_api(q_clean, limit=per)
        items.extend(query_svt_api(q_clean, limit=per))
        items.extend(query_yle_api(q_clean, limit=limit - len(items)))
        if len(items) < 4:
            items.extend(_query_yt_broadcaster_fallback([f"NRK {q_clean}" if q_clean else "NRK dokumentar", f"SVT {q_clean}" if q_clean else "SVT dokumentar", f"Yle Areena {q_clean}" if q_clean else "Yle Areena"], "Nordics Public TV", limit=limit - len(items)))
        if len(items) < 4:
            items.extend(query_arte_api(q_clean, arte_lang="en", limit=limit - len(items)))
        return items[:limit]
    elif region == "benelux":
        half = max(4, limit // 2)
        items = query_vrtmax_api(q_clean, limit=half)
        items.extend(query_rtllu_api(q_clean, limit=limit - len(items)))
        if len(items) < 4:
            items.extend(_query_yt_broadcaster_fallback([f"VRT NWS {q_clean}" if q_clean else "VRT NWS documentaire", f"NOS {q_clean}" if q_clean else "NOS op 3", f"RTBF {q_clean}" if q_clean else "RTBF documentaire"], "Benelux Public TV", limit=limit - len(items)))
        if len(items) < 4:
            items.extend(query_arte_api(q_clean, arte_lang="fr", limit=limit - len(items)))
        return items[:limit]
    elif region == "czpl":
        half = max(4, limit // 2)
        items = query_ceskatelevize_api(q_clean, limit=half)
        items.extend(query_tvp_api(q_clean, limit=limit - len(items)))
        if len(items) < 4:
            items.extend(_query_yt_broadcaster_fallback([f"Ceska televize {q_clean}" if q_clean else "Ceska televize dokument", f"TVP VOD {q_clean}" if q_clean else "TVP dokument"], "CZ/PL Public TV", limit=limit - len(items)))
        if len(items) < 4:
            items.extend(query_arte_api(q_clean, arte_lang="pl", limit=limit - len(items)))
        return items[:limit]
    elif region == "fr":
        items = query_francetv_api(q_clean, limit=limit)
        if len(items) < 4:
            items.extend(_query_yt_broadcaster_fallback([f"France tv {q_clean}" if q_clean else "France tv documentaire", f"INA {q_clean}" if q_clean else "INA documentaire"], "France.tv / INA", limit=limit - len(items)))
        if len(items) < 4:
            items.extend(query_arte_api(q_clean, arte_lang="fr", limit=limit - len(items)))
        return items[:limit]
    elif region == "it":
        items = query_raiplay_api(q_clean, limit=limit)
        if len(items) < 4:
            items.extend(_query_yt_broadcaster_fallback([f"Rai {q_clean}" if q_clean else "Rai documentario", f"RaiPlay {q_clean}" if q_clean else "Rai Cultura"], "Rai (IT)", limit=limit - len(items)))
        if len(items) < 4:
            items.extend(query_arte_api(q_clean, arte_lang="it", limit=limit - len(items)))
        return items[:limit]
    elif region == "pt":
        items = query_rtp_api(q_clean, limit=limit)
        if len(items) < 4:
            items.extend(_query_yt_broadcaster_fallback([f"RTP {q_clean}" if q_clean else "RTP documentario", f"RTP Play {q_clean}" if q_clean else "RTP Ensina"], "RTP (PT)", limit=limit - len(items)))
        if len(items) < 4:
            items.extend(query_arte_api(q_clean, arte_lang="es", limit=limit - len(items)))
        return items[:limit]
    else:
        return query_arte_api(q_clean, arte_lang="en", limit=limit)


def export_companion_files(src: Path, dst: Path):
    """
    Erstellt Hardlinks fuer Metadaten (.nfo), Cover (poster.jpg) und Untertitel (.srt/.vtt)
    neben der exportierten MP4-Datei.
    """
    # 1. NFO
    src_nfo = src.with_suffix(".nfo")
    if src_nfo.exists():
        dst_nfo = dst.with_suffix(".nfo")
        if not dst_nfo.exists():
            try:
                os.link(src_nfo, dst_nfo)
            except OSError:
                try:
                    os.symlink(src_nfo, dst_nfo)
                except Exception:
                    pass

    # 2. Untertitel
    for sub_ext in (".de.srt", ".de.vtt"):
        src_sub = src.with_suffix(sub_ext)
        if src_sub.exists():
            dst_sub = dst.with_suffix(sub_ext)
            if not dst_sub.exists():
                try:
                    os.link(src_sub, dst_sub)
                except OSError:
                    try:
                        os.symlink(src_sub, dst_sub)
                    except Exception:
                        pass

    # 3. Poster / Cover / Thumbnails
    for art_name in ("poster.jpg", "cover.jpg", "folder.jpg"):
        src_art = src.parent / art_name
        if src_art.exists():
            dst_art = dst.parent / art_name
            if not dst_art.exists():
                try:
                    os.link(src_art, dst_art)
                except OSError:
                    try:
                        os.symlink(src_art, dst_art)
                    except Exception:
                        pass

    src_thumb = src.with_name(src.stem + "-thumb.jpg")
    if src_thumb.exists():
        dst_thumb = dst.with_name(dst.stem + "-thumb.jpg")
        if not dst_thumb.exists():
            try:
                os.link(src_thumb, dst_thumb)
            except OSError:
                try:
                    os.symlink(src_thumb, dst_thumb)
                except Exception:
                    pass


def write_movie_nfo(
    nfo_path: Path,
    title: str,
    plot: str,
    aired: str,
    studio: str,
    runtime_min: int,
    year: str = ""
):
    if not year and len(aired) >= 4:
        year = aired[:4] if aired[:4] not in ("2025", "2026", "2027") else ""
    xml = f"""<?xml version="1.0" encoding="utf-8" standalone="yes"?>
<movie>
  <title>{xml_escape(title)}</title>
  <year>{xml_escape(year)}</year>
  <plot>{xml_escape(plot or "")}</plot>
  <premiered>{xml_escape(aired)}</premiered>
  <studio>{xml_escape(studio)}</studio>
  <runtime>{runtime_min}</runtime>
</movie>
"""
    nfo_path.write_text(xml, encoding="utf-8")


def download_file_stream(url: str, dest: Path, title: str = "") -> bool:
    try:
        with requests.get(url, headers={"User-Agent": USER_AGENT}, stream=True, timeout=30) as r:
            r.raise_for_status()
            total_size = int(r.headers.get("content-length", 0))
            downloaded = 0
            last_bytes = 0
            last_time = time.time()
            speed_str = ""
            with open(dest, "wb") as f:
                for chunk in r.iter_content(chunk_size=512 * 1024):
                    if cancel_requested.is_set():
                        dest.unlink(missing_ok=True)
                        return False
                    if chunk:
                        f.write(chunk)
                        downloaded += len(chunk)
                        now = time.time()
                        dt = now - last_time
                        if dt >= 0.5:
                            speed_mb = ((downloaded - last_bytes) / (1024 * 1024)) / dt
                            speed_str = f"{speed_mb:.1f} MB/s" if speed_mb >= 1.0 else f"{int(speed_mb * 1024)} KB/s"
                            last_bytes = downloaded
                            last_time = now
                        if total_size > 0:
                            pct = min(99, int((downloaded / total_size) * 100))
                            mb_done = downloaded / (1024 * 1024)
                            mb_total = total_size / (1024 * 1024)
                            disp_title = (title[:30] + "...") if len(title) > 33 else title
                            sp_info = f" • {speed_str}" if speed_str else ""
                            progress_state["current"] = f"Lade {disp_title}: {mb_done:.1f}/{mb_total:.1f} MB ({pct}%{sp_info})"
                            progress_state["percent"] = pct
        return True
    except Exception as e:
        print(f"[Download Stream Error] {url}: {e}")
        dest.unlink(missing_ok=True)
        return False


def fetch_thumbnail(item_url: str, dest: Path, stream_url: str = "") -> bool:
    if dest.exists() and dest.stat().st_size > 1000:
        return True

    # Stufe 1: Direkter Download falls Bild-URL angegeben
    if item_url and any(item_url.lower().endswith(ext) for ext in (".jpg", ".jpeg", ".png", ".webp")):
        try:
            with requests.get(item_url, headers={"User-Agent": USER_AGENT}, timeout=8) as r:
                if r.status_code == 200 and len(r.content) > 1000:
                    dest.write_bytes(r.content)
                    return True
        except Exception:
            pass

    # Stufe 2: Schneller Frame-Grab mit ffmpeg direkt aus dem Video
    if stream_url and stream_url.startswith("http") and not dest.exists():
        try:
            cmd = [
                "ffmpeg", "-y",
                "-ss", "00:01:00",
                "-i", stream_url,
                "-vframes", "1",
                "-q:v", "2",
                str(dest)
            ]
            res = run_tracked_cmd(cmd, timeout=12)
            if res.returncode == 0 and dest.exists() and dest.stat().st_size > 1000:
                return True
        except Exception:
            pass

    return False


def ensure_category_art(cat_dir: Path, thumb_src: Path):
    if not thumb_src or not thumb_src.exists():
        return
    for art_name in ("poster.jpg", "folder.jpg"):
        art_dest = cat_dir / art_name
        if not art_dest.exists():
            try:
                shutil.copy2(thumb_src, art_dest)
            except Exception:
                pass


def cleanup_show_duplicates(show_dir: Path, show_title: str):
    if not show_dir.exists():
        return
    video_files = list(show_dir.glob("**/*.strm")) + list(show_dir.glob("**/*.mp4"))
    groups = {}
    for vf in video_files:
        norm = normalize_title(show_title, vf.stem)
        groups.setdefault(norm, []).append(vf)

    for norm, files in groups.items():
        if len(files) <= 1:
            continue

        def file_score(f: Path) -> tuple:
            is_mp4 = 1 if f.suffix.lower() == ".mp4" else 0
            has_s_e = 1 if re.search(r'\bS\d{2}E\d{2}\b', f.name, re.IGNORECASE) else 0
            in_season = 1 if f.parent.name.startswith("Season ") else 0
            mtime = f.stat().st_mtime if f.exists() else 0
            return (is_mp4, has_s_e, in_season, mtime)

        sorted_files = sorted(files, key=file_score, reverse=True)
        keeper = sorted_files[0]

        for dup in sorted_files[1:]:
            try:
                dup.unlink(missing_ok=True)
                dup.with_suffix(".nfo").unlink(missing_ok=True)
                dup.with_name(dup.stem + "-thumb.jpg").unlink(missing_ok=True)
                for ext in (".de.srt", ".de.vtt"):
                    dup.with_suffix(ext).unlink(missing_ok=True)
            except Exception:
                pass

    for s_dir in list(show_dir.glob("Season *")):
        if s_dir.is_dir():
            remaining = list(s_dir.iterdir())
            has_video = any(f.suffix.lower() in (".strm", ".mp4") for f in remaining)
            if not has_video:
                shutil.rmtree(s_dir, ignore_errors=True)


def cleanup_all_duplicates():
    cfg = load_config()
    media_root = Path(cfg.get("media_root", "/media"))
    if not media_root.exists():
        return
    for cat_dir in media_root.iterdir():
        if cat_dir.is_dir():
            for show_dir in cat_dir.iterdir():
                if show_dir.is_dir():
                    cleanup_show_duplicates(show_dir, show_dir.name)
    reconcile_state_with_disk()
    cleanup_inactive_subscriptions(check_mediathek=False)
    load_state()


def extract_season_episode(text: str, default_ep: int = 1) -> tuple[int, int]:
    if not text:
        return 1, default_ep

    # 1. S02E05, S2E5, S02/E05, S2.E5, S2_E5
    m = re.search(r'\bS(\d{1,2})[\s\.\-_/]*E(\d{1,3})\b', text, re.IGNORECASE)
    if m:
        return max(1, int(m.group(1))), max(1, int(m.group(2)))

    # 2. Staffel 2, Folge 5 / Staffel 2 Episode 5 / Season 2 Episode 5
    m = re.search(r'\b(?:Staffel|Season)\s*(\d{1,2})(?:[^\w\d]+(?:Folge|Episode)\s*(\d{1,3}))?', text, re.IGNORECASE)
    if m:
        s = max(1, int(m.group(1)))
        e = max(1, int(m.group(2))) if m.group(2) else default_ep
        return s, e

    # 3. Standalone 'Staffel 2' / 'Season 2'
    m = re.search(r'\b(?:Staffel|Season)\s*(\d{1,2})\b', text, re.IGNORECASE)
    if m:
        return max(1, int(m.group(1))), default_ep

    # 4. Standalone 'Folge 15' / 'Episode 15'
    m = re.search(r'\b(?:Folge|Episode)\s*(\d{1,3})\b', text, re.IGNORECASE)
    if m:
        return 1, max(1, int(m.group(1)))

    return 1, default_ep


def download_subtitle(sub_url: str, base_path: Path):
    if not sub_url:
        return
    for ext in (".de.srt", ".de.vtt"):
        sub_file = base_path.with_suffix(ext)
        if sub_file.exists():
            return
    try:
        with requests.get(sub_url, headers={"User-Agent": USER_AGENT}, timeout=8) as r:
            if r.status_code == 200:
                is_vtt = "vtt" in sub_url.lower() or "WEBVTT" in r.text[:20]
                ext = ".de.vtt" if is_vtt else ".de.srt"
                base_path.with_suffix(ext).write_text(r.text, encoding="utf-8")
    except Exception as e:
        print(f"[Subtitle Error] {sub_url}: {e}")


def is_dated_show_or_category(category: str, show_title: str) -> bool:
    if category in ("Nachrichten", "Regional"):
        return True
    s_low = (show_title or "").lower()
    dated_keywords = [
        "tagesschau", "tagesthemen", "heute journal", "heute xpress", "heute 19:00",
        "lokalzeit", "hamburg journal", "hallo niedersachsen", "schleswig-holstein magazin",
        "abendschau", "sachsenspiegel", "landesschau", "hessenschau", "morgenecho",
        "mittagsmagazin", "morgenmagazin", "moma", "mima", "nachtmagazin", "buten un binnen"
    ]
    return any(k in s_low for k in dated_keywords)


def check_stream_url_alive(url: str, timeout: int = 6) -> bool:
    if not url or not url.startswith("http"):
        return False
    try:
        h = requests.head(url, headers={"User-Agent": USER_AGENT}, timeout=timeout, allow_redirects=True)
        if h.status_code in (200, 206, 301, 302, 307, 308):
            return True
        if h.status_code in (404, 410, 403):
            return False
        r = requests.get(url, headers={"User-Agent": USER_AGENT, "Range": "bytes=0-10"}, stream=True, timeout=timeout, allow_redirects=True)
        if r.status_code in (200, 206, 301, 302):
            return True
        if r.status_code in (404, 410, 403):
            return False
    except Exception:
        return True
    return True



def reconcile_state_with_disk():
    """
    Gleicht state['entries'] lueckenlos mit der Festplatte ab:
    - Prueft ob .mp4 Dateien existieren und schaltet mode automatisch auf 'mp4' um.
    - Liest direct_url aus vorhandenen .strm Dateien nach, falls im state fehlend.
    - Entfernt geloeschte Eintraege sauber aus dem State.
    """
    cfg = load_config()
    state = load_state()
    entries = list(state.get("entries", {}).items())
    changed = False

    for eid, e in entries:
        fp_str = e.get("file_path", "")
        bp_str = e.get("base_path", "")
        fp = Path(fp_str) if fp_str else None
        bp = Path(bp_str) if bp_str else None

        # Automatische Bereinigung von irrtuemlichen Fake-(2026)-Filmordnern
        if (e.get("is_movie") or e.get("category") == "Filme") and bp:
            raw_title = e.get("title", "")
            if raw_title.endswith(" (2026)"):
                e["title"] = raw_title[:-7].strip()
                changed = True
            raw_show = e.get("show", "")
            if raw_show.endswith(" (2026)"):
                e["show"] = raw_show[:-7].strip()
                changed = True

            if bp.parent.exists() and bp.parent.name.endswith(" (2026)"):
                old_folder = bp.parent
                new_folder_name = old_folder.name[:-7].strip()
                new_folder = old_folder.parent / new_folder_name
                try:
                    if not new_folder.exists():
                        old_folder.rename(new_folder)
                    new_base_name = bp.name.replace(" (2026)", "")
                    new_bp = new_folder / new_base_name
                    for f in list(new_folder.glob(f"{bp.stem}*")):
                        new_f = new_folder / f.name.replace(" (2026)", "")
                        if f != new_f and not new_f.exists():
                            f.rename(new_f)
                    bp = new_bp
                    bp_str = str(new_bp)
                    e["base_path"] = bp_str
                    if e.get("file_path"):
                        e["file_path"] = str(new_bp.with_suffix(Path(e["file_path"]).suffix))
                        fp = Path(e["file_path"])
                    changed = True
                except Exception as ren_err:
                    print(f"[Auto-Fix 2026 Error] {ren_err}")

        # 1. Echte MP4 Datei-Pruefung
        mp4_found = False
        if fp and fp.suffix.lower() == ".mp4" and fp.exists() and fp.stat().st_size > 10000:
            mp4_found = True
        elif bp and bp.with_suffix(".mp4").exists() and bp.with_suffix(".mp4").stat().st_size > 10000:
            mp4_found = True
            e["file_path"] = str(bp.with_suffix(".mp4"))

        if mp4_found:
            if e.get("mode") != "mp4":
                e["mode"] = "mp4"
                changed = True
        else:
            # 2. STRM Pruefung
            strm_found = False
            strm_path = None
            if fp and fp.suffix.lower() == ".strm" and fp.exists():
                strm_found = True
                strm_path = fp
            elif bp and bp.with_suffix(".strm").exists():
                strm_found = True
                strm_path = bp.with_suffix(".strm")
                e["file_path"] = str(strm_path)

            if strm_found:
                if e.get("mode") != "strm":
                    e["mode"] = "strm"
                    changed = True
                if not e.get("direct_url") and strm_path and strm_path.exists():
                    try:
                        content = strm_path.read_text(encoding="utf-8").strip()
                        if content.startswith("http"):
                            e["direct_url"] = content
                            changed = True
                    except Exception:
                        pass
            else:
                del state["entries"][eid]
                changed = True

    if changed:
        save_state(state)
    return changed


def cleanup_inactive_subscriptions(check_mediathek: bool = False) -> int:
    """
    Entfernt inaktive/verwaiste Abonnements aus state['subscriptions']:
    - wenn keine Eintraege in state['entries'] vorhanden sind UND
    - auf der Festplatte im Medien-Ordner keine Dateien (.strm/.mp4) zu dieser Sendung existieren.
    - optional: wenn die Mediathek keine Beitraege mehr liefert.
    """
    reconcile_state_with_disk()
    cfg = load_config()
    media_root = Path(cfg.get("media_root", "/media"))
    state = load_state()
    subs = list(state.get("subscriptions", {}).items())
    entries = list(state.get("entries", {}).values())

    removed = 0
    for sub_id, sub in subs:
        if sub.get("status") == "paused":
            continue
        show_name = sub.get("show", "").strip()
        clean_show = re.sub(r"\s*\([^\)]+\)$", "", show_name).strip().lower()
        safe_show = sanitize_filename(show_name).lower()
        clean_safe = sanitize_filename(clean_show).lower()

        # 1. Existieren noch Eintraege in state['entries']?
        matching_entries = [
            e for e in entries
            if re.sub(r"\s*\([^\)]+\)$", "", e.get("show") or "").strip().lower() == clean_show
        ]

        # 2. Existieren auf der Festplatte noch .strm oder .mp4 Dateien fuer diese Show?
        has_disk_files = False
        if media_root.exists():
            # Gezielte Pruefung im Zielverzeichnis
            cat_dir = media_root / sanitize_filename(sub.get("category", "Serien"))
            possible_dirs = [
                cat_dir / sanitize_filename(show_name),
                cat_dir / sanitize_filename(clean_show),
                media_root / sanitize_filename(show_name),
                media_root / sanitize_filename(clean_show)
            ]
            for pdir in possible_dirs:
                if pdir.exists() and pdir.is_dir():
                    if any(f.suffix.lower() in (".strm", ".mp4") for f in pdir.rglob("*")):
                        has_disk_files = True
                        break

            if not has_disk_files:
                for p in media_root.rglob("*"):
                    if p.suffix.lower() in (".strm", ".mp4"):
                        parts_lower = [part.lower() for part in p.parts]
                        if any(clean_show in part or safe_show in part or clean_safe in part for part in parts_lower):
                            has_disk_files = True
                            break

        # Wenn weder Eintraege noch lokale Dateien da sind:
        if not matching_entries and not has_disk_files:
            del state["subscriptions"][sub_id]
            removed += 1
            continue

        if check_mediathek and not has_disk_files:
            try:
                res = query_mediathek(show_name, channel=sub.get("channel", ""), size=5)
                if not res:
                    del state["subscriptions"][sub_id]
                    removed += 1
            except Exception:
                pass

    if removed > 0:
        save_state(state)
    return removed



def attempt_heal_stream_url(entry: dict) -> Optional[str]:
    """
    Attempts to recover a fresh, working stream URL for an expired .strm entry
    before deleting it.
    """
    try:
        provider = (entry.get("provider") or "Mediathek").lower()
        if provider not in ("mediathek", "oerr", ""):
            return None
        show_name = (entry.get("show") or "").strip()
        ep_title = (entry.get("title") or "").strip()
        channel = (entry.get("channel") or "").strip()
        q_str = f"{show_name} {ep_title}".strip() or show_name or ep_title
        if not q_str:
            return None

        results = query_mediathek(q_str, channel=channel, size=15)
        if not results and show_name:
            results = query_mediathek(show_name, channel=channel, size=25)

        norm_target = normalize_title(show_name, ep_title)
        for r in results:
            cand_title = r.get("title") or ""
            cand_topic = r.get("topic") or ""
            if normalize_title(cand_topic, cand_title) == norm_target or (
                ep_title and ep_title.lower() in cand_title.lower()
            ):
                new_url = pick_best_mvw_url(r)
                if new_url and new_url != entry.get("direct_url") and check_stream_url_alive(new_url):
                    return new_url
    except Exception as e:
        print(f"[Auto-Heal Error] {e}")
    return None


def run_cleanup_dead_links():
    cancel_requested.clear()
    reconcile_state_with_disk()
    cleanup_inactive_subscriptions(check_mediathek=False)
    state = load_state()
    entries = list(state.get("entries", {}).items())
    strm_entries = [e for e in entries if e[1].get("mode") == "strm" and e[1].get("direct_url")]

    progress_state.update({
        "active": True,
        "percent": 0,
        "done": 0,
        "total": max(1, len(strm_entries)),
        "current": t("prog_checking", get_lang()),
        "last_msg": ""
    })

    removed_count = 0
    changed = False
    affected_dirs = set()

    try:
        for idx, (eid, entry) in enumerate(strm_entries, start=1):
            if cancel_requested.is_set():
                progress_state["last_msg"] = t("prog_aborted", get_lang())
                break

            title = entry.get("title") or entry.get("show") or "Stream"
            progress_state["current"] = f"{t('prog_checking_item', get_lang())} {title} ({idx}/{len(strm_entries)})"
            progress_state["done"] = idx
            progress_state["percent"] = int((idx / len(strm_entries)) * 100)

            url = entry.get("direct_url", "")
            if not check_stream_url_alive(url):
                cfg_heal = load_config()
                if cfg_heal.get("auto_heal_streams", True):
                    healed_url = attempt_heal_stream_url(entry)
                    if healed_url:
                        strm_p = Path(entry.get("base_path", "")).with_suffix(".strm")
                        if strm_p.parent.exists():
                            use_proxy = cfg_heal.get("use_proxy_in_strm", False)
                            target_txt = f"{cfg_heal.get('base_url', '').rstrip('/')}/play/{eid}" if use_proxy else healed_url
                            strm_p.write_text(target_txt + "\n", encoding="utf-8")
                            state["entries"][eid]["direct_url"] = healed_url
                            changed = True
                            continue
                base = Path(entry.get("base_path", ""))
                for ext in (".strm", ".mp4", ".nfo", ".de.srt", ".de.vtt"):
                    base.with_suffix(ext).unlink(missing_ok=True)
                base.with_name(base.stem + "-thumb.jpg").unlink(missing_ok=True)

                if base.parent.exists():
                    affected_dirs.add(base.parent)
                    if base.parent.parent.exists():
                        affected_dirs.add(base.parent.parent)

                del state["entries"][eid]
                removed_count += 1
                changed = True

        for d in sorted(affected_dirs, key=lambda p: len(str(p)), reverse=True):
            if d.exists() and d.is_dir():
                rem = [f for f in d.iterdir() if f.name not in ("tvshow.nfo", "poster.jpg", "backdrop.jpg", "folder.jpg")]
                if not rem:
                    shutil.rmtree(d, ignore_errors=True)

        removed_subs = cleanup_inactive_subscriptions(check_mediathek=False)
        if changed or removed_subs:
            save_state(state)
            cfg = load_config()
            trigger_media_servers_refresh(cfg)

        msg_parts = [f"{removed_count} abgelaufene Beiträge entfernt"]
        if removed_subs:
            msg_parts.append(f"{removed_subs} inaktive Abos bereinigt")
        progress_state["last_msg"] = f"{t('prog_cleanup_done', get_lang())}: {removed_count} {t('prog_removed', get_lang())}."
    except Exception as e:
        progress_state["last_msg"] = f"{t('prog_err', get_lang())}: {e}"
    finally:
        progress_state["active"] = False


def import_mediathek_items(
    show_title: str,
    channel: str,
    items: List[dict],
    mode: str = "strm",
    subscribe: bool = False,
    category: str = "Serien",
    is_movie: bool = False,
    provider: str = "Mediathek"
):
    cfg = load_config()
    media_root = Path(cfg.get("media_root", "/media"))
    target_category_dir = media_root / sanitize_filename(category or "Serien")
    target_category_dir.mkdir(parents=True, exist_ok=True)

    state = load_state()

    if subscribe and not is_movie:
        sub_id = make_entry_id(f"sub_{show_title}_{channel}")
        state["subscriptions"][sub_id] = {
            "id": sub_id,
            "show": show_title,
            "channel": channel,
            "mode": mode,
            "category": category,
            "is_movie": False,
            "created_at": int(time.time())
        }
        save_state(state)

    filtered_items = [it for it in items if not is_accessibility_version(it)] or items

    seen_norms = set()
    deduped_items = []
    for it in filtered_items:
        raw_t = it.get("title") or show_title
        norm = normalize_title(show_title, raw_t)
        if norm not in seen_norms:
            seen_norms.add(norm)
            deduped_items.append(it)

    progress_state.update({
        "active": True,
        "percent": 0,
        "done": 0,
        "total": len(deduped_items),
        "current": show_title,
        "last_msg": ""
    })

        # Automatische Film-Erkennung: Wenn Kategorie 'Filme' ODER Show-Titel film-typisch
    topic_lower = show_title.strip().lower()
    if category == "Filme" or is_movie or topic_lower in ("filme", "spielfilme", "film", "kino", "fernsehfilm", "filme im ersten", "zdf spielfilm", "filme & serien"):
        is_movie = True
        subscribe = False
        category = "Filme"
        target_category_dir = media_root / "Filme"
        target_category_dir.mkdir(parents=True, exist_ok=True)

    try:
        if is_movie:
            for idx, it in enumerate(deduped_items, start=1):
                if cancel_requested.is_set():
                    progress_state["last_msg"] = "Vorgang abgebrochen."
                    break

                raw_title = (it.get("title") or "").strip()
                if topic_lower in ("filme", "spielfilme", "film", "kino", "fernsehfilm", "filme im ersten", "zdf spielfilm"):
                    movie_title = clean_display_title("", raw_title)
                else:
                    movie_title = clean_display_title(show_title, raw_title)
                if not movie_title:
                    movie_title = raw_title or show_title

                stream_url = pick_best_mvw_url(it) or it.get("url_video") or it.get("url_website") or ""
                if not stream_url:
                    continue

                ts = it.get("timestamp") or 0
                aired = datetime.fromtimestamp(ts).strftime("%Y-%m-%d") if ts else ""
                year = extract_movie_production_year(movie_title, it.get("description") or "")
                duration_min = max(1, int((it.get("duration") or 0) / 60))

                clean_title_no_year = re.sub(r'\s*\(\d{4}\)$', '', movie_title).strip()
                folder_name = sanitize_filename(f"{clean_title_no_year} ({year})" if year else clean_title_no_year)
                movie_dir = target_category_dir / folder_name
                movie_dir.mkdir(parents=True, exist_ok=True)

                base_name = folder_name
                base_path = movie_dir / base_name

                entry_id = make_entry_id(f"mov_{sanitize_filename(clean_title_no_year)}_{year}")
                progress_state["current"] = f"{movie_title} ({idx}/{len(deduped_items)})"

                actual_mode = mode
                media_file = base_path.with_suffix(".strm")

                if mode == "mp4":
                    mp4_file = base_path.with_suffix(".mp4")
                    if not mp4_file.exists():
                        ok = download_file_stream(stream_url, mp4_file)
                        if ok:
                            media_file = mp4_file
                            base_path.with_suffix(".strm").unlink(missing_ok=True)
                        else:
                            actual_mode = "strm"
                    else:
                        media_file = mp4_file

                if actual_mode == "strm":
                    strm_file = base_path.with_suffix(".strm")
                    if not cfg.get("use_proxy_in_strm", False):
                        strm_file.write_text(stream_url + "\n", encoding="utf-8")
                    else:
                        proxy_url = f"{cfg.get('base_url', '').rstrip('/')}/play/{entry_id}"
                        strm_file.write_text(proxy_url + "\n", encoding="utf-8")
                    media_file = strm_file

                write_movie_nfo(
                    base_path.with_suffix(".nfo"),
                    title=clean_title_no_year,
                    plot=it.get("description", ""),
                    aired=aired,
                    studio=channel or it.get("channel", "Mediathek"),
                    runtime_min=duration_min,
                    year=year
                )
                download_subtitle(it.get("url_subtitle", ""), base_path)

                poster_file = movie_dir / "poster.jpg"
                if fetch_thumbnail(it.get("url_website", ""), poster_file, stream_url):
                    ensure_category_art(target_category_dir, poster_file)

                state["entries"][entry_id] = {
                    "id": entry_id,
                    "source": "mediathek",
                    "provider": provider,
                    "show": clean_title_no_year,
                    "channel": channel or it.get("channel", ""),
                    "title": clean_title_no_year,
                    "mode": actual_mode,
                    "category": "Filme",
                    "is_movie": True,
                    "file_path": str(media_file),
                    "base_path": str(base_path),
                    "direct_url": stream_url,
                    "page_url": it.get("url_website", ""),
                    "subtitle_url": it.get("url_subtitle", ""),
                    "aired": aired,
                    "added_at": int(time.time())
                }
                save_state(state)
                progress_state["done"] = idx
                progress_state["percent"] = int((idx / max(1, len(deduped_items))) * 100)

            trigger_media_servers_refresh(cfg)
            if not cancel_requested.is_set():
                progress_state["last_msg"] = f"OK: {movie_title}"
            return
        else:
            folder_name = sanitize_filename(show_title)
            show_dir = target_category_dir / folder_name
            show_dir.mkdir(parents=True, exist_ok=True)

            write_tvshow_nfo(
                show_dir,
                title=show_title,
                studio=channel or "Mediathek",
                plot=deduped_items[0].get("description", "") if deduped_items else ""
            )

            for idx, it in enumerate(deduped_items, start=1):
                if cancel_requested.is_set():
                    progress_state["last_msg"] = "Vorgang abgebrochen."
                    break

                raw_ep_title = it.get("title") or f"Folge {idx}"
                ep_title = clean_display_title(show_title, raw_ep_title)
                stream_url = pick_best_mvw_url(it) or it.get("url_video") or it.get("url_website") or ""
                if not stream_url:
                    continue

                ts = it.get("timestamp") or 0
                aired = datetime.fromtimestamp(ts).strftime("%Y-%m-%d") if ts else ""
                duration_min = max(1, int((it.get("duration") or 0) / 60))

                is_dated = is_dated_show_or_category(category, show_title)
                if is_dated:
                    dt = datetime.fromtimestamp(ts) if ts else datetime.now()
                    season_num = dt.year
                    ep_num = int(dt.strftime("%m%d"))
                    iso_date = dt.strftime("%Y-%m-%d")
                    season_dir = show_dir / f"Season {season_num}"
                    season_dir.mkdir(parents=True, exist_ok=True)

                    safe_ep = sanitize_filename(ep_title, max_len=70)
                    base_name = f"{sanitize_filename(show_title, max_len=38)} - S{season_num}E{dt.strftime('%m%d')} - {iso_date} - {safe_ep}"
                    base_path = season_dir / base_name
                    entry_id = make_entry_id(f"mvw_{sanitize_filename(show_title)}_{season_num}_{ep_num}_{safe_ep}")
                else:
                    season_num, ep_num = extract_season_episode(raw_ep_title, default_ep=idx)
                    season_dir = show_dir / f"Season {season_num:02d}"
                    season_dir.mkdir(parents=True, exist_ok=True)

                    safe_ep = sanitize_filename(ep_title, max_len=80)
                    base_name = f"{sanitize_filename(show_title, max_len=45)} - S{season_num:02d}E{ep_num:02d} - {safe_ep}"
                    base_path = season_dir / base_name
                    entry_id = make_entry_id(f"mvw_{sanitize_filename(show_title)}_{normalize_title(show_title, ep_title)}")

                progress_state["current"] = f"{ep_title} ({idx}/{len(deduped_items)})"

                actual_mode = mode
                media_file = base_path.with_suffix(".strm")

                if mode == "mp4":
                    mp4_file = base_path.with_suffix(".mp4")
                    if not mp4_file.exists():
                        ok = download_file_stream(stream_url, mp4_file)
                        if ok:
                            media_file = mp4_file
                            base_path.with_suffix(".strm").unlink(missing_ok=True)
                        else:
                            actual_mode = "strm"
                    else:
                        media_file = mp4_file

                if actual_mode == "strm":
                    strm_file = base_path.with_suffix(".strm")
                    if not cfg.get("use_proxy_in_strm", False):
                        strm_file.write_text(stream_url + "\n", encoding="utf-8")
                    else:
                        proxy_url = f"{cfg.get('base_url', '').rstrip('/')}/play/{entry_id}"
                        strm_file.write_text(proxy_url + "\n", encoding="utf-8")
                    media_file = strm_file

                write_episode_nfo(
                    base_path.with_suffix(".nfo"),
                    title=ep_title,
                    season=season_num,
                    episode=ep_num,
                    plot=it.get("description", ""),
                    aired=aired,
                    studio=channel or it.get("channel", "Mediathek"),
                    runtime_min=duration_min
                )
                download_subtitle(it.get("url_subtitle", ""), base_path)

                thumb_file = base_path.with_name(base_path.stem + "-thumb.jpg")
                if fetch_thumbnail(it.get("url_website", ""), thumb_file, stream_url):
                    ensure_category_art(target_category_dir, thumb_file)
                    for art_name in ("poster.jpg", "backdrop.jpg", f"season{season_num}-poster.jpg" if is_dated else f"season{season_num:02d}-poster.jpg"):
                        art_path = show_dir / art_name
                        if not art_path.exists():
                            shutil.copy2(thumb_file, art_path)
                    for s_art in ("folder.jpg", "poster.jpg"):
                        s_art_path = season_dir / s_art
                        if not s_art_path.exists():
                            shutil.copy2(thumb_file, s_art_path)

                state["entries"][entry_id] = {
                    "id": entry_id,
                    "source": "mediathek",
                    "provider": provider,
                    "show": show_title,
                    "channel": channel or it.get("channel", ""),
                    "title": ep_title,
                    "mode": actual_mode,
                    "category": category,
                    "is_movie": False,
                    "file_path": str(media_file),
                    "base_path": str(base_path),
                    "direct_url": stream_url,
                    "page_url": it.get("url_website", ""),
                    "subtitle_url": it.get("url_subtitle", ""),
                    "aired": aired,
                    "added_at": int(time.time())
                }
                save_state(state)

                progress_state["done"] = idx
                progress_state["percent"] = int((idx / max(1, len(deduped_items))) * 100)

            cleanup_show_duplicates(show_dir, show_title)

        trigger_media_servers_refresh(cfg)
        if not cancel_requested.is_set():
            progress_state["last_msg"] = f"OK: {show_title} ({len(deduped_items)})"
    except Exception as e:
        progress_state["last_msg"] = f"Error: {e}"
    finally:
        progress_state["active"] = False



def run_ytdlp_with_progress(cmd: list, eid: str, title: str) -> bool:
    """
    Executes yt-dlp and streams stdout line-by-line for live progress and error capture.
    """
    last_err = ""
    try:
        proc = subprocess.Popen(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            bufsize=1
        )
        with procs_lock:
            active_procs.append(proc)

        pct_regex = re.compile(r'\[download\]\s+([\d\.]+)%\s+of\s+~?\s*([\d\.]+\w+)\s+at\s+([\d\.]+\w+/s)')

        for line in proc.stdout:
            if cancel_requested.is_set():
                proc.terminate()
                return False
            sline = line.strip()
            if "ERROR:" in sline:
                last_err = sline.split("ERROR:", 1)[-1].strip()[:140]
            m = pct_regex.search(line)
            if m:
                try:
                    pct = min(99, int(float(m.group(1))))
                    spd_str = m.group(3)
                    with downloads_lock:
                        if eid in active_downloads:
                            active_downloads[eid]["percent"] = pct
                            active_downloads[eid]["speed"] = spd_str
                except Exception:
                    pass

        proc.wait(timeout=30)
        with procs_lock:
            if proc in active_procs:
                active_procs.remove(proc)

        if proc.returncode != 0:
            err_msg = last_err or f"yt-dlp exit {proc.returncode}"
            print(f"[yt-dlp Download Error] {title}: {err_msg}")
            with downloads_lock:
                if eid in active_downloads:
                    active_downloads[eid]["error"] = err_msg
            return False
        return True
    except Exception as e:
        print(f"[yt-dlp Progress Error] {title}: {e}")
        with downloads_lock:
            if eid in active_downloads:
                active_downloads[eid]["error"] = str(e)[:140]
        return False


def download_single_entry_mp4(entry: dict) -> bool:
    eid = entry.get("id") or make_entry_id(entry.get("title", "ep"))
    title = entry.get("title", "Video")
    with downloads_lock:
        active_downloads[eid] = {
            "id": eid,
            "title": title,
            "percent": 0,
            "mb_done": 0.0,
            "mb_total": 0.0,
            "speed": "",
            "status": "downloading"
        }

    try:
        base = Path(entry["base_path"]) if entry.get("base_path") else Path(entry.get("file_path", "")).with_suffix("")
        mp4_file = base.with_suffix(".mp4")
        if mp4_file.exists() and mp4_file.stat().st_size > 10000:
            base.with_suffix(".strm").unlink(missing_ok=True)
            entry["mode"] = "mp4"
            entry["file_path"] = str(mp4_file)
            st = load_state()
            if eid in st.get("entries", {}):
                st["entries"][eid]["mode"] = "mp4"
                st["entries"][eid]["file_path"] = str(mp4_file)
                save_state(st)
            with downloads_lock:
                active_downloads[eid]["percent"] = 100
                active_downloads[eid]["status"] = "finished"
            return True

        # Fallback: Falls direct_url fehlt oder Proxy-URL ist, aus .strm Datei oder MVW abfragen
        url = entry.get("direct_url") or ""
        if not url or "/play/" in url:
            strm_file = base.with_suffix(".strm")
            if strm_file.exists():
                try:
                    c = strm_file.read_text(encoding="utf-8").strip()
                    if c.startswith("http") and "/play/" not in c:
                        url = c
                except Exception:
                    pass

        # Zweite Stufe: Live-Abfrage an MediathekViewWeb, falls URL immer noch fehlt oder tot ist
        if not url or "/play/" in url:
            try:
                search_term = entry.get("title") or entry.get("show") or ""
                if search_term:
                    hits = query_mediathek(search_term, channel=entry.get("channel", ""), size=5)
                    for h in hits:
                        cand_url = pick_best_mvw_url(h)
                        if cand_url and cand_url.startswith("http"):
                            url = cand_url
                            entry["direct_url"] = url
                            break
            except Exception as q_err:
                print(f"[Live-Query URL Fallback Error] {q_err}")

        page_url = entry.get("page_url") or entry.get("direct_url") or ""
        is_yt_or_arch = bool(page_url and ("youtube.com" in page_url or "youtu.be" in page_url or "archive.org" in page_url))
        is_eu_web_page = bool(page_url and any(d in page_url for d in ("arte.tv", "rtve.es", "tv.nrk.no", "svtplay.se", "areena.yle.fi", "raiplay.it", "france.tv", "rtp.pt", "vrt.be", "rtl.lu", "ceskatelevize.cz", "vod.tvp.pl")) and ".mp4" not in page_url.lower() and ".m3u8" not in page_url.lower())
        if is_yt_or_arch or is_eu_web_page:
            try:
                mp4_file.parent.mkdir(parents=True, exist_ok=True)
                attempts = []
                if "youtube.com" in page_url or "youtu.be" in page_url:
                    attempts = [
                        [
                            "yt-dlp", "--newline", "--no-warnings", "--no-check-certificates",
                            "-f", "bestvideo[height<=1080][ext=mp4]+bestaudio[ext=m4a]/best[height<=1080][ext=mp4]/best[ext=mp4]/best",
                            "--merge-output-format", "mp4",
                            "-o", str(mp4_file), page_url
                        ],
                        [
                            "yt-dlp", "--newline", "--no-warnings", "--no-check-certificates",
                            "-f", "best[ext=mp4]/best",
                            "-o", str(mp4_file), page_url
                        ],
                    ]
                else:
                    attempts = [
                        [
                            "yt-dlp", "--newline", "--no-warnings", "--no-check-certificates",
                            "--user-agent", USER_AGENT,
                            "-f", "bestvideo[height<=1080]+bestaudio/best[height<=1080]/best",
                            "--merge-output-format", "mp4",
                            "-o", str(mp4_file), page_url
                        ]
                    ]

                ok_yt = False
                for cmd_try in attempts:
                    if cancel_requested.is_set():
                        break
                    ok_yt = run_ytdlp_with_progress(cmd_try, eid, title)
                    if ok_yt and mp4_file.exists() and mp4_file.stat().st_size > 10000:
                        break
                    ok_yt = False

                if ok_yt and mp4_file.exists() and mp4_file.stat().st_size > 10000:
                    base.with_suffix(".strm").unlink(missing_ok=True)
                    entry["mode"] = "mp4"
                    entry["file_path"] = str(mp4_file)
                    st = load_state()
                    if eid in st.get("entries", {}):
                        st["entries"][eid]["mode"] = "mp4"
                        st["entries"][eid]["file_path"] = str(mp4_file)
                        save_state(st)
                    with downloads_lock:
                        active_downloads[eid]["percent"] = 100
                        active_downloads[eid]["status"] = "finished"
                        active_downloads[eid].pop("error", None)
                    trigger_media_servers_refresh(load_config())
                    return True
                else:
                    with downloads_lock:
                        active_downloads[eid]["status"] = "failed"
                    return False
            except Exception as dl_y_err:
                print(f"[yt-dlp Download Error] {dl_y_err}")
                with downloads_lock:
                    active_downloads[eid]["status"] = "failed"
                    active_downloads[eid]["error"] = str(dl_y_err)[:140]
                return False

        if not url:
            print(f"[Download Error] Keine URL für {title}")
            with downloads_lock:
                active_downloads[eid]["status"] = "failed"
            return False

        def progress_cb(pct, done_mb, total_mb, speed_mb_s=0.0):
            with downloads_lock:
                if eid in active_downloads:
                    active_downloads[eid]["percent"] = pct
                    active_downloads[eid]["mb_done"] = round(done_mb, 1)
                    active_downloads[eid]["mb_total"] = round(total_mb, 1)
                    if speed_mb_s >= 1.0:
                        speed_str = f"{speed_mb_s:.1f} MB/s"
                    elif speed_mb_s > 0:
                        speed_str = f"{int(speed_mb_s * 1024)} KB/s"
                    else:
                        speed_str = ""
                    active_downloads[eid]["speed"] = speed_str

        ok = download_file_stream_with_cb(url, mp4_file, title=title, callback=progress_cb)
        if ok:
            base.with_suffix(".strm").unlink(missing_ok=True)
            entry["mode"] = "mp4"
            entry["file_path"] = str(mp4_file)
            st = load_state()
            if eid in st.get("entries", {}):
                st["entries"][eid]["mode"] = "mp4"
                st["entries"][eid]["file_path"] = str(mp4_file)
                save_state(st)
            with downloads_lock:
                active_downloads[eid]["percent"] = 100
                active_downloads[eid]["status"] = "finished"
            trigger_media_servers_refresh(load_config())
            return True
        else:
            with downloads_lock:
                active_downloads[eid]["status"] = "failed"
    except Exception as e:
        print(f"[Download Error] {title}: {e}")
        with downloads_lock:
            active_downloads[eid]["status"] = "failed"
    return False


def download_file_stream_with_cb(url: str, dest: Path, title: str = "", callback=None) -> bool:
    dest.parent.mkdir(parents=True, exist_ok=True)
    temp_dest = dest.with_suffix(".part")
    temp_dest.parent.mkdir(parents=True, exist_ok=True)

    # 1. Spezialbehandlung fuer HLS-Playlists (.m3u8) via yt-dlp mit Live-Fortschritt
    if ".m3u8" in url.lower():
        try:
            cmd = [
                "yt-dlp",
                "--newline",
                "--no-warnings",
                "-o", str(dest),
                url
            ]
            res = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, bufsize=1)
            pct_regex = re.compile(r'\[download\]\s+([\d\.]+)%')
            for line in res.stdout:
                if cancel_requested.is_set():
                    res.terminate()
                    return False
                m = pct_regex.search(line)
                if m and callback:
                    try:
                        p = min(99, int(float(m.group(1))))
                        callback(p, 0.0, 0.0, 0.0)
                    except Exception:
                        pass
            res.wait(timeout=3600)
            if res.returncode == 0 and dest.exists() and dest.stat().st_size > 10000:
                if callback:
                    mb = dest.stat().st_size / (1024 * 1024)
                    callback(100, mb, mb)
                return True
        except Exception as ffmpeg_err:
            print(f"[yt-dlp M3U8 Error] {ffmpeg_err}")
        return False

    # 2. Direkter MP4-Stream mit HTTP-Range Resume Support
    browser_headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
        "Accept": "*/*"
    }

    existing_bytes = 0
    if temp_dest.exists():
        existing_bytes = temp_dest.stat().st_size

    resp = None
    mode_write = "wb"

    # Versuche Resume, falls bereits Bytes vorhanden sind
    if existing_bytes > 0:
        try:
            range_headers = dict(browser_headers)
            range_headers["Range"] = f"bytes={existing_bytes}-"
            test_resp = requests.get(url, headers=range_headers, stream=True, timeout=25)
            if test_resp.status_code == 206:
                resp = test_resp
                mode_write = "ab"
            else:
                existing_bytes = 0
                resp = test_resp
                mode_write = "wb"
        except Exception:
            existing_bytes = 0
            temp_dest.unlink(missing_ok=True)

    if resp is None:
        try:
            resp = requests.get(url, headers=browser_headers, stream=True, timeout=30)
            existing_bytes = 0
            mode_write = "wb"
        except Exception as e:
            print(f"[Download Connect Error] {title} ({url}): {e}")
            return False

    try:
        resp.raise_for_status()
        content_len = int(resp.headers.get("content-length", 0))
        total_size = existing_bytes + content_len if content_len > 0 else 0
        downloaded = existing_bytes

        last_bytes = downloaded
        last_time = time.time()
        speed_mb_s = 0.0

        with open(temp_dest, mode_write) as f:
            for chunk in resp.iter_content(chunk_size=512 * 1024):
                if cancel_requested.is_set():
                    return False
                if chunk:
                    f.write(chunk)
                    downloaded += len(chunk)
                    now = time.time()
                    dt = now - last_time
                    if dt >= 0.5:
                        speed_mb_s = ((downloaded - last_bytes) / (1024 * 1024)) / dt
                        last_bytes = downloaded
                        last_time = now

                    if callback:
                        mb_done = downloaded / (1024 * 1024)
                        if total_size > 0:
                            pct = min(99, int((downloaded / total_size) * 100))
                            callback(pct, mb_done, total_size / (1024 * 1024), speed_mb_s)
                        else:
                            # Schaetzung bei Chunked Stream (z. B. 1000 MB Normgroesse)
                            sim_pct = min(95, max(1, int((mb_done / 1200.0) * 100)))
                            callback(sim_pct, mb_done, 0.0, speed_mb_s)

        if temp_dest.exists() and temp_dest.stat().st_size > 10000:
            if dest.exists():
                dest.unlink(missing_ok=True)
            temp_dest.rename(dest)
            if callback:
                mb = dest.stat().st_size / (1024 * 1024)
                callback(100, mb, mb)
            return True
        return False
    except Exception as e:
        print(f"[Download Stream Error] {title} ({url}): {e}")
        return False



def run_show_download_all(show_name: str):
    cancel_requested.clear()
    progress_state.update({
        "active": True,
        "percent": 0,
        "done": 0,
        "total": 1,
        "current": show_name,
        "last_msg": ""
    })

    clean_target = re.sub(r"\s*\([^\)]+\)$", "", show_name).strip().lower()

    try:
        st = load_state()
        is_all_movies = (show_name in ("🎬 Spielfilme", "🎬 Movies", "__movies__", "Spielfilme", "Movies") or clean_target in ("spielfilme", "filme", "movies"))
        to_download = []
        for eid, entry in st.get("entries", {}).items():
            if is_all_movies:
                if (entry.get("is_movie") or entry.get("category") == "Filme") and entry.get("mode") != "mp4":
                    to_download.append(entry)
            else:
                e_show = re.sub(r"\s*\([^\)]+\)$", "", entry.get("show") or "").strip().lower()
                if e_show == clean_target and entry.get("mode") != "mp4":
                    to_download.append(entry)

        progress_state["total"] = len(to_download)
        if not to_download:
            progress_state["last_msg"] = f"Keine STRM-Folgen für {show_name} gefunden."
            return

        downloaded = 0
        for idx, entry in enumerate(to_download, start=1):
            if cancel_requested.is_set():
                progress_state["last_msg"] = "Download abgebrochen."
                break

            progress_state["current"] = f"{entry.get('title')} ({idx}/{len(to_download)})"
            progress_state["done"] = idx
            progress_state["percent"] = int((idx / len(to_download)) * 100)

            if download_single_entry_mp4(entry):
                entry["mode"] = "mp4"
                entry["file_path"] = str(Path(entry["base_path"]).with_suffix(".mp4"))
                downloaded += 1

        for sub in st.get("subscriptions", {}).values():
            s_show = re.sub(r"\s*\([^\)]+\)$", "", sub.get("show") or "").strip().lower()
            if s_show == clean_target:
                sub["mode"] = "mp4"
        save_state(st)

        cfg = load_config()
        trigger_media_servers_refresh(cfg)
        if not cancel_requested.is_set():
            progress_state["last_msg"] = f"OK: {show_name} ({downloaded}/{len(to_download)})"
    finally:
        progress_state["active"] = False


def run_show_fetch_all(show_name: str, channel: str = "", category: str = "Serien"):
    cancel_requested.clear()
    cfg = load_config()
    progress_state.update({
        "active": True,
        "percent": 0,
        "done": 0,
        "total": 1,
        "current": f"{t('prog_fetching_all', get_lang())} {show_name}",
        "last_msg": ""
    })
    try:
        results = query_mediathek(show_name, channel=channel, size=250)
        matching = [r for r in results if r.get("topic", "").strip().lower() == show_name.strip().lower()] or results
        if matching:
            import_mediathek_items(
                show_name,
                channel or (matching[0].get("channel", "") if matching else ""),
                matching,
                mode=cfg.get("default_mode", "strm"),
                subscribe=True,
                category=category,
                is_movie=False,
                provider="Mediathek"
            )
            progress_state["last_msg"] = f"{t('prog_fetch_done', get_lang())} {show_name} ({len(matching)})"
        else:
            progress_state["last_msg"] = f"{t('prog_no_hits_for', get_lang())} {show_name}"
    except Exception as e:
        progress_state["last_msg"] = f"Error: {e}"
    finally:
        progress_state["active"] = False


def run_subscription_sync():
    cfg = load_config()
    state = load_state()
    subs = list(state.get("subscriptions", {}).values())

    for sub in subs:
        if cancel_requested.is_set():
            break
        if sub.get("status") == "paused":
            continue
        try:
            results = query_mediathek(sub["show"], channel=sub.get("channel", ""), size=50)
            exact = [r for r in results if r.get("topic", "").lower() == sub["show"].lower()]
            if exact:
                import_mediathek_items(
                    sub["show"],
                    sub.get("channel", ""),
                    exact,
                    sub.get("mode", "strm"),
                    subscribe=True,
                    category=sub.get("category", "Serien"),
                    is_movie=sub.get("is_movie", False)
                )
        except Exception as e:
            print(f"[Abo-Sync] {sub['show']}: {e}")

    # Refresh / auto-heal existing STRM URLs for subscribed shows
    if cfg.get("auto_heal_streams", True):
        st_heal = load_state()
        healed_any = False
        sub_names = {s.get("show", "").strip().lower() for s in subs if s.get("status") != "paused"}
        for eid, entry in list(st_heal.get("entries", {}).items()):
            if cancel_requested.is_set():
                break
            if entry.get("mode") == "strm" and (entry.get("show") or "").strip().lower() in sub_names:
                d_url = entry.get("direct_url", "")
                if d_url and not check_stream_url_alive(d_url):
                    new_u = attempt_heal_stream_url(entry)
                    if new_u:
                        strm_p = Path(entry.get("base_path", "")).with_suffix(".strm")
                        if strm_p.parent.exists():
                            use_proxy = cfg.get("use_proxy_in_strm", False)
                            target_txt = f"{cfg.get('base_url', '').rstrip('/')}/play/{eid}" if use_proxy else new_u
                            strm_p.write_text(target_txt + "\n", encoding="utf-8")
                            st_heal["entries"][eid]["direct_url"] = new_u
                            healed_any = True
        if healed_any:
            save_state(st_heal)
            trigger_media_servers_refresh(cfg)

    if cfg.get("auto_cleanup_expired", True):
        run_cleanup_dead_links()


def run_catalog_sync():
    cancel_requested.clear()
    cfg = load_config()
    if not cfg.get("catalog_enabled", False):
        return

    cat_mode = cfg.get("catalog_mode", "strm")
    max_eps = max(1, int(cfg.get("catalog_max_episodes_per_show", 10)))

    active_presets = cfg.get("catalog_active_presets", [])
    for p_key in active_presets:
        if cancel_requested.is_set():
            break
        if p_key in CATALOG_PRESETS:
            p_data = CATALOG_PRESETS[p_key]
            for s in p_data["shows"]:
                if cancel_requested.is_set():
                    break
                try:
                    results = query_mediathek(s["title"], channel=s.get("channel", ""), size=max_eps * 2)
                    exact = [r for r in results if r.get("topic", "").strip().lower() == s["title"].strip().lower()]
                    if not exact:
                        exact = results[:max_eps]
                    if exact:
                        import_mediathek_items(
                            s["title"],
                            s.get("channel", ""),
                            exact,
                            mode=cat_mode,
                            subscribe=True,
                            category=p_data["category"],
                            is_movie=p_data.get("is_movie", False),
                            provider="Mediathek"
                        )
                except Exception as e:
                    print(f"[Sync Mediathek Error] {s['title']}: {e}")

    # Benutzerdefinierte Sendungen synchronisieren
    for cs in cfg.get("catalog_custom_shows", []):
        if cancel_requested.is_set():
            break
        c_title = cs if isinstance(cs, str) else cs.get("title", "")
        c_cat = "Serien" if isinstance(cs, str) else cs.get("category", "Serien")
        c_movie = False if isinstance(cs, str) else cs.get("is_movie", False)
        if c_title:
            try:
                results = query_mediathek(c_title, size=max_eps * 2)
                exact = [r for r in results if r.get("topic", "").strip().lower() == c_title.strip().lower()]
                if not exact:
                    exact = results[:max_eps]
                if exact:
                    import_mediathek_items(
                        c_title,
                        "",
                        exact,
                        mode=cat_mode,
                        subscribe=True,
                        category=c_cat,
                        is_movie=c_movie,
                        provider="Mediathek"
                    )
            except Exception as e:
                print(f"[Sync Custom Show Error] {c_title}: {e}")

    trigger_media_servers_refresh(cfg)
    if not cancel_requested.is_set():
        progress_state["last_msg"] = f"{t('prog_sync_ok', get_lang())} ({cat_mode.upper()})"
    progress_state["active"] = False


def background_loop():
    # Immediate startup sync after 60s so expired streams are healed right after container boot
    time.sleep(60)
    while True:
        cfg = load_config()
        try:
            run_subscription_sync()
            if cfg.get("catalog_enabled", True) and cfg.get("catalog_auto_sync", True):
                run_catalog_sync()
        except Exception as bg_err:
            print(f"[Background Sync Error] {bg_err}")
        interval = max(1, int(cfg.get("sync_interval_hours", 6)))
        time.sleep(interval * 3600)


threading.Thread(target=background_loop, daemon=True).start()


EU_RESOLVE_DOMAINS = (
    "youtube.com", "youtu.be", "archive.org",
    "arte.tv", "rtve.es", "tv.nrk.no", "svtplay.se", "areena.yle.fi",
    "raiplay.it", "france.tv", "rtp.pt", "vrt.be", "rtl.lu",
    "ceskatelevize.cz", "vod.tvp.pl",
)

def _is_direct_media_url(u: str) -> bool:
    if not u:
        return False
    ul = u.lower()
    if any(ext in ul for ext in (".mp4", ".m3u8", ".mpd", ".ts", ".webm", ".mkv")):
        return True
    if any(dom in ul for dom in EU_RESOLVE_DOMAINS):
        return False
    return True

def _check_stream_url_range(url: str) -> tuple:
    """Checks a direct stream URL using GET Range: bytes=0-0 instead of HEAD (many CDNs block HEAD)."""
    try:
        r = requests.get(
            url,
            headers={"User-Agent": EU_BROWSER_UA, "Range": "bytes=0-0"},
            stream=True,
            timeout=5,
            allow_redirects=True,
        )
        status = r.status_code
        ctype = (r.headers.get("Content-Type") or "").lower()
        r.close()
        if status < 400 and "text/html" not in ctype:
            return True, f"HTTP {status}"
        return False, f"HTTP {status} ({ctype or 'unknown'})"
    except Exception as e:
        return False, str(e)


def _resolve_stream_for_entry(entry_id: str, entry: dict, state: dict, use_cache: bool = True) -> tuple:
    """Resolves a playable stream URL for an entry. Returns (url_or_None, diagnostic_msg)."""
    direct = entry.get("direct_url") or ""
    page_url = entry.get("page_url") or ""
    now = time.time()

    # 1. Stream-Cache pruefen (30 Minuten gueltig)
    if use_cache and entry_id in stream_cache:
        cached = stream_cache[entry_id]
        if cached.get("expires", 0) > now and cached.get("url"):
            return cached["url"], "OK (Cache)"

    # 2. Direkte Stream-URL testen (GET Range statt HEAD, keine HTML-Seiten, kein GoogleVideo CDN)
    if direct and "googlevideo.com" not in direct and _is_direct_media_url(direct):
        ok, diag = _check_stream_url_range(direct)
        if ok:
            stream_cache[entry_id] = {"url": direct, "expires": now + 1800}
            return direct, f"OK ({diag})"

    # 3. yt-dlp Live-Resolver fuer YouTube, Archive.org und EU-Mediatheken
    target = page_url or direct
    last_err = ""
    if target and any(dom in target.lower() for dom in EU_RESOLVE_DOMAINS):
        try:
            cmd = [
                "yt-dlp", "-g",
                "-f", "best[acodec!=none][vcodec!=none]/best[ext=mp4]/best",
                "--no-warnings", "--no-check-certificates",
                "--user-agent", EU_BROWSER_UA,
                target,
            ]
            res = subprocess.run(cmd, capture_output=True, text=True, timeout=25)
            lines = [ln.strip() for ln in res.stdout.splitlines() if ln.strip().startswith("http")]
            if lines:
                fresh_url = lines[0]
                stream_cache[entry_id] = {"url": fresh_url, "expires": now + 1800}
                entry["direct_url"] = fresh_url
                save_state(state)
                ok_r, diag_r = _check_stream_url_range(fresh_url)
                return fresh_url, f"OK via yt-dlp ({diag_r if ok_r else 'resolved'})"
            err_txt = (res.stderr or "").strip()
            if err_txt:
                last_err = err_txt.splitlines()[-1][:180]
                print(f"[Resolve yt-dlp stderr] {entry_id}: {last_err}")
        except Exception as e:
            last_err = str(e)
            print(f"[Resolve Fehler] {entry_id}: {e}")

    if direct and _is_direct_media_url(direct):
        return direct, f"Fallback direct ({last_err})" if last_err else "Fallback direct"

    return None, last_err or "Kein direkter Stream verfuegbar (evtl. Geoblock oder DRM)"


@app.api_route("/play/{entry_id}", methods=["GET", "HEAD"])
def play_proxy(entry_id: str):
    state = load_state()
    clean_id = entry_id.replace(".ts", "").replace(".strm", "")
    entry = state["entries"].get(clean_id) or state["entries"].get(entry_id)
    if not entry:
        for eid, ent in state["entries"].items():
            if eid.startswith(clean_id) or clean_id.startswith(eid):
                entry = ent
                break
    if not entry:
        raise HTTPException(status_code=404, detail="Eintrag nicht gefunden")

    resolved_url, diag = _resolve_stream_for_entry(entry_id, entry, state, use_cache=True)
    if not resolved_url:
        raise HTTPException(status_code=502, detail=f"Stream nicht verfuegbar: {diag}")

    return RedirectResponse(
        url=resolved_url,
        status_code=302,
        headers={"Access-Control-Allow-Origin": "*"}
    )


@app.get("/api/test-stream/{entry_id}")
def api_test_stream(entry_id: str):
    state = load_state()
    entry = state.get("entries", {}).get(entry_id)
    if not entry:
        return {"ok": False, "msg": "Eintrag nicht gefunden."}
    if entry.get("mode") == "mp4":
        fp = Path(entry.get("file_path") or "")
        if fp.exists():
            mb = round(fp.stat().st_size / (1024 * 1024), 1)
            return {"ok": True, "msg": f"Lokale MP4 vorhanden ({mb} MB)"}
    url, diag = _resolve_stream_for_entry(entry_id, entry, state, use_cache=False)
    if url:
        return {"ok": True, "msg": f"Stream OK ({diag})", "url": url[:120]}
    return {"ok": False, "msg": f"Stream fehlgeschlagen: {diag}"}




@app.post("/api/language")
def api_set_language(payload: dict):
    lang = (payload.get("lang") or "en").lower()
    if lang not in ("en", "de"):
        lang = "en"
    cfg = load_config()
    cfg["ui_language"] = lang
    save_config(cfg)
    return {"ok": True, "lang": lang}

@app.post("/api/downloads/clear")
def api_downloads_clear():
    with downloads_lock:
        active_downloads.clear()
    return {"ok": True}

@app.get("/api/progress")
def get_progress():
    data = dict(progress_state)
    if not progress_state.get("active") and progress_state.get("last_msg"):
        progress_state["last_msg"] = ""
    data["downloads"] = get_downloads_status()
    return JSONResponse(data)


@app.post("/api/upgrade/{entry_id}")
def api_upgrade_single(entry_id: str):
    cancel_requested.clear()
    state = load_state()
    entry = state["entries"].get(entry_id)
    if not entry:
        return {"ok": False, "msg": "Eintrag nicht gefunden"}
    download_executor.submit(download_single_entry_mp4, entry)
    return {"ok": True, "msg": f"Download eingereiht: {entry.get('title')}"}


@app.post("/api/delete-entries/batch")
def api_delete_entries_batch(payload: dict):
    entry_ids = payload.get("entry_ids", [])
    if not entry_ids:
        return {"ok": False, "msg": t("api_no_eps", get_lang())}
    deleted = 0
    for eid in entry_ids:
        try:
            run_delete_entry_task(eid)
            deleted += 1
        except Exception:
            pass
    return {"ok": True, "deleted": deleted}



@app.post("/api/cancel")
def cancel_current_operation(tab: str = "library"):
    cancel_requested.set()
    with procs_lock:
        for p in list(active_procs):
            try:
                p.terminate()
            except Exception:
                pass
    progress_state["active"] = False
    progress_state["last_msg"] = "Vorgang abgebrochen."
    return RedirectResponse(f"/?tab={tab}", status_code=303)


@app.get("/api/test-jellyfin")
def api_test_jellyfin(url: Optional[str] = None, key: Optional[str] = None):
    cfg = load_config()
    if url and url.strip():
        cfg["jellyfin_url"] = url.strip()
    if key is not None:
        cfg["jellyfin_api_key"] = key.strip()
    try:
        r = jellyfin_request("GET", "/System/Info", cfg)
        r.raise_for_status()
        info = r.json()
        return {"ok": True, "msg": f"OK: {info.get('ServerName')} (v{info.get('Version')})"}
    except Exception as e:
        return {"ok": False, "msg": str(e)}


@app.get("/api/test-plex")
def api_test_plex(url: Optional[str] = None, token: Optional[str] = None):
    cfg = load_config()
    if url and url.strip():
        cfg["plex_url"] = url.strip()
    if token is not None:
        cfg["plex_token"] = token.strip()
    try:
        r = plex_request("GET", "/identity", cfg)
        r.raise_for_status()
        if cfg.get("plex_token"):
            r_auth = plex_request("GET", "/library/sections", cfg)
            if r_auth.status_code == 401:
                return {"ok": False, "msg": t("api_plex_401", get_lang())}
        return {"ok": True, "msg": "Plex Server erfolgreich verbunden!"}
    except Exception as e:
        return {"ok": False, "msg": f"{t('api_plex_fail', get_lang())} {e}"}


@app.post("/catalog/sync")
def route_catalog_sync(tab: str = "catalog"):
    threading.Thread(target=run_catalog_sync, daemon=True).start()
    return RedirectResponse(f"/?tab={tab}", status_code=303)


@app.post("/catalog/config")
def route_catalog_config(
    catalog_enabled: Optional[str] = Form(None),
    catalog_auto_sync: Optional[str] = Form(None),
    catalog_mode: str = Form("strm"),
    catalog_max_episodes: int = Form(10),
    active_presets: List[str] = Form(default=[]),
    tab: str = Form("catalog")
):
    cfg = load_config()
    cfg["catalog_enabled"] = bool(catalog_enabled)
    cfg["catalog_auto_sync"] = bool(catalog_auto_sync)
    cfg["catalog_mode"] = catalog_mode
    cfg["catalog_max_episodes_per_show"] = max(1, min(50, catalog_max_episodes))
    cfg["catalog_active_presets"] = active_presets
    save_config(cfg)
    return RedirectResponse(f"/?tab={tab}", status_code=303)


@app.post("/catalog/add-custom")
def route_catalog_add_custom(
    show_title: str = Form(...),
    category: str = Form("Serien"),
    is_movie: Optional[str] = Form(None),
    tab: str = "catalog"
):
    cfg = load_config()
    shows = cfg.get("catalog_custom_shows", [])
    title = show_title.strip()
    if title:
        existing = [s for s in shows if (s if isinstance(s, str) else s.get("title", "")).lower() == title.lower()]
        if not existing:
            shows.append({
                "title": title,
                "category": category,
                "is_movie": bool(is_movie)
            })
            cfg["catalog_custom_shows"] = shows
            save_config(cfg)
    return RedirectResponse(f"/?tab={tab}", status_code=303)


@app.post("/catalog/delete-custom")
def route_catalog_delete_custom(show_title: str = Form(...), tab: str = "catalog"):
    cfg = load_config()
    shows = cfg.get("catalog_custom_shows", [])
    cfg["catalog_custom_shows"] = [s for s in shows if (s if isinstance(s, str) else s.get("title", "")).lower() != show_title.lower()]
    save_config(cfg)
    return RedirectResponse(f"/?tab={tab}", status_code=303)


@app.post("/upgrade/{entry_id}")
def route_upgrade_single(entry_id: str):
    state = load_state()
    entry = state["entries"].get(entry_id)
    if entry and entry.get("mode") != "mp4":
        download_executor.submit(download_single_entry_mp4, entry)
    return RedirectResponse("/?tab=library", status_code=303)


@app.post("/show/fetch-all")
def route_fetch_all(show_name: str = Form(...), channel: str = Form(""), category: str = Form("Serien")):
    threading.Thread(target=run_show_fetch_all, args=(show_name, channel, category), daemon=True).start()
    return RedirectResponse("/?tab=library", status_code=303)


@app.post("/show/download-all")
def route_download_all(show_name: str = Form(...)):
    threading.Thread(target=run_show_download_all, args=(show_name,), daemon=True).start()
    return RedirectResponse("/?tab=library", status_code=303)


@app.post("/library/cleanup-dead-links")
def route_cleanup_dead_links():
    threading.Thread(target=run_cleanup_dead_links, daemon=True).start()
    return RedirectResponse("/?tab=library", status_code=303)


@app.post("/library/cleanup-duplicates")
def route_cleanup_duplicates():
    cleanup_all_duplicates()
    cfg = load_config()
    trigger_media_servers_refresh(cfg)
    return RedirectResponse("/?tab=library", status_code=303)



def safe_remove_path(p: Path) -> bool:
    if not p.exists():
        return True
    ok = True
    try:
        if p.is_dir():
            for child in p.rglob("*"):
                try:
                    os.chmod(child, 0o777)
                except Exception:
                    pass
            try:
                os.chmod(p, 0o777)
            except Exception:
                pass
            def _on_err(func, path, exc_info):
                nonlocal ok
                ok = False
                print(f"[Delete Error] {path}: {exc_info[1]}")
            shutil.rmtree(p, onerror=_on_err)
        else:
            try:
                os.chmod(p, 0o777)
            except Exception:
                pass
            p.unlink(missing_ok=True)
    except Exception as e:
        ok = False
        print(f"[Delete Warning] {p}: {e}")
    return ok and not p.exists()

def run_delete_entry_task(entry_id: str):
    progress_state.update({
        "active": True,
        "percent": 25,
        "done": 0,
        "total": 1,
        "current": t("prog_del_entry", get_lang()),
        "last_msg": ""
    })
    try:
        state = load_state()
        entry = state.get("entries", {}).get(entry_id)
        if entry:
            title = entry.get("title") or entry.get("show") or "Beitrag"
            progress_state["current"] = f"Lösche: {title}..."
            base_str = entry.get("base_path", "")
            fp_str = entry.get("file_path", "")
            base = Path(base_str) if base_str else None
            fp = Path(fp_str) if fp_str else None

            if base:
                for suffix in (".strm", ".mp4", ".nfo", ".de.srt", ".de.vtt"):
                    safe_remove_path(base.with_suffix(suffix))
                safe_remove_path(base.with_name(base.stem + "-thumb.jpg"))

            if fp and fp.exists():
                safe_remove_path(fp)

            progress_state["percent"] = 70
            time.sleep(0.3)

            # Pruefen, ob die uebergeordneten Ordner (Season / Show) jetzt leer sind
            if base and base.parent.exists():
                parent_dir = base.parent
                remaining_season = [f for f in parent_dir.iterdir() if f.suffix.lower() in (".strm", ".mp4")]
                if not remaining_season:
                    safe_remove_path(parent_dir)

                show_dir = parent_dir.parent if parent_dir.name.startswith("Season ") else parent_dir
                if show_dir.exists() and show_dir.is_dir():
                    remaining_show = [f for f in show_dir.rglob("*") if f.suffix.lower() in (".strm", ".mp4")]
                    if not remaining_show:
                        safe_remove_path(show_dir)

            del state["entries"][entry_id]
            save_state(state)
            reconcile_state_with_disk()
            cleanup_inactive_subscriptions(check_mediathek=False)
            trigger_media_servers_refresh(load_config())
            progress_state["percent"] = 100
            progress_state["last_msg"] = t("prog_del_entry_done", get_lang())
        else:
            progress_state["last_msg"] = "Eintrag nicht mehr in der Datenbank vorhanden."
    except Exception as e:
        progress_state["last_msg"] = f"Fehler beim Löschen: {e}"
    finally:
        progress_state["active"] = False


def run_delete_show_task(show_name: str, direct_dir: str = ""):
    progress_state.update({
        "active": True,
        "percent": 15,
        "done": 0,
        "total": 1,
        "current": f"{t('prog_del_show', get_lang())} {show_name}...",
        "last_msg": ""
    })
    try:
        cfg = load_config()
        state = load_state()
        media_root = Path(cfg.get("media_root", "/media"))

        clean_target = re.sub(r"\s*\([^\)]+\)$", "", show_name).strip().lower()
        safe_show = sanitize_filename(show_name).lower()
        clean_safe_show = sanitize_filename(clean_target).lower()
        is_all_movies = (show_name in ("🎬 Spielfilme", "🎬 Movies", "__movies__", "Spielfilme", "Movies") or clean_target in ("spielfilme", "filme", "movies"))

        # Direktes Verzeichnis loeschen, falls uebergeben
        if direct_dir and not is_all_movies:
            p_direct = Path(direct_dir)
            if p_direct.exists():
                safe_remove_path(p_direct)

        # 1. Passende Eintraege aus state['entries'] loeschen und Dateien entfernen
        removed_entries = 0
        show_dirs_to_clean = set()

        for eid, entry in list(state.get("entries", {}).items()):
            e_show = re.sub(r"\s*\([^\)]+\)$", "", entry.get("show") or "").strip().lower()
            e_base = entry.get("base_path", "")
            e_fp = entry.get("file_path", "")

            # Treffer ueber Sendungsname ODER Pfaduebereinstimmung ODER alle Spielfilme
            if is_all_movies:
                is_match = bool(entry.get("is_movie") or entry.get("category") == "Filme")
            else:
                is_match = (e_show in (clean_target, safe_show, clean_safe_show) or
                            (direct_dir and direct_dir in e_base) or
                            (clean_target in e_show or e_show in clean_target))

            if is_match:
                removed_entries += 1
                base = Path(e_base) if e_base else None
                fp = Path(e_fp) if e_fp else None

                if base:
                    for suffix in (".strm", ".mp4", ".nfo", ".de.srt", ".de.vtt"):
                        safe_remove_path(base.with_suffix(suffix))
                    safe_remove_path(base.with_name(base.stem + "-thumb.jpg"))
                    parent_dir = base.parent
                    show_dir = parent_dir.parent if parent_dir.name.startswith("Season ") else parent_dir
                    if show_dir.exists():
                        show_dirs_to_clean.add(show_dir)

                if fp and fp.exists():
                    safe_remove_path(fp)

                del state["entries"][eid]

        progress_state["percent"] = 50
        time.sleep(0.3)

        for sdir in show_dirs_to_clean:
            if sdir != media_root and sdir != (media_root / "Filme") and sdir != (media_root / "Serien"):
                safe_remove_path(sdir)

        # 2. Festplatte vollstaendig und rekursiv nach passenden Ordnern durchsuchen
        if media_root.exists():
            for p in list(media_root.rglob("*")):
                if p.is_dir():
                    p_name_lower = p.name.lower()
                    if p_name_lower in (safe_show, clean_safe_show, clean_target) or (clean_target and clean_target == p_name_lower):
                        safe_remove_path(p)

        progress_state["percent"] = 75

        # 3. Passende Abonnements entfernen
        for sub_id, sub in list(state.get("subscriptions", {}).items()):
            s_show = re.sub(r"\s*\([^\)]+\)$", "", sub.get("show") or "").strip().lower()
            if s_show in (clean_target, safe_show, clean_safe_show) or (clean_target and clean_target in s_show):
                del state["subscriptions"][sub_id]

        save_state(state)
        reconcile_state_with_disk()
        cleanup_inactive_subscriptions(check_mediathek=False)
        trigger_media_servers_refresh(cfg)
        progress_state["percent"] = 100
        progress_state["last_msg"] = f"{show_name}: {t('prog_del_show_done', get_lang())}"
    except Exception as e:
        progress_state["last_msg"] = f"Fehler beim Löschen der Sendung: {e}"
    finally:
        progress_state["active"] = False


def run_delete_batch_shows_task(show_names: List[str], dir_paths: List[str] = None):
    dir_paths = dir_paths or []
    progress_state.update({
        "active": True,
        "percent": 10,
        "done": 0,
        "total": len(show_names),
        "current": f"Lösche {len(show_names)} Sendungen...",
        "last_msg": ""
    })
    deleted_count = 0
    try:
        for idx, s_name in enumerate(show_names, start=1):
            if cancel_requested.is_set():
                break
            d_path = dir_paths[idx - 1] if (idx - 1) < len(dir_paths) else ""
            progress_state["current"] = f"Lösche ({idx}/{len(show_names)}): {s_name}"
            progress_state["done"] = idx
            progress_state["percent"] = int((idx / len(show_names)) * 100)
            run_delete_show_task(s_name, direct_dir=d_path)
            deleted_count += 1
        progress_state["last_msg"] = f"{deleted_count} {t('prog_del_batch_done', get_lang())}"
    except Exception as e:
        progress_state["last_msg"] = f"Fehler beim Sammellöschen: {e}"
    finally:
        progress_state["active"] = False


def export_file_hardlink(src: Path, dst: Path) -> dict:
    dst.parent.mkdir(parents=True, exist_ok=True)
    if dst.exists():
        return {"ok": True, "msg": f"Bereits im Export-Ordner vorhanden: {dst.name}"}
    try:
        os.link(src, dst)
        return {"ok": True, "msg": f"{t('api_hl_ok', get_lang())} {dst.name}"}
    except OSError as e:
        # Cross-device link fallback (EXDEV) -> Symlink
        try:
            os.symlink(src, dst)
            return {"ok": True, "msg": f"Symlink erstellt (verschiedene Partitionen): {dst.name}"}
        except Exception as sym_err:
            return {"ok": False, "msg": f"Export fehlgeschlagen: {e} / {sym_err}"}

def run_delete_sub_with_files_task(sub_id: str):
    state = load_state()
    sub = state.get("subscriptions", {}).get(sub_id)
    if sub:
        show_name = sub.get("show") or "Sendung"
        run_delete_show_task(show_name)
    else:
        progress_state["last_msg"] = "Abonnement nicht gefunden."

@app.post("/api/delete-entry/{entry_id}")
def api_delete_entry(entry_id: str):
    run_delete_entry_task(entry_id)
    return {"ok": True, "entry_id": entry_id}


@app.post("/api/delete-shows/batch")
def api_delete_shows_batch(payload: dict):
    show_names = payload.get("shows", [])
    dir_paths = payload.get("dirs", [])
    if not show_names:
        return {"ok": False, "msg": t("api_no_shows", get_lang())}
    threading.Thread(target=run_delete_batch_shows_task, args=(show_names, dir_paths), daemon=True).start()
    return {"ok": True, "msg": f"Löschung von {len(show_names)} Sendungen gestartet."}




oerr_cover_cache: Dict[str, str] = {}

@app.get("/api/oerr-cover")
def get_oerr_cover(url: str):
    if not url:
        raise HTTPException(status_code=404, detail="Keine URL angegeben")
    if url in oerr_cover_cache:
        img_url = oerr_cover_cache[url]
        if img_url:
            return RedirectResponse(img_url, status_code=302)
        raise HTTPException(status_code=404, detail="Kein Bild gefunden")

    try:
        r = requests.get(url, timeout=6, headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"})
        if r.ok:
            m = re.search(
                r"""<meta[^>]+(?:property=["']og:image["'][^>]+content=["']([^"']+)["']|content=["']([^"']+)["'][^>]+property=["']og:image["'])""",
                r.text,
                re.IGNORECASE
            )
            img_url = (m.group(1) or m.group(2)) if m else ""
            if img_url and img_url.startswith("http"):
                oerr_cover_cache[url] = img_url
                return RedirectResponse(img_url, status_code=302)
    except Exception as e:
        print(f"[Cover Fetch Error] {url}: {e}")

    oerr_cover_cache[url] = ""
    raise HTTPException(status_code=404, detail="Cover nicht gefunden")


@app.post("/api/import-discover")
def api_import_discover(payload: dict):
    source = payload.get("source", "oerr")
    title = (payload.get("title") or "").strip()
    mode = payload.get("mode", "strm")
    url = (payload.get("url") or "").strip()
    thumbnail = (payload.get("thumbnail") or "").strip()
    description = (payload.get("description") or "").strip()
    channel = (payload.get("channel") or "Web").strip()
    year = str(payload.get("year") or "").strip()
    duration_min = max(1, int((payload.get("duration") or 0) / 60))
    raw_item = payload.get("raw_item")

    if not title:
        return {"ok": False, "msg": "Titel fehlt."}

    cfg = load_config()
    media_root = Path(cfg.get("media_root", "/media"))
    req_cat = sanitize_filename((payload.get("category") or "Filme").strip()) or "Filme"
    if req_cat not in ("Filme", "Serien", "Dokus", "Kinder", "Wissen", "Krimis", "News"):
        req_cat = "Filme"
    is_movie_item = (req_cat == "Filme")
    target_category_dir = media_root / req_cat
    target_category_dir.mkdir(parents=True, exist_ok=True)

    # 1. ÖRR Mediathek Item
    if source == "oerr" and raw_item:
        try:
            import_mediathek_items(
                show_title=title,
                channel=channel,
                items=[raw_item],
                mode="strm",
                subscribe=False,
                category=req_cat,
                is_movie=is_movie_item,
                provider="Mediathek"
            )
            trigger_media_servers_refresh(cfg)

            if mode == "mp4":
                st = load_state()
                clean_title_no_year = re.sub(r'\s*\(\d{4}\)$', '', title).strip()
                for eid, entry in st.get("entries", {}).items():
                    if entry.get("title") == clean_title_no_year and entry.get("category") == req_cat:
                        download_executor.submit(download_single_entry_mp4, entry)
                        break
                return {"ok": True, "msg": f"{title}: {t('api_dl_started', get_lang())}"}

            return {"ok": True, "msg": f"'{title}' erfolgreich als 0-MB-STRM nach {req_cat} importiert!"}
        except Exception as e:
            return {"ok": False, "msg": f"{t('api_import_err', get_lang())} {e}"}

    # 2. YouTube, Archive.org oder EU-Broadcaster
    clean_title_no_year = re.sub(r'\s*\(\d{4}\)$', '', title).strip()
    if is_movie_item:
        folder_name = sanitize_filename(f"{clean_title_no_year} ({year})" if year else clean_title_no_year)
        item_dir = target_category_dir / folder_name
        item_dir.mkdir(parents=True, exist_ok=True)
        base_name = folder_name
        base_path = item_dir / base_name
        art_dir = item_dir
    else:
        show_folder = sanitize_filename(clean_title_no_year)
        art_dir = target_category_dir / show_folder
        season_dir = art_dir / "Season 01"
        season_dir.mkdir(parents=True, exist_ok=True)
        base_name = f"{sanitize_filename(clean_title_no_year, max_len=50)} - S01E01 - {sanitize_filename(clean_title_no_year, max_len=70)}"
        base_path = season_dir / base_name
        write_tvshow_nfo(art_dir, title=clean_title_no_year, studio=channel, plot=description)

    entry_id = make_entry_id(f"{source}_{req_cat}_{sanitize_filename(clean_title_no_year)}_{year}")

    state = load_state()
    entry = {
        "id": entry_id,
        "show": clean_title_no_year,
        "title": clean_title_no_year,
        "category": req_cat,
        "channel": channel,
        "base_path": str(base_path),
        "file_path": str(base_path.with_suffix(".strm")),
        "mode": mode,
        "is_movie": is_movie_item,
        "provider": "YouTube" if source == "youtube" else ("Archive.org" if source == "archive" else ("Broadcaster" if source == "eu_broadcaster" else "Web")),
        "page_url": url,
        "direct_url": payload.get("direct_download") or url,
        "imported_at": time.time()
    }

    # Cover / Poster herunterladen
    if thumbnail and thumbnail.startswith("http"):
        poster_file = art_dir / "poster.jpg"
        if not poster_file.exists():
            try:
                r_img = requests.get(thumbnail, headers={"User-Agent": EU_BROWSER_UA}, timeout=8)
                if r_img.status_code == 200 and len(r_img.content) > 1000:
                    poster_file.write_bytes(r_img.content)
                    if not is_movie_item:
                        for extra_art in ("backdrop.jpg", "season01-poster.jpg"):
                            ep_art = art_dir / extra_art
                            if not ep_art.exists():
                                ep_art.write_bytes(r_img.content)
            except Exception as img_err:
                print(f"[Poster Download Error] {img_err}")

    # NFO-Metadaten schreiben
    if is_movie_item:
        write_movie_nfo(
            base_path.with_suffix(".nfo"),
            title=clean_title_no_year,
            plot=description,
            aired=f"{year}-01-01" if year else "",
            studio=channel,
            runtime_min=duration_min,
            year=year
        )
    else:
        write_episode_nfo(
            base_path.with_suffix(".nfo"),
            title=clean_title_no_year,
            season=1,
            episode=1,
            plot=description,
            aired=f"{year}-01-01" if year else "",
            studio=channel,
            runtime_min=duration_min
        )

    if mode == "strm":
        strm_file = base_path.with_suffix(".strm")
        direct_link = payload.get("direct_download") or url
        is_direct_media = any(ext in direct_link.lower() for ext in (".mp4", ".m3u8", ".mkv", ".webm"))
        if source == "youtube" or not is_direct_media:
            proxy_url = f"{cfg.get('base_url', '').rstrip('/')}/play/{entry_id}"
            strm_file.write_text(proxy_url + "\n", encoding="utf-8")
        else:
            strm_file.write_text(direct_link + "\n", encoding="utf-8")
        entry["file_path"] = str(strm_file)
        state["entries"][entry_id] = entry
        save_state(state)
        trigger_media_servers_refresh(cfg)
        return {"ok": True, "msg": f"'{clean_title_no_year}' als 0-MB-STRM in Jellyfin abgelegt!"}
    else:
        mp4_file = base_path.with_suffix(".mp4")
        entry["file_path"] = str(mp4_file)
        state["entries"][entry_id] = entry
        save_state(state)
        download_executor.submit(download_single_entry_mp4, entry)
        return {"ok": True, "msg": f"{clean_title_no_year}: {t('api_dl_started', get_lang())}"}


@app.post("/api/export-hardlink")
def api_export_hardlink(payload: dict):
    entry_id = payload.get("entry_id")
    show_name = payload.get("show_name")
    cfg = load_config()
    media_root = Path(cfg.get("media_root", "/media"))
    export_root = Path(cfg.get("export_root", "") or (media_root / "Export"))

    state = load_state()
    entries = state.get("entries", {})

    if entry_id and entry_id in entries:
        e = entries[entry_id]
        fp_str = e.get("file_path") or (str(Path(e["base_path"]).with_suffix(".mp4")) if e.get("base_path") else "")
        if fp_str and Path(fp_str).exists():
            src = Path(fp_str)
            cat = sanitize_filename(e.get("category", "Filme"))
            is_mov = bool(e.get("is_movie") or cat == "Filme")

            if is_mov:
                # Jeder Spielfilm bekommt seinen eigenen Unterordner im Export
                raw_stem = src.stem
                clean_title = re.sub(r'\s*\(2026\)$', '', raw_stem).strip()
                parent_name = src.parent.name
                if parent_name not in ("Filme", "media", "Export", ""):
                    m_dir = re.sub(r'\s*\(2026\)$', '', parent_name).strip()
                else:
                    m_dir = clean_title

                target_movie_dir = export_root / "Filme" / sanitize_filename(m_dir)
                dst_file = target_movie_dir / f"{sanitize_filename(clean_title)}.mp4"
                res = export_file_hardlink(src, dst_file)
                if res["ok"]:
                    export_companion_files(src, dst_file)
                return res
            else:
                show_title = sanitize_filename(e.get("show") or "Serie")
                season_dir = src.parent.name if src.parent.name.startswith("Season ") else ""
                target_dir = export_root / cat / show_title / season_dir if season_dir else export_root / cat / show_title
                dst_file = target_dir / src.name
                res = export_file_hardlink(src, dst_file)
                if res["ok"]:
                    export_companion_files(src, dst_file)
                return res
        return {"ok": False, "msg": t("api_mp4_missing", get_lang())}

    elif show_name:
        clean_target = re.sub(r"\s*\([^\)]+\)$", "", show_name).strip().lower()
        is_all_movies = (show_name in ("🎬 Spielfilme", "🎬 Movies", "__movies__", "Spielfilme", "Movies") or clean_target in ("spielfilme", "filme", "movies"))
        count = 0
        for e in entries.values():
            if is_all_movies:
                e_match = bool(e.get("is_movie") or e.get("category") == "Filme")
            else:
                e_show = re.sub(r"\s*\([^\)]+\)$", "", e.get("show") or "").strip().lower()
                e_match = (e_show == clean_target)

            if e_match and e.get("mode") == "mp4":
                fp_str = e.get("file_path") or (str(Path(e["base_path"]).with_suffix(".mp4")) if e.get("base_path") else "")
                if fp_str and Path(fp_str).exists():
                    src = Path(fp_str)
                    cat = sanitize_filename(e.get("category", "Serien"))
                    if is_all_movies or e.get("is_movie") or cat == "Filme":
                        raw_stem = src.stem
                        clean_title = re.sub(r'\s*\(2026\)$', '', raw_stem).strip()
                        parent_name = src.parent.name
                        if parent_name not in ("Filme", "media", "Export", ""):
                            m_dir = re.sub(r'\s*\(2026\)$', '', parent_name).strip()
                        else:
                            m_dir = clean_title
                        target_movie_dir = export_root / "Filme" / sanitize_filename(m_dir)
                        dst_file = target_movie_dir / f"{sanitize_filename(clean_title)}.mp4"
                    else:
                        s_dir = sanitize_filename(e.get("show") or show_name)
                        season_dir = src.parent.name if src.parent.name.startswith("Season ") else ""
                        target_dir = export_root / cat / s_dir / season_dir if season_dir else export_root / cat / s_dir
                        dst_file = target_dir / src.name

                    res = export_file_hardlink(src, dst_file)
                    if res["ok"]:
                        count += 1
                        export_companion_files(src, dst_file)
        if count > 0:
            label = "Spielfilme (in eigene Filmordner)" if is_all_movies else f"Folgen von '{show_name}'"
            return {"ok": True, "msg": f"{count} {label} per Hardlink nach {export_root.name} exportiert."}
        return {"ok": False, "msg": t("api_no_mp4s", get_lang())}

    return {"ok": False, "msg": t("api_invalid_req", get_lang())}


@app.post("/api/search-history/remove")
def api_search_history_remove(payload: dict):
    term = (payload.get("term") or "").strip()
    if term:
        st = load_state()
        hist = st.get("search_history", [])
        if term in hist:
            hist.remove(term)
            st["search_history"] = hist
            save_state(st)
    return {"ok": True}


@app.post("/api/search-history/clear")
def api_search_history_clear():
    st = load_state()
    st["search_history"] = []
    save_state(st)
    return {"ok": True}

@app.post("/delete/{entry_id}")
def delete_entry(entry_id: str):
    threading.Thread(target=run_delete_entry_task, args=(entry_id,), daemon=True).start()
    return RedirectResponse("/?tab=library", status_code=303)


@app.post("/delete/show")
def delete_show(show_name: str = Form(...), dir_path: str = Form("")):
    threading.Thread(target=run_delete_show_task, args=(show_name, dir_path), daemon=True).start()
    return RedirectResponse("/?tab=library", status_code=303)


@app.post("/sub/delete-with-files/{sub_id}")
def delete_sub_with_files(sub_id: str):
    threading.Thread(target=run_delete_sub_with_files_task, args=(sub_id,), daemon=True).start()
    return RedirectResponse("/?tab=library", status_code=303)


@app.post("/subs/cleanup-inactive")
def route_cleanup_inactive_subs():
    reconcile_state_with_disk()
    removed = cleanup_inactive_subscriptions(check_mediathek=False)
    progress_state["last_msg"] = f"{removed} {t('prog_subs_cleaned', get_lang())}"
    return RedirectResponse("/?tab=library", status_code=303)


@app.post("/subs/clear-all")
def route_clear_all_subs():
    state = load_state()
    count = len(state.get("subscriptions", {}))
    state["subscriptions"] = {}
    save_state(state)
    progress_state["last_msg"] = t("prog_subs_cleared", get_lang())
    return RedirectResponse("/?tab=library", status_code=303)


@app.post("/sub/delete/{sub_id}")
def delete_sub(sub_id: str):
    state = load_state()
    if sub_id in state.get("subscriptions", {}):
        sub_name = state["subscriptions"][sub_id].get("show", "Sendung")
        del state["subscriptions"][sub_id]
        save_state(state)
        progress_state["last_msg"] = f"{sub_name}: {t('prog_sub_canceled', get_lang())}"
    return RedirectResponse("/?tab=library", status_code=303)


@app.post("/sub/pause/{sub_id}")
def pause_sub(sub_id: str):
    state = load_state()
    if sub_id in state.get("subscriptions", {}):
        state["subscriptions"][sub_id]["status"] = "paused"
        sub_name = state["subscriptions"][sub_id].get("show", "Sendung")
        save_state(state)
        progress_state["last_msg"] = f"{sub_name}: {t('prog_sub_paused', get_lang())}"
    return RedirectResponse("/?tab=library", status_code=303)


@app.post("/sub/resume/{sub_id}")
def resume_sub(sub_id: str):
    state = load_state()
    if sub_id in state.get("subscriptions", {}):
        state["subscriptions"][sub_id]["status"] = "active"
        sub_name = state["subscriptions"][sub_id].get("show", "Sendung")
        save_state(state)
        progress_state["last_msg"] = f"{sub_name}: {t('prog_sub_resumed', get_lang())}"
    return RedirectResponse("/?tab=library", status_code=303)


@app.get("/", response_class=HTMLResponse)
def index(request: Request = None, tab: str = "discover", q: str = "", channel: str = "", source: str = "youtube", preset: str = "all", genre: str = "all", region: str = "", arte_lang: str = "en", refresh: int = 0):
    cfg = load_config()
    lang = get_lang(cfg)
    if not region or region not in EUROPEAN_REGIONS:
        region = cfg.get("default_region", "dach")
    if region not in EUROPEAN_REGIONS:
        region = "dach"

    if request:
        detected = str(request.base_url).rstrip("/")
        if detected and "127.0.0.1" not in detected and "localhost" not in detected:
            if cfg.get("base_url") in ("http://localhost:8082", "http://DEINE_OMV_IP:8082", ""):
                cfg["base_url"] = detected
                save_config(cfg)

    global _last_library_reconcile_ts
    if tab == "library" and (refresh or (time.time() - _last_library_reconcile_ts) > 60):
        reconcile_state_with_disk()
        cleanup_inactive_subscriptions(check_mediathek=False)
        _last_library_reconcile_ts = time.time()

    state = load_state()
    entries = list(state.get("entries", {}).values())
    subs = list(state.get("subscriptions", {}).values())

    shows_map: Dict[str, dict] = {}
    for e in entries:
        raw_show = e.get("show") or t("lib_unknown", lang)
        clean_show_title = re.sub(r"\s*\([^\)]+\)$", "", raw_show).strip() or raw_show.strip()
        prov = e.get("provider") or "Mediathek"
        is_mov = bool(e.get("is_movie") or e.get("category") == "Filme")

        if is_mov:
            show_key = f"{prov.lower()}__movies__"
            title_display = "🎬 " + t("lib_movies_group", lang)
            channel_display = "Filme"
            cat_display = "Filme"
        else:
            show_key = f"{prov.lower()}_{clean_show_title.lower()}"
            title_display = clean_show_title
            channel_display = e.get("channel") or prov
            cat_display = e.get("category") or "Serien"

        if show_key not in shows_map:
            shows_map[show_key] = {
                "title": title_display,
                "provider": prov,
                "channel": channel_display,
                "category": cat_display,
                "is_movie_group": is_mov,
                "episodes": [],
                "seen_episodes": set(),
                "latest_added": e.get("added_at") or 0,
                "has_mp4": False,
                "has_strm": False
            }

        ep_norm = normalize_title(title_display if not is_mov else "", e.get("title") or "")
        if ep_norm not in shows_map[show_key]["seen_episodes"]:
            shows_map[show_key]["seen_episodes"].add(ep_norm)
            shows_map[show_key]["episodes"].append(e)

        if (e.get("added_at") or 0) > shows_map[show_key]["latest_added"]:
            shows_map[show_key]["latest_added"] = e.get("added_at") or 0
        if e.get("mode") == "mp4":
            shows_map[show_key]["has_mp4"] = True
        else:
            shows_map[show_key]["has_strm"] = True

    # Verknuepfe aktive Abonnements mit den Shows
    sub_shows_set = set()
    for sub in subs:
        sub_show = re.sub(r'\s*\([^\)]+\)$', '', sub.get("show") or "").strip().lower()
        if sub_show:
            sub_shows_set.add(sub_show)

    for sk, sdata in shows_map.items():
        s_title_clean = re.sub(r'\s*\([^\)]+\)$', '', sdata.get("title") or "").strip().lower()
        sdata["has_sub"] = (s_title_clean in sub_shows_set)

    sorted_shows = sorted(shows_map.values(), key=lambda x: (not x.get("is_movie_group", False), -x["latest_added"]))
    count_strm = sum(1 for e in entries if e.get("mode") != "mp4")
    count_mp4 = sum(1 for e in entries if e.get("mode") == "mp4")

    # --- TAB: CATALOG ---
    active_presets = set(cfg.get("catalog_active_presets", []))
    custom_shows = cfg.get("catalog_custom_shows", [])
    max_eps = cfg.get("catalog_max_episodes_per_show", 10)
    current_cat_mode = cfg.get("catalog_mode", "strm")

    catalog_cards_html = ""
    for p_id, p_info in CATALOG_PRESETS.items():
        is_checked = p_id in active_presets
        shows_list_str = ", ".join(s["title"] for s in p_info["shows"])
        p_title = p_info.get("title", "")
        catalog_cards_html += f"""
        <div class="preset-row">
            <label class="preset-label">
                <input type="checkbox" name="active_presets" value="{p_id}" {'checked' if is_checked else ''}>
                <strong>{html.escape(p_title)}</strong>
                <span class="cat-pill">{html.escape(p_info['category'])}</span>
            </label>
            <div class="shows-preview">{html.escape(shows_list_str)}</div>
        </div>
        """

    custom_shows_rows = ""
    for s in custom_shows:
        title = s if isinstance(s, str) else s.get("title", "")
        cat = "Serien" if isinstance(s, str) else s.get("category", "Serien")
        is_m = False if isinstance(s, str) else s.get("is_movie", False)
        custom_shows_rows += f"""<tr>
            <td><strong>{html.escape(title)}</strong></td>
            <td><span class="cat-pill">{html.escape(cat)}</span> {'(Film)' if is_m else ''}</td>
            <td style="text-align:right;">
                <form method="post" action="/catalog/delete-custom" style="display:inline;">
                    <input type="hidden" name="show_title" value="{html.escape(title)}">
                    <button type="submit" class="btn-danger-sm">Löschen</button>
                </form>
            </td>
        </tr>"""


    # --- TAB: DISCOVER ITEMS ---
    discover_items = []
    discover_title = ""
    discover_from_cache = False
    discover_cards_html = ""
    reg_info = EUROPEAN_REGIONS.get(region, EUROPEAN_REGIONS["dach"])
    if tab == "discover":
        if q.strip().lower().startswith(("http://", "https://")) and ("youtube.com" in q.lower() or "youtu.be" in q.lower()):
            source = "youtube"
        if source == "youtube":
            yt_chans = reg_info.get("yt_channels", {})
            chan_prefix = yt_chans[preset][0] if preset in yt_chans else ""
            genre_term = {
                "action": "Action Thriller",
                "scifi": "Sci-Fi Science Fiction",
                "krimi": "Crime Thriller" if region != "dach" else "Krimi Spannung",
                "horror": "Horror Mystery",
                "western": "Western",
                "comedy": "Comedy" if region != "dach" else "Komödie",
                "drama": "Drama",
                "doku": "Documentary" if region != "dach" else "Dokumentation",
                "all": ""
            }.get(genre, "")

            parts = [chan_prefix, genre_term]
            query_parts = [p for p in parts if p]
            if preset == "feelfree":
                query_to_run = q.strip() if q.strip() else (genre_term if genre_term else "documentary")
                chan_label = t("feel_free", lang)
            else:
                if q.strip():
                    query_to_run = q.strip()
                elif query_parts:
                    query_to_run = " ".join(query_parts) + " " + reg_info["yt_suffix"]
                else:
                    query_to_run = reg_info["yt_suffix"]
                chan_label = chan_prefix if chan_prefix else t("all_channels", lang)
            genre_label = f" • {genre.capitalize()}" if genre != "all" else ""
            discover_title = f"YouTube ({reg_info['label']} • {chan_label}{genre_label})"
            discover_items, discover_from_cache = get_cached_discover(("yt", region, preset, genre, q.strip().lower()), lambda: query_youtube_films(query_to_run, limit=28, channel_preset=preset, region=region), force_refresh=bool(refresh))

        elif source == "archive":
            genre_archive = {
                "noir": "noir OR \"film noir\"",
                "scifi": "sci-fi OR \"science fiction\"",
                "horror": "horror OR suspense",
                "western": "western",
                "comedy": "comedy OR slapstick OR Chaplin",
                "drama": "drama OR romance",
                "hitchcock": "Hitchcock OR suspense",
                "classics": "classic OR feature_films",
                "all": "feature_films"
            }
            query_to_run = q.strip() if q.strip() else genre_archive.get(genre if genre != "all" else preset, "feature_films")
            discover_title = "Archive.org (Public Domain)"
            discover_items, discover_from_cache = get_cached_discover(("arch", preset, genre, q.strip().lower()), lambda: query_archive_org(query_to_run, limit=28), force_refresh=bool(refresh))

        else:
            genre_oerr = {
                "action": "Action",
                "scifi": "Science Fiction",
                "krimi": "Tatort OR Krimi" if region == "dach" else "Crime",
                "comedy": "Komödie" if region == "dach" else "Comedy",
                "drama": "Drama",
                "doku": "Dokumentation" if region == "dach" else "Documentary",
                "kinder": "Kinder" if region == "dach" else "Kids",
                "all": reg_info["default_oerr_query"]
            }
            target_key = genre if genre != "all" else "all"
            query_to_run = q.strip() if q.strip() else genre_oerr.get(target_key, reg_info["default_oerr_query"])
            discover_title = f"{reg_info['label']}: {query_to_run}"
            discover_items, discover_from_cache = get_cached_discover(("eu", region, arte_lang, genre, q.strip().lower()), lambda: query_european_broadcaster(region, query_to_run, limit=28, arte_lang=arte_lang), force_refresh=bool(refresh))

        if not discover_items:
            discover_cards_html = f"<div class='card' style='grid-column: 1 / -1; padding: 28px; text-align: center; color: #94a3b8;'>{html.escape(t('no_results_disc', lang))}</div>"
        else:
            for item in discover_items:
                i_title = item.get("title", "Movie")
                i_chan = item.get("channel", "Web")
                i_thumb = item.get("thumbnail") or ""
                i_dur_sec = item.get("duration", 0)
                i_dur_str = f"{int(i_dur_sec / 60)} min" if i_dur_sec else ""
                i_year = item.get("year") or item.get("aired") or ""
                i_desc = (item.get("description") or "").strip()
                if len(i_desc) > 180:
                    i_desc = i_desc[:180] + "..."

                safe_item = dict(item)
                payload_b64 = base64.b64encode(json.dumps(safe_item).encode('utf-8')).decode('ascii')

                if genre == "doku":
                    default_disc_cat = "Dokus"
                elif source in ("youtube", "archive"):
                    default_disc_cat = "Dokus" if preset == "free" else "Filme"
                elif i_dur_sec and i_dur_sec >= 3900:
                    default_disc_cat = "Filme"
                elif genre in ("action", "scifi", "horror", "western", "comedy", "drama"):
                    default_disc_cat = "Filme"
                else:
                    default_disc_cat = "Serien"

                cat_opts_html = "".join(
                    f'<option value="{cv}" {"selected" if default_disc_cat == cv else ""}>{cl}</option>'
                    for cv, cl in [("Filme", "📁 Filme"), ("Serien", "📁 Serien"), ("Dokus", "📁 Dokus")]
                )

                thumb_img = f'<img src="{html.escape(i_thumb)}" alt="{html.escape(i_title)}" class="discover-poster" loading="lazy" onerror="this.style.display=\'none\';">' if i_thumb else '<div class="discover-poster" style="display:flex; align-items:center; justify-content:center; color:#475569; font-size:2rem;">🎬</div>'

                discover_cards_html += f"""
                <div class="discover-card">
                  <div class="discover-poster-wrap">
                    {thumb_img}
                    <div class="discover-badge-top">{html.escape(i_chan)}</div>
                    {f'<div class="discover-badge-dur">{html.escape(i_dur_str)}</div>' if i_dur_str else ''}
                  </div>
                  <div class="discover-content">
                    <div>
                      <h4 class="discover-title" title="{html.escape(i_title)}">{html.escape(i_title)}</h4>
                      <div class="discover-meta">{f'📅 {html.escape(i_year)} &nbsp;|&nbsp; ' if i_year else ''}{html.escape(i_chan)}</div>
                      <div class="discover-desc">{html.escape(i_desc)}</div>
                    </div>
                    <div class="discover-actions">
                      <select class="discover-cat-select" style="grid-column:1 / -1; width:100%; background:#0f172a; color:#e2e8f0; border:1px solid #334155; border-radius:4px; padding:4px 6px; font-size:0.78rem; margin-bottom:2px;">{cat_opts_html}</select>
                      {f'<button type="button" class="discover-btn-dl" style="grid-column:1 / -1; width:100%; padding:8px 10px; font-size:0.84rem; font-weight:600; display:flex; align-items:center; justify-content:center; gap:6px;" data-payload="{payload_b64}" onclick="importDiscoverCard(this, \'mp4\')" title="{html.escape(t("dl_mp4_title", lang))}">⬇️ {html.escape(t("dl_movie_mp4", lang))}</button>' if source == 'youtube' else f'<button type="button" class="discover-btn-strm" data-payload="{payload_b64}" onclick="importDiscoverCard(this, \'strm\')" title="{html.escape(t("dl_strm_title", lang))}">⚡ STRM</button><button type="button" class="discover-btn-dl" data-payload="{payload_b64}" onclick="importDiscoverCard(this, \'mp4\')" title="{html.escape(t("dl_mp4_title", lang))}">⬇️ MP4</button>'}
                    </div>
                  </div>
                </div>
                """

    # --- TAB: SEARCH ---
    search_html = ""
    if tab == "search" and q.strip():
        # Suchbegriff in Historie merken
        clean_q = q.strip()
        hist = state.get("search_history", [])
        if clean_q in hist:
            hist.remove(clean_q)
        hist.insert(0, clean_q)
        state["search_history"] = hist[:12]
        save_state(state)
        try:
            if region == "dach":
                raw = query_mediathek(q.strip(), channel=channel.strip(), size=100)
            else:
                eu_hits = query_european_broadcaster(region, q.strip(), limit=40, arte_lang=arte_lang)
                raw = [{
                    "topic": h.get("title") or "Broadcast",
                    "title": h.get("title") or "Broadcast",
                    "channel": h.get("channel") or region.upper(),
                    "description": h.get("description") or "",
                    "duration": h.get("duration") or 0,
                    "timestamp": 0,
                    "url_video": h.get("url") or "",
                    "url_video_hd": h.get("url") or "",
                } for h in eu_hits]
            grouped: Dict[tuple, List[dict]] = {}
            for r in raw:
                key = (r.get("topic") or t("lib_unknown", lang), r.get("channel") or "")
                grouped.setdefault(key, []).append(r)

            if not grouped:
                search_html = f"<div class='card'>{html.escape(t('no_hits', lang))}</div>"
            else:
                for (topic, chan), items in grouped.items():
                    norm_topic = clean_display_title(topic, topic)
                    # Sortiere Items nach Timestamp absteigend (neueste zuerst)
                    items_sorted = sorted(items, key=lambda x: x.get("timestamp") or 0, reverse=True)
                    first_item = items_sorted[0] if items_sorted else {}
                    desc = first_item.get("description", "").strip()
                    if len(desc) > 280:
                        desc = desc[:280] + "..."

                    # Neueste Folge Info
                    latest_title = first_item.get("title", "")
                    dur_min = int((first_item.get("duration") or 0) / 60)
                    ts = first_item.get("timestamp") or 0
                    aired_str = datetime.fromtimestamp(ts).strftime("%d.%m.%Y") if ts else ""

                    meta_parts = []
                    if aired_str:
                        meta_parts.append(f"📅 {aired_str}")
                    if dur_min > 0:
                        meta_parts.append(f"⏱️ {dur_min} Min.")
                    if latest_title and latest_title != topic:
                        meta_parts.append(f"{html.escape(t('search_latest', lang))} <em>{html.escape(latest_title)}</em>")
                    meta_line = " &nbsp;|&nbsp; ".join(meta_parts)
                    is_film_cand = (topic.lower() in ("filme", "spielfilme", "film", "kino", "fernsehfilm", "filme im ersten", "zdf spielfilm") or any((it.get("duration") or 0) > 3900 for it in items))
                    sel_cat_filme = 'selected' if is_film_cand else ''
                    sel_cat_serien = 'selected' if not is_film_cand else ''
                    chk_is_movie = 'checked' if is_film_cand else ''
                    chk_subscribe = 'checked' if not is_film_cand else ''

                    # Folgen-Vorschau generieren
                    ep_preview_rows = ""
                    for itm in items_sorted[:15]:
                        i_title = itm.get("title") or "Beitrag"
                        i_dur = f"{int((itm.get('duration') or 0)/60)} Min." if itm.get('duration') else ""
                        i_ts = datetime.fromtimestamp(itm.get("timestamp")).strftime("%d.%m.%Y") if itm.get("timestamp") else ""
                        ep_preview_rows += f"""<tr>
                            <td style="font-size:0.85rem;">{html.escape(i_title)}</td>
                            <td class="muted" style="font-size:0.8rem;">{i_dur}</td>
                            <td class="muted" style="font-size:0.8rem;">{i_ts}</td>
                        </tr>"""

                    preview_html = f"""
                    <details style="margin-top:8px;">
                      <summary class="muted" style="cursor:pointer; font-size:0.84rem;">{html.escape(t("search_show_eps", lang))} ({len(items_sorted)}) ▾</summary>
                      <table style="margin-top:6px; width:100%; font-size:0.85rem;">
                        <thead><tr><th>{html.escape(t("th_title", lang))}</th><th>{html.escape(t("th_duration", lang))}</th><th>{html.escape(t("th_date", lang))}</th></tr></thead>
                        <tbody>{ep_preview_rows}</tbody>
                      </table>
                    </details>
                    """ if len(items_sorted) > 1 else ""

                    search_html += f"""
                    <div class="card" style="margin-bottom:12px;">
                      <div class="card-head">
                        <div>
                          <strong style="font-size:1.05rem;">{html.escape(norm_topic)}</strong>
                          <span class="badge">{html.escape(chan)}</span>
                          <span class="badge ok">{len(items)} {html.escape(t("lbl_items", lang))}</span>
                        </div>
                      </div>
                      {f'<div class="muted" style="font-size:0.85rem; margin-top:4px;">{meta_line}</div>' if meta_line else ''}
                      {f'<div style="font-size:0.88rem; color:#d1d5db; margin:8px 0; line-height:1.4;">{html.escape(desc)}</div>' if desc else ''}
                      {preview_html}
                      <form method="post" action="/import" class="inline-form" style="margin-top:10px;" onsubmit="showInstantProgress(UI.js_starting_import);">
                        <input type="hidden" name="return_tab" value="search">
                        <input type="hidden" name="search_q" value="{html.escape(q)}">
                        <input type="hidden" name="search_channel" value="{html.escape(channel)}">
                        <input type="hidden" name="show_title" value="{html.escape(topic)}">
                        <input type="hidden" name="channel" value="{html.escape(chan)}">
                        <input type="hidden" name="raw_items" value="{html.escape(json.dumps(items))}">
                        <select name="category" onchange="const f = this.closest('form'); if (this.value==='Filme') {{ f.querySelector('input[name=is_movie]').checked = true; f.querySelector('input[name=subscribe]').checked = false; }}">
                          <option value="Filme" {sel_cat_filme}>📁 {html.escape(t("cat_opt_filme", lang))}</option>
                          <option value="Serien" {sel_cat_serien}>📁 {html.escape(t("cat_opt_serien", lang))}</option>
                          <option value="Krimis">📁 {html.escape(t("cat_opt_krimis", lang))}</option>
                          <option value="Dokus & Wissen">📁 {html.escape(t("cat_opt_dokus", lang))}</option>
                          <option value="Nachrichten">📁 {html.escape(t("cat_opt_news", lang))}</option>
                          <option value="Regional">📁 {html.escape(t("cat_opt_regional", lang))}</option>
                          <option value="Talk & Satire">📁 {html.escape(t("cat_opt_talk", lang))}</option>
                          <option value="Reportagen">📁 {html.escape(t("cat_opt_report", lang))}</option>
                          <option value="Magazine">📁 {html.escape(t("cat_opt_mag", lang))}</option>
                          <option value="Kochen & Genuss">📁 {html.escape(t("cat_opt_cook", lang))}</option>
                          <option value="Gesundheit">📁 {html.escape(t("cat_opt_health", lang))}</option>
                          <option value="Reise & Heimat">📁 {html.escape(t("cat_opt_travel", lang))}</option>
                          <option value="Kultur">📁 {html.escape(t("cat_opt_culture", lang))}</option>
                          <option value="Kinder">📁 {html.escape(t("cat_opt_kids", lang))}</option>
                          <option value="Sport">📁 {html.escape(t("cat_opt_sport", lang))}</option>
                        </select>
                        <select name="mode">
                          <option value="strm">STRM (0 MB)</option>
                          <option value="mp4">MP4</option>
                        </select>
                        <label class="chk"><input type="checkbox" name="is_movie" {chk_is_movie}> {html.escape(t("lbl_is_movie", lang))}</label>
                        <label class="chk"><input type="checkbox" name="subscribe" {chk_subscribe}> {html.escape(t("lbl_subscribe", lang))}</label>
                        <button type="submit" class="btn">{html.escape(t("btn_import", lang))}</button>
                      </form>
                    </div>
                    """
        except Exception as e:
            search_html = f"<div class='card err'>Suchfehler: {html.escape(str(e))}</div>"

    # --- TAB: LIBRARY CARDS ---
    shows_cards_html = ""
    for s in sorted_shows:
        s_title = s["title"]
        s_chan = s["channel"]
        s_cat = s.get("category", "Serien")
        is_movie_grp = s.get("is_movie_group", False)
        item_label = t("lbl_movies", lang) if is_movie_grp else t("lbl_episodes", lang)
        item_label_singular = "Film" if is_movie_grp else "Folge"

        if is_movie_grp:
            eps = sorted(s["episodes"], key=lambda x: (x.get("title") or "").lower())
        else:
            eps = sorted(s["episodes"], key=lambda x: x.get("title", ""))
        added_date = datetime.fromtimestamp(s["latest_added"]).strftime("%d.%m.%Y, %H:%M") if s["latest_added"] else "-"

        badges = [f'<span class="cat-pill">{html.escape(s.get("provider", "Mediathek"))}</span>']
        if s["has_strm"]:
            badges.append('<span class="badge">STRM</span>')
        if s["has_mp4"]:
            badges.append('<span class="badge ok">MP4</span>')
        badges_html = " ".join(badges)

        fetch_all_btn = f'''
            <form method="post" action="/show/fetch-all" style="display:inline; margin-right:4px;">
                <input type="hidden" name="show_name" value="{html.escape(s_title)}">
                <input type="hidden" name="channel" value="{html.escape(s_chan)}">
                <input type="hidden" name="category" value="{html.escape(s_cat)}">
                <button type="submit" class="btn-sm" style="background:#15803d;" title="{html.escape(t("lib_fetch_all_title", lang))}">{html.escape(t("btn_fetch_all", lang))}</button>
            </form>
        ''' if not is_movie_grp else ""

        dl_btn_label = t("btn_dl_all_mp4", lang)
        download_all_btn = f'''
            <form method="post" action="/show/download-all" style="display:inline; margin-right:4px;">
                <input type="hidden" name="show_name" value="{html.escape(s_title)}">
                <button type="submit" class="btn-sm" style="background:#2563eb;" title="{dl_btn_label}">{dl_btn_label}</button>
            </form>
        ''' if s["has_strm"] else ""

        ep_rows = ""
        for ep in eps:
            is_mp4 = (ep.get("mode") == "mp4")
            ep_mode = f'<span class="badge ok" style="background:#065f46; color:#a7f3d0; font-weight:600; padding:3px 8px;">{html.escape(t("lib_dl_badge", lang))}</span>' if is_mp4 else f'<span class="badge" style="background:#1e3a8a; color:#bfdbfe; font-weight:500; padding:3px 8px;">{html.escape(t("lib_stream_badge", lang))}</span>'
            test_btn = f'''<button type="button" class="btn-sm" style="background:#334155; padding:3px 8px;" onclick="testStreamEntry(this, \'{ep['id']}\')" title="Stream-URL & Erreichbarkeit testen">▶ Test</button>''' if not is_mp4 else ""
            up_btn = f'''<button type="button" class="btn-sm" id="btn-dl-{ep['id']}" style="background:#2563eb; padding:3px 8px;" onclick="triggerSingleDownload(\'{ep['id']}\', \'{html.escape(ep.get('title') or '')}\')">⬇️ {html.escape(t("btn_dl_mp4", lang))}</button>''' if not is_mp4 else ""
            export_btn = f'''<button type="button" class="btn-sm" style="background:#059669; padding:3px 8px; font-size:0.78rem;" onclick="exportSingleHardlink(\'{ep['id']}\', \'{html.escape(ep.get('title') or '')}\')" title="Hardlink in Export-Ordner erstellen (0 MB Speicherplatz)">🔗 {html.escape(t("btn_export", lang))}</button>''' if is_mp4 else ""
            del_btn = f'''<button type="button" class="btn-danger-sm" onclick="deleteSingleEpisode(event, \'{ep['id']}\')" title="Diesen {item_label_singular} von der Festplatte löschen">🗑️ {html.escape(t("btn_delete", lang))}</button>'''
            date_col = f"{html.escape(ep.get('channel') or '')} • {html.escape(ep.get('aired') or '-')}" if is_movie_grp else html.escape(ep.get('aired') or '-')
            ep_rows += f'''
                <tr id="ep-row-{ep['id']}">
                    <td style="width:24px; text-align:center;">
                        <input type="checkbox" class="ep-batch-cb" value="{ep['id']}" onchange="onEpisodeCheckChange(this)" style="cursor:pointer; transform:scale(1.15);">
                    </td>
                    <td style="font-size:0.9rem;"><strong>{html.escape(ep.get('title') or 'Unbenannt')}</strong></td>
                    <td>{ep_mode}</td>
                    <td class="muted" style="font-size:0.85rem;">{date_col}</td>
                    <td style="text-align:right;">{test_btn} {up_btn} {export_btn} {del_btn}</td>
                </tr>
            '''

        # Ermittle echten Ordnerpfad aus der ersten Folge
        show_folder_path = ""
        if eps:
            first_base = eps[0].get("base_path") or eps[0].get("file_path") or ""
            if first_base:
                p_base = Path(first_base)
                p_par = p_base.parent
                show_folder_path = str(p_par.parent if p_par.name.startswith("Season ") else p_par)

        card_mode = "both" if (s["has_strm"] and s["has_mp4"]) else ("mp4" if s["has_mp4"] else "strm")
        export_label = f"🔗 {t('btn_export_all', lang)}"
        export_show_btn = f'''
            <button type="button" class="btn-sm" style="background:#059669; padding:5px 9px;" onclick="exportShowHardlink(\'{html.escape(s_title)}\')" title="{export_label}">{export_label}</button>
        ''' if s["has_mp4"] else ""

        del_show_title = ("🗑️ " + t("lib_del_all_movies", lang)) if is_movie_grp else ("🗑️ " + t("lib_del_show_files", lang))
        card_border_style = 'border-left: 4px solid #f59e0b;' if is_movie_grp else ''

        prov_tag = s["provider"].lower()
        sub_tag = 'true' if s.get('has_sub') else 'false'
        sub_badge = f'<span class="badge" style="background:#78350f; color:#fde68a; font-weight:600;">🔔 {html.escape(t("lbl_subscribed", lang))}</span>' if s.get('has_sub') else ''

        shows_cards_html += f'''
        <div class="card show-card" data-mode="{card_mode}" data-provider="{prov_tag}" data-movie="{'true' if is_movie_grp else 'false'}" data-sub="{sub_tag}" style="margin-bottom:12px; {card_border_style}">
            <div class="card-head">
                <div style="display:flex; align-items:center; flex-wrap:wrap; gap:6px;">
                    <input type="checkbox" class="show-batch-cb" value="{html.escape(s_title)}" data-dir="{html.escape(show_folder_path)}" onchange="updateBatchToolbar()" title="{s_title} auswählen" style="margin-right:4px; transform:scale(1.15); cursor:pointer;">
                    <strong style="font-size:1.05rem;">{html.escape(s_title)}</strong>
                    <span class="badge">{html.escape(s_chan)}</span>
                    <span class="cat-pill">{html.escape(s_cat)}</span>
                    <span class="badge ok ep-count-badge">{len(eps)}</span>
                    {badges_html}
                    {sub_badge}
                    <span class="muted" style="margin-left:6px; font-size:0.8rem;">{added_date}</span>
                </div>
                <div style="display:flex; align-items:center; gap:4px; flex-wrap:wrap;">
                    {fetch_all_btn} {download_all_btn} {export_show_btn}
                    <button type="button" class="btn-danger-sm" style="background:#dc2626; padding:5px 10px; font-weight:600;" data-show="{html.escape(s_title, quote=True)}" data-dir="{html.escape(show_folder_path, quote=True)}" onclick="deleteSingleShowFromBtn(event, this)" title="{del_show_title}">{del_show_title}</button>
                </div>
            </div>
            <details style="margin-top:8px;" class="show-ep-details">
                <summary class="muted" style="cursor:pointer; font-size:0.85rem; font-weight:500;">{html.escape(t("lbl_show_items", lang))} ({len(eps)}) ▾</summary>
                <div style="display:flex; justify-content:space-between; align-items:center; margin:8px 0 4px 0; background:#161922; padding:6px 10px; border-radius:5px;">
                    <label class="chk" style="font-size:0.82rem; cursor:pointer;">
                        <input type="checkbox" class="select-all-eps-cb" onchange="toggleSelectAllEpisodes(this)"> {html.escape(t("lbl_select_all", lang))}
                    </label>
                    <button type="button" class="btn-danger-sm ep-batch-delete-btn" style="display:none; font-weight:600; padding:4px 10px;" onclick="batchDeleteSelectedEpisodes(this)">🗑️ {html.escape(t("delete_selected", lang))}</button>
                </div>
                <table style="margin-top:4px; width:100%;">
                    <thead>
                        <tr>
                            <th style="width:24px;"></th>
                            <th>{html.escape(t("th_title", lang))}</th>
                            <th>{html.escape(t("th_mode", lang))}</th>
                            <th>{html.escape(t("th_chan_date", lang) if is_movie_grp else t("th_date", lang))}</th>
                            <th style="text-align:right;">Aktion</th>
                        </tr>
                    </thead>
                    <tbody>{ep_rows}</tbody>
                </table>
            </details>
        </div>
        '''

    def get_sub_status(s_item):
        clean_s = re.sub(r"\s*\([^\)]+\)$", "", s_item.get("show") or "").strip().lower()
        prov_key = (s_item.get("provider") or "mediathek").lower()
        k = f"{prov_key}_{clean_s}"
        show_obj = shows_map.get(k)
        ep_c = len(show_obj["episodes"]) if show_obj else 0
        if ep_c > 0:
            return f'<span class="badge ok">{ep_c} {html.escape(t("lbl_episodes", lang))}</span>'
        return '<span class="badge" style="background:#7f1d1d; color:#fca5a5;">{html.escape(t("lib_inactive_sub", lang))}</span>'

    active_subs = [s for s in subs if s.get("status") != "paused"]
    paused_subs = [s for s in subs if s.get("status") == "paused"]

    active_sub_rows = "".join(
        f'''<tr>
            <td><strong>{html.escape(s['show'])}</strong> ({html.escape(s.get('channel',''))})</td>
            <td><span class="cat-pill">{html.escape(s.get('category','Serien'))}</span></td>
            <td>{get_sub_status(s)}</td>
            <td>{html.escape(s.get('mode','strm').upper())}</td>
            <td style="text-align:right;">
                <form method="post" action="/sub/pause/{s['id']}" style="display:inline;" onsubmit="showInstantProgress(UI.js_pausing_sub);">
                    <button type="submit" class="btn-sm" style="background:#d97706; color:#fff; font-weight:500;" title="{html.escape(t("lib_pause_title", lang))}">⏸️ {html.escape(t("btn_pause", lang))}</button>
                </form>
                <form method="post" action="/sub/delete-with-files/{s['id']}" style="display:inline; margin-left:4px;" onsubmit="if(confirm(UI.js_confirm_cancel_sub_files)){{showInstantProgress(UI.js_deleting_sub); return true;}} return false;">
                    <button type="submit" class="btn-danger-sm" style="background:#dc2626;" title="{html.escape(t("lib_del_with_files_title", lang))}">🗑️ {html.escape(t("btn_cancel_del", lang))}</button>
                </form>
                <form method="post" action="/show/download-all" style="display:inline; margin-left:6px;" onsubmit="showInstantProgress(UI.js_starting_mp4);">
                    <input type="hidden" name="show_name" value="{html.escape(s['show'])}">
                    <button type="submit" class="btn-sm" style="background:#2563eb;">{html.escape(t("btn_dl_all_mp4", lang))}</button>
                </form>
            </td>
        </tr>'''
        for s in active_subs
    )

    paused_sub_rows = "".join(
        f'''<tr>
            <td><strong style="color:#fcd34d;">{html.escape(s['show'])}</strong> ({html.escape(s.get('channel',''))})</td>
            <td><span class="cat-pill">{html.escape(s.get('category','Serien'))}</span></td>
            <td>{get_sub_status(s)}</td>
            <td>{html.escape(s.get('mode','strm').upper())}</td>
            <td style="text-align:right;">
                <form method="post" action="/sub/resume/{s['id']}" style="display:inline;" onsubmit="showInstantProgress(UI.js_resuming_sub);">
                    <button type="submit" class="btn-sm" style="background:#15803d; color:#fff; font-weight:600;" title="{html.escape(t("lib_resume_title", lang))}">▶️ {html.escape(t("btn_resume", lang))}</button>
                </form>
                <form method="post" action="/sub/delete/{s['id']}" style="display:inline; margin-left:4px;" onsubmit="return confirm(UI.js_confirm_remove_paused);">
                    <button type="submit" class="btn-sm" style="background:#4b5563;" title="{html.escape(t("lib_remove_title", lang))}">{html.escape(t("btn_remove", lang))}</button>
                </form>
                <form method="post" action="/sub/delete-with-files/{s['id']}" style="display:inline; margin-left:4px;" onsubmit="if(confirm(UI.js_confirm_del_paused_files)){{showInstantProgress(UI.js_deleting_sub); return true;}} return false;">
                    <button type="submit" class="btn-danger-sm" style="background:#dc2626;" title="{html.escape(t("lib_del_with_files_title", lang))}">🗑️ {html.escape(t("btn_del_with_files", lang))}</button>
                </form>
            </td>
        </tr>'''
        for s in paused_subs
    )


    region_tabs_catalog = "".join([
        f'<a href="/?tab=catalog&region={r_key}" class="preset-pill {"active" if region==r_key else ""}">{r_val["flag"]} {html.escape(r_val["label"])}</a>'
        for r_key, r_val in EUROPEAN_REGIONS.items()
    ])

    eu_catalog_cards_html = ""
    if region != "dach":
        for item_eu in EUROPEAN_CATALOG_PRESETS.get(region, EUROPEAN_CATALOG_PRESETS["intl"]):
            eu_catalog_cards_html += f"""
            <div class="preset-row">
              <div>
                <strong>{html.escape(item_eu["title"])}</strong>
                <div class="muted" style="font-size:0.82rem;">{html.escape(item_eu["desc"])}</div>
              </div>
              <div style="display:flex; gap:8px;">
                <a href="/?tab=discover&region={region}&source=oerr" class="btn-sm" style="text-decoration:none; background:#0284c7;">{html.escape(t("cat_eu_open", lang))}</a>
                <a href="/?tab=search&region={region}&q={urllib.parse.quote(item_eu["query"])}" class="btn-sm" style="text-decoration:none; background:#15803d;">{html.escape(t("cat_eu_search", lang))}</a>
              </div>
            </div>
            """

    region_tabs_discover = "".join([
        f'<a href="/?tab=discover&region={r_key}&source={html.escape(source)}&preset=all&genre={html.escape(genre)}" class="preset-pill {"active" if region==r_key else ""}">{r_val["flag"]} {html.escape(r_val["label"])}</a>'
        for r_key, r_val in EUROPEAN_REGIONS.items()
    ])

    region_tabs_search = "".join([
        f'<a href="/?tab=search&region={r_key}&q={urllib.parse.quote(q)}" class="preset-pill {"active" if region==r_key else ""}">{r_val["flag"]} {html.escape(r_val["label"])}</a>'
        for r_key, r_val in EUROPEAN_REGIONS.items()
    ])

    yt_channel_pills = f'<a href="/?tab=discover&region={region}&source=youtube&preset=all&genre={genre}" class="preset-pill {"active" if preset=="all" else ""}">🎬 {html.escape(t("all_channels", lang))}</a> <a href="/?tab=discover&region={region}&source=youtube&preset=feelfree&genre={genre}" class="preset-pill {"active" if preset=="feelfree" else ""}">🔓 {html.escape(t("feel_free", lang))}</a>'
    for ch_key, (ch_label, _aliases) in EUROPEAN_REGIONS.get(region, EUROPEAN_REGIONS["dach"]).get("yt_channels", {}).items():
        yt_channel_pills += f' <a href="/?tab=discover&region={region}&source=youtube&preset={ch_key}&genre={genre}" class="preset-pill {"active" if preset==ch_key else ""}">{html.escape(ch_label)}</a>'

    arte_lang_pills = ""
    if region == "arte" and source == "oerr":
        arte_lang_pills = '<div class="discover-presets-bar" style="margin-bottom:8px;"><span class="muted" style="font-size:0.8rem; margin-right:4px;">Arte Lang:</span>' + "".join([
            f'<a href="/?tab=discover&region=arte&source=oerr&arte_lang={al}&genre={genre}" class="preset-pill {"active" if arte_lang==al else ""}">{al.upper()}</a>'
            for al in ("en", "de", "fr", "es", "it", "pl")
        ]) + '</div>'

    lang_switch_html = f"""
    <div style="display:flex; align-items:center; gap:10px;">
      <span style="font-size:0.82rem; color:#6b7280;">{html.escape(t('edition_badge', lang))}</span>
      <div style="display:inline-flex; background:#161920; border:1px solid #2e3440; border-radius:6px; overflow:hidden;">
        <button type="button" onclick="setUiLanguage('en')" style="border:none; padding:3px 9px; cursor:pointer; font-size:0.78rem; font-weight:600; background:{'#2563eb' if lang=='en' else 'transparent'}; color:{'#fff' if lang=='en' else '#9ca3af'};">EN</button>
        <button type="button" onclick="setUiLanguage('de')" style="border:none; padding:3px 9px; cursor:pointer; font-size:0.78rem; font-weight:600; background:{'#2563eb' if lang=='de' else 'transparent'}; color:{'#fff' if lang=='de' else '#9ca3af'};">DE</button>
      </div>
    </div>
    """

    return f"""<!doctype html>
<html lang="{lang}">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Mediathek-STRM</title>
<style>
  body {{ font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, Helvetica, Arial, sans-serif; background: #0f1115; color: #d1d5db; margin: 0; padding: 18px; line-height: 1.4; }}
  .nav-bar {{ display: flex; justify-content: space-between; align-items: center; border-bottom: 1px solid #232730; padding-bottom: 10px; margin-bottom: 18px; flex-wrap: wrap; gap: 8px; }}
  .nav {{ display: flex; gap: 8px; flex-wrap: wrap; }}
  .nav a {{ color: #9ca3af; text-decoration: none; padding: 6px 12px; border-radius: 5px; font-weight: 500; font-size: 0.92rem; }}
  .nav a.active {{ background: #2563eb; color: #fff; }}
  input, select {{ background: #161920; border: 1px solid #2e3440; color: #fff; padding: 6px 10px; border-radius: 5px; font-size: 0.9rem; }}
  .btn {{ background: #2563eb; color: #fff; border: none; padding: 6px 12px; border-radius: 5px; cursor: pointer; font-weight: 500; font-size: 0.9rem; }}
  .btn-sm {{ background: #374151; color: #fff; border: none; padding: 4px 8px; border-radius: 4px; cursor: pointer; font-size: 0.8rem; }}
  .btn-danger-sm {{ background: #991b1b; color: #fff; border: none; padding: 4px 8px; border-radius: 4px; cursor: pointer; font-size: 0.8rem; }}
  .btn-sync {{ background: #15803d; color: #fff; border: none; padding: 8px 16px; border-radius: 5px; cursor: pointer; font-weight: 600; font-size: 0.95rem; }}
  .card {{ background: #14171e; border: 1px solid #222630; border-radius: 6px; padding: 12px; margin-bottom: 10px; }}
  .card-head {{ display: flex; justify-content: space-between; align-items: center; flex-wrap: wrap; gap: 8px; }}
  .inline-form {{ display: flex; gap: 8px; align-items: center; flex-wrap: wrap; }}
  .badge {{ background: #2a303c; color: #9ca3af; padding: 2px 6px; border-radius: 4px; font-size: 0.78rem; }}
  .badge.ok {{ background: #14532d; color: #86efac; }}
  .cat-pill {{ background: #1e3a5f; color: #93c5fd; padding: 2px 6px; border-radius: 4px; font-size: 0.78rem; }}
  .muted {{ color: #6b7280; font-size: 0.85rem; }}
  .err {{ color: #ef4444; }}
  .chk {{ font-size: 0.85rem; display: flex; align-items: center; gap: 5px; cursor: pointer; }}
  table {{ width: 100%; border-collapse: collapse; background: #14171e; border-radius: 6px; overflow: hidden; }}
  th, td {{ padding: 8px 10px; border-bottom: 1px solid #222630; text-align: left; font-size: 0.88rem; }}
  th {{ background: #1a1e27; font-size: 0.78rem; text-transform: uppercase; color: #9ca3af; }}
  .progress-wrap {{
    display: none;
    position: fixed;
    top: 14px;
    right: 18px;
    width: 420px;
    max-width: calc(100vw - 36px);
    z-index: 10000;
    background: #14171e;
    border: 1px solid #3b82f6;
    box-shadow: 0 10px 25px rgba(0,0,0,0.7);
    padding: 10px 14px;
    border-radius: 8px;
    font-size: 0.88rem;
    resize: vertical;
    overflow-y: auto;
    min-height: 110px;
    max-height: 85vh;
  }}
  .bar-bg {{ background: #222630; height: 8px; border-radius: 4px; overflow: hidden; margin-top: 6px; }}
  .bar-fill {{ background: #2563eb; height: 100%; width: 0%; transition: width 0.3s; }}
  .form-grid {{ display: grid; gap: 10px; max-width: 550px; }}
  .form-grid label {{ display: flex; flex-direction: column; gap: 4px; font-size: 0.88rem; }}

  .discover-tabs-bar {{
    display: flex;
    gap: 8px;
    flex-wrap: wrap;
    margin-bottom: 12px;
    border-bottom: 1px solid #232834;
    padding-bottom: 10px;
  }}
  .discover-source-btn {{
    background: #171b22;
    border: 1px solid #282e39;
    color: #94a3b8;
    padding: 8px 14px;
    border-radius: 6px;
    font-size: 0.9rem;
    font-weight: 600;
    cursor: pointer;
    text-decoration: none;
    transition: all 0.15s ease;
    display: inline-flex;
    align-items: center;
    gap: 6px;
  }}
  .discover-source-btn:hover {{ color: #fff; border-color: #3b82f6; }}
  .discover-source-btn.active {{
    background: #1e293b;
    color: #38bdf8;
    border-color: #38bdf8;
    box-shadow: 0 0 12px rgba(56, 189, 248, 0.2);
  }}
  .discover-presets-bar {{
    display: flex;
    gap: 6px;
    flex-wrap: wrap;
    margin-bottom: 14px;
    align-items: center;
  }}
  .preset-pill {{
    background: #12151b;
    border: 1px solid #232834;
    color: #cbd5e1;
    padding: 5px 12px;
    border-radius: 16px;
    font-size: 0.82rem;
    text-decoration: none;
    transition: all 0.15s;
    display: inline-flex;
    align-items: center;
    gap: 5px;
  }}
  .preset-pill:hover {{ background: #1e293b; color: #fff; border-color: #475569; }}
  .preset-pill.active {{ background: #0284c7; color: #fff; border-color: #38bdf8; font-weight: 600; }}

  .discover-grid {{
    display: grid;
    grid-template-columns: repeat(auto-fill, minmax(230px, 1fr));
    gap: 16px;
    margin-top: 14px;
  }}
  .discover-card {{
    background: #171b22;
    border: 1px solid #282e39;
    border-radius: 8px;
    overflow: hidden;
    display: flex;
    flex-direction: column;
    transition: transform 0.18s ease, border-color 0.18s ease, box-shadow 0.18s ease;
  }}
  .discover-card:hover {{
    transform: translateY(-3px);
    border-color: #3b82f6;
    box-shadow: 0 8px 24px rgba(0,0,0,0.5);
  }}
  .discover-poster-wrap {{
    position: relative;
    width: 100%;
    padding-top: 56.25%;
    background: #0d1117;
    overflow: hidden;
  }}
  .discover-poster {{
    position: absolute;
    top: 0; left: 0; width: 100%; height: 100%;
    object-fit: cover;
    background: #111827;
  }}
  .discover-badge-top {{
    position: absolute;
    top: 8px; left: 8px;
    background: rgba(15, 23, 42, 0.88);
    backdrop-filter: blur(4px);
    padding: 2px 7px;
    border-radius: 4px;
    font-size: 0.72rem;
    font-weight: 600;
    color: #38bdf8;
    border: 1px solid rgba(56, 189, 248, 0.3);
  }}
  .discover-badge-dur {{
    position: absolute;
    bottom: 8px; right: 8px;
    background: rgba(0, 0, 0, 0.88);
    padding: 2px 6px;
    border-radius: 4px;
    font-size: 0.72rem;
    font-weight: 500;
    color: #e2e8f0;
  }}
  .discover-content {{
    padding: 12px;
    display: flex;
    flex-direction: column;
    flex-grow: 1;
    justify-content: space-between;
  }}
  .discover-title {{
    font-size: 0.95rem;
    font-weight: 600;
    color: #f1f5f9;
    margin: 0 0 4px 0;
    line-height: 1.3;
    display: -webkit-box;
    -webkit-line-clamp: 2;
    -webkit-box-orient: vertical;
    overflow: hidden;
  }}
  .discover-meta {{
    font-size: 0.78rem;
    color: #94a3b8;
    margin-bottom: 6px;
  }}
  .discover-desc {{
    font-size: 0.82rem;
    color: #cbd5e1;
    line-height: 1.4;
    display: -webkit-box;
    -webkit-line-clamp: 3;
    -webkit-box-orient: vertical;
    overflow: hidden;
    margin-bottom: 12px;
  }}
  .discover-actions {{
    display: grid;
    grid-template-columns: 1fr 1fr;
    gap: 6px;
    margin-top: auto;
  }}
  .discover-btn-strm {{
    background: #0284c7;
    color: #fff;
    border: none;
    padding: 6px 8px;
    border-radius: 4px;
    font-size: 0.78rem;
    font-weight: 600;
    cursor: pointer;
    text-align: center;
    transition: background 0.15s;
  }}
  .discover-btn-strm:hover {{ background: #0369a1; }}
  .discover-btn-dl {{
    background: #2563eb;
    color: #fff;
    border: none;
    padding: 6px 8px;
    border-radius: 4px;
    font-size: 0.78rem;
    font-weight: 600;
    cursor: pointer;
    text-align: center;
    transition: background 0.15s;
  }}
  .discover-btn-dl:hover {{ background: #1d4ed8; }}

  .preset-row {{ display: flex; align-items: center; justify-content: space-between; padding: 8px 10px; border-bottom: 1px solid #1f232b; gap: 12px; }}
  .preset-row:last-child {{ border-bottom: none; }}
  .preset-label {{ display: flex; align-items: center; gap: 8px; font-size: 0.92rem; cursor: pointer; min-width: 260px; }}
  .shows-preview {{ font-size: 0.8rem; color: #6b7280; text-align: right; }}

    .filter-tab-btn {{ background:transparent; border:none; color:#94a3b8; padding:4px 10px; border-radius:4px; font-size:0.8rem; cursor:pointer; font-weight:500; transition:all 0.15s; }}
    .filter-tab-btn:hover {{ color:#fff; background:#2d3748; }}
    .filter-tab-btn.active {{ color:#38bdf8; background:#1e293b; font-weight:600; }}
    .cat-filter-btn {{ background:transparent; border:none; color:#94a3b8; padding:4px 8px; border-radius:4px; font-size:0.8rem; cursor:pointer; font-weight:500; transition:all 0.15s; }}
    .cat-filter-btn:hover {{ color:#fff; background:#2d3748; }}
    .cat-filter-btn.active {{ color:#38bdf8; background:#1e293b; font-weight:600; }}

</style>
</head>
<body>
  <div class="nav-bar">
    <div class="nav">
      <a href="/?tab=catalog&region={region}" class="{'active' if tab=='catalog' else ''}">{html.escape(t('nav_catalog', lang))}</a>
      <a href="/?tab=discover&region={region}" class="{'active' if tab=='discover' else ''}">✨ {html.escape(t('nav_discover', lang))}</a>
      <a href="/?tab=search&region={region}" class="{'active' if tab=='search' else ''}">{html.escape(t('nav_search', lang))}</a>
      <a href="/?tab=library" class="{'active' if tab=='library' else ''}">{html.escape(t('nav_library', lang))} ({len(sorted_shows)})</a>
      <a href="/?tab=settings" class="{'active' if tab=='settings' else ''}">{html.escape(t('nav_settings', lang))}</a>
    </div>
    {lang_switch_html}
  </div>

  <div id="progressBox" class="progress-wrap" style="min-width:320px; max-width:400px;">
    <div style="display:flex; justify-content:space-between; align-items:center; gap:8px;">
      <div id="progressText" style="overflow:hidden; text-overflow:ellipsis; white-space:nowrap; max-width:260px; font-weight:600;">{html.escape(t("processing", lang))}</div>
      <div style="display:flex; align-items:center; gap:6px;">
        <button type="button" onclick="cancelCurrentTask(event)" class="btn-danger-sm" style="padding:2px 8px; font-weight:600; font-size:0.75rem;">{html.escape(t("cancel", lang))}</button>
        <button type="button" onclick="dismissProgressBox(event)" class="btn-sm" style="padding:2px 8px; font-size:0.8rem; background:#374151; cursor:pointer;" title="{html.escape(t('close_title', lang))}">✕</button>
      </div>
    </div>
    <div class="bar-bg"><div id="progressFill" class="bar-fill"></div></div>
    <div id="downloadsQueueList" style="margin-top:8px; display:none; border-top:1px solid #2d3748; padding-top:6px; font-size:0.8rem; max-height:180px; overflow-y:auto;">
    </div>
  </div>

  {f'''
  <div class="card" style="margin-bottom:14px;">
    <div style="display:flex; justify-content:space-between; align-items:center; flex-wrap:wrap; gap:10px; margin-bottom:10px;">
      <div>
        <strong>{html.escape(t("cat_header", lang))}</strong>
        <div class="muted" style="font-size:0.85rem;">{html.escape(t("cat_desc", lang))}</div>
      </div>
      {f'<form method="post" action="/catalog/sync"><button type="submit" class="btn-sync">{html.escape(t("cat_sync_now", lang))}</button></form>' if region == 'dach' else ''}
    </div>
    <div class="discover-presets-bar">
      <span class="muted" style="font-size:0.8rem; margin-right:4px;">{html.escape(t("region_label", lang))}</span>
      {region_tabs_catalog}
    </div>
  </div>

  {f'''
  <form method="post" action="/catalog/config">
    <div class="card" style="margin-bottom:14px;">
      <div style="display:flex; justify-content:space-between; align-items:center; flex-wrap:wrap; gap:12px;">
        <div style="display:flex; gap:14px; align-items:center; flex-wrap:wrap;">
          <label class="chk">
            <input type="checkbox" name="catalog_enabled" {'checked' if cfg.get('catalog_enabled', False) else ''}> {html.escape(t("enabled", lang))}
          </label>
          <label class="chk">
            <input type="checkbox" name="catalog_auto_sync" {'checked' if cfg.get('catalog_auto_sync', False) else ''}> {html.escape(t("periodic_sync", lang))}
          </label>
        </div>
        <div class="inline-form">
          <label style="font-size:0.85rem;">{html.escape(t("import_mode", lang))}
            <select name="catalog_mode">
              <option value="strm" {'selected' if current_cat_mode=='strm' else ''}>STRM (0 MB)</option>
              <option value="mp4" {'selected' if current_cat_mode=='mp4' else ''}>MP4</option>
            </select>
          </label>
          <label style="font-size:0.85rem;">{html.escape(t("max_eps", lang))}
            <input type="number" name="catalog_max_episodes" value="{max_eps}" min="1" max="50" style="width:55px;">
          </label>
          <button type="submit" class="btn">{html.escape(t("save", lang))}</button>
        </div>
      </div>
    </div>

    <div class="card" style="padding:4px 0; margin-bottom:16px;">
      {catalog_cards_html}
    </div>
    <div style="text-align:right; margin-bottom:20px;">
      <button type="submit" class="btn">{html.escape(t("save_selection", lang))}</button>
    </div>
  </form>
  ''' if region == 'dach' else f'''
  <div class="card" style="padding:4px 0; margin-bottom:14px;">
    {eu_catalog_cards_html}
  </div>
  <div class="muted" style="font-size:0.82rem; margin-bottom:18px;">{html.escape(t("cat_eu_note", lang))}</div>
  '''}
  ''' if tab == 'catalog' else ''}


  {f'''
  <div class="card" style="margin-bottom:14px;">
    <div style="display:flex; justify-content:space-between; align-items:center; flex-wrap:wrap; gap:10px; margin-bottom:12px;">
      <div>
        <h3 style="margin:0;">✨ {html.escape(t('disc_title', lang))}</h3>
        <p class="muted" style="margin:4px 0 0 0;">{html.escape(t('disc_desc', lang))}</p>
      </div>
    </div>

    <div class="discover-presets-bar" style="margin-bottom:10px;">
      <span class="muted" style="font-size:0.8rem; margin-right:4px;">{html.escape(t('region_label', lang))}</span>
      {region_tabs_discover}
    </div>

    <div class="discover-tabs-bar">
      <a href="/?tab=discover&region={region}&source=oerr&preset=all" class="discover-source-btn {'active' if source=='oerr' else ''}">🏛️ {html.escape(t('src_oerr', lang))}</a>
      <a href="/?tab=discover&region={region}&source=youtube&preset=all" class="discover-source-btn {'active' if source=='youtube' else ''}">🍿 {html.escape(t('src_youtube', lang))}</a>
      <a href="/?tab=discover&region={region}&source=archive&preset=noir" class="discover-source-btn {'active' if source=='archive' else ''}">📜 {html.escape(t('src_archive', lang))}</a>
    </div>

    {arte_lang_pills}

    {f'''
    <div class="discover-presets-bar" style="margin-bottom:8px;">
      <span class="muted" style="font-size:0.8rem; margin-right:4px;">{html.escape(t('channel_label', lang))}</span>
      {yt_channel_pills}
    </div>
    ''' if source == 'youtube' else ''}

    <div class="discover-presets-bar" style="margin-bottom:12px;">
      <span class="muted" style="font-size:0.8rem; margin-right:4px;">{html.escape(t('genre_label', lang))}</span>
      <a href="/?tab=discover&region={region}&source={source}&preset={preset}&genre=all" class="preset-pill {'active' if genre=='all' else ''}">✨ {html.escape(t('all_genres', lang))}</a>
      <a href="/?tab=discover&region={region}&source={source}&preset={preset}&genre=action" class="preset-pill {'active' if genre=='action' else ''}">💥 {html.escape(t('genre_action', lang))}</a>
      <a href="/?tab=discover&region={region}&source={source}&preset={preset}&genre=scifi" class="preset-pill {'active' if genre=='scifi' else ''}">🛸 {html.escape(t('genre_scifi', lang))}</a>
      <a href="/?tab=discover&region={region}&source={source}&preset={preset}&genre=krimi" class="preset-pill {'active' if genre=='krimi' else ''}">🕵️ {html.escape(t('genre_krimi', lang))}</a>
      <a href="/?tab=discover&region={region}&source={source}&preset={preset}&genre=horror" class="preset-pill {'active' if genre=='horror' else ''}">😱 {html.escape(t('genre_horror', lang))}</a>
      <a href="/?tab=discover&region={region}&source={source}&preset={preset}&genre=western" class="preset-pill {'active' if genre=='western' else ''}">🤠 {html.escape(t('genre_western', lang))}</a>
      <a href="/?tab=discover&region={region}&source={source}&preset={preset}&genre=comedy" class="preset-pill {'active' if genre=='comedy' else ''}">😂 {html.escape(t('genre_comedy', lang))}</a>
      <a href="/?tab=discover&region={region}&source={source}&preset={preset}&genre=drama" class="preset-pill {'active' if genre=='drama' else ''}">🎭 {html.escape(t('genre_drama', lang))}</a>
      <a href="/?tab=discover&region={region}&source={source}&preset={preset}&genre=doku" class="preset-pill {'active' if genre=='doku' else ''}">🌍 {html.escape(t('genre_doku', lang))}</a>
      {f'<a href="/?tab=discover&region={region}&source={source}&preset={preset}&genre=kinder" class="preset-pill ' + ('active' if genre=='kinder' else '') + f'">👶 {html.escape(t("genre_kinder", lang))}</a>' if source == 'oerr' else ''}
    </div>

    <form method="get" action="/" class="inline-form" style="margin-top:6px;">
      <input type="hidden" name="tab" value="discover">
      <input type="hidden" name="region" value="{html.escape(region)}">
      <input type="hidden" name="source" value="{html.escape(source)}">
      <input type="hidden" name="preset" value="{html.escape(preset)}">
      <input type="hidden" name="genre" value="{html.escape(genre)}">
      <input type="text" name="q" value="{html.escape(q)}" placeholder="{html.escape(t('disc_search_ph', lang))}" style="min-width:320px;">
      <button type="submit" class="btn">{html.escape(t('browse_btn', lang))}</button>
      {f'<a href="/?tab=discover&region={region}&source={source}&preset={preset}&genre={genre}" class="btn-sm" style="background:#4b5563; text-decoration:none; padding:6px 10px;">{html.escape(t("reset_filter", lang))}</a>' if q else ''}
    </form>
  </div>

  <div style="display:flex; justify-content:space-between; align-items:center; margin:16px 0 8px 0; flex-wrap:wrap; gap:8px;">
    <div style="display:flex; align-items:center; gap:8px; flex-wrap:wrap;">
      <h4 style="margin:0; font-weight:600; color:#e2e8f0;">{html.escape(discover_title)} ({len(discover_items)} {html.escape(t('results_count', lang))})</h4>
      {f'<span class="badge" style="background:#0f172a; color:#38bdf8; border:1px solid #0284c7;">⚡ {html.escape(t("disc_cached", lang))}</span>' if discover_from_cache else ''}
      <a href="/?tab=discover&region={region}&source={source}&preset={preset}&genre={genre}&q={urllib.parse.quote(q)}&arte_lang={arte_lang}&refresh=1" class="btn-sm" style="text-decoration:none; background:#1e293b; border:1px solid #334155; padding:3px 9px; font-size:0.78rem;">🔄 {html.escape(t("disc_refresh", lang))}</a>
    </div>
    <span class="muted" style="font-size:0.82rem;">⚡ {html.escape(t('strm_mp4_legend', lang))}</span>
  </div>

  <div class="discover-grid">
    {discover_cards_html}
  </div>
  ''' if tab == 'discover' else ''}



  {f'''
  <div class="card" style="margin-bottom:14px;">
    <h3 style="margin-top:0;">{html.escape(t('search_header', lang))}</h3>
    <p class="muted" style="margin-top:0;">{html.escape(t('search_desc', lang))}</p>
    <div class="discover-presets-bar" style="margin-bottom:10px;">
      <span class="muted" style="font-size:0.8rem; margin-right:4px;">{html.escape(t('region_label', lang))}</span>
      {region_tabs_search}
    </div>
    <form method="get" action="/" class="inline-form">
      <input type="hidden" name="tab" value="search">
      <input type="hidden" name="region" value="{html.escape(region)}">
      <input type="text" name="q" value="{html.escape(q)}" placeholder="{html.escape(t('search_ph', lang))}" style="min-width:280px;" required>
      {render_channel_select(channel) if region == 'dach' else ''}
      <button type="submit" class="btn">{html.escape(t('search_btn', lang))}</button>
    </form>
    {f"""
    <div style="margin-top:12px; display:flex; align-items:center; flex-wrap:wrap; gap:6px;">
      <span class="muted" style="font-size:0.82rem; margin-right:2px;">{html.escape(t("recent_searches", lang))}</span>
      {"".join([f'''<span class="badge" style="background:#1e293b; color:#93c5fd; padding:3px 8px; border-radius:12px; display:inline-flex; align-items:center; gap:5px;">
        <a href="/?tab=search&q={urllib.parse.quote(term)}" style="color:#93c5fd; text-decoration:none; font-size:0.84rem;">🔍 {html.escape(term)}</a>
        <button type="button" onclick="removeSearchTerm(event, \'{html.escape(term)}\')" style="background:none; border:none; color:#64748b; cursor:pointer; font-size:0.85rem; line-height:1; padding:0 2px;" title="Aus Verlauf entfernen">✕</button>
      </span>''' for term in state.get("search_history", [])])}
      <button type="button" onclick="clearSearchHistory()" style="background:none; border:none; color:#ef4444; font-size:0.78rem; cursor:pointer; margin-left:8px;" title="Suchverlauf leeren">✕ {html.escape(t("clear_history", lang))}</button>
    </div>
    """ if state.get("search_history") else ""}
  </div>
  {search_html}
  ''' if tab == 'search' else ''}

  {f'''
  <div class="card" style="margin-bottom:14px;">
    <div style="display:flex; justify-content:space-between; align-items:center; flex-wrap:wrap; gap:10px;">
      <div>
        <strong>{html.escape(t("lib_overview", lang))}</strong>
        <span class="muted" style="margin-left:8px;">{len(sorted_shows)} {html.escape(t("lib_shows_label", lang))} | {count_strm} STRM Streams | {count_mp4} Lokale MP4s</span>
      </div>
      <div style="display:flex; gap:8px; flex-wrap:wrap;">
        <form method="post" action="/library/cleanup-dead-links" style="display:inline;">
          <button type="submit" class="btn-sm" style="background:#dc2626; padding:8px 12px; font-weight:600;" title="{html.escape(t("cleanup_dead_title", lang))}">🧹 {html.escape(t("cleanup_dead", lang))}</button>
        </form>
        <form method="post" action="/library/cleanup-duplicates" style="display:inline;">
          <button type="submit" class="btn-sm" style="background:#4b5563; padding:8px 12px; font-weight:600;" title="{html.escape(t("cleanup_dups_title", lang))}">🧹 {html.escape(t("cleanup_dups", lang))}</button>
        </form>
        <form method="post" action="/catalog/sync" style="display:inline;">
          <button type="submit" class="btn-sync">{html.escape(t("cat_sync_now", lang))}</button>
        </form>
      </div>
    </div>
  </div>

  <div style="display:flex; justify-content:space-between; align-items:center; margin:16px 0 8px 0; flex-wrap:wrap; gap:8px;">
    <h4 style="margin:0;">{html.escape(t("active_subs", lang))} ({len(subs)})</h4>
    <div style="display:flex; gap:6px;">
      <form method="post" action="/subs/cleanup-inactive" style="display:inline;">
        <button type="submit" class="btn-sm" style="background:#b91c1c; padding:4px 8px; font-weight:600;" title="">🧹 {html.escape(t("cleanup_inactive_subs", lang))}</button>
      </form>
      <form method="post" action="/subs/clear-all" style="display:inline;" onsubmit="return confirm(UI.cancel_all_confirm);">
        <button type="submit" class="btn-sm" style="background:#4b5563; padding:4px 8px;">❌ {html.escape(t("cancel_all_subs", lang))}</button>
      </form>
    </div>
  </div>
  <div class="card" style="margin-bottom:18px;">
    {f"""
    <table>
      <thead><tr><th>{html.escape(t("th_title", lang))}</th><th>{html.escape(t("th_folder", lang))}</th><th>{html.escape(t("th_status", lang))}</th><th>{html.escape(t("th_mode", lang))}</th><th style="text-align:right;">Aktion</th></tr></thead>
      <tbody>{active_sub_rows}</tbody>
    </table>
    """ if active_subs else f"<span class='muted'>{html.escape(t('no_active_subs', lang))}</span>"}
  </div>

  <div class="card" style="margin-bottom:14px; border-left: 3px solid #d97706;">
    <div class="card-head" style="margin-bottom:8px;">
      <div>
        <strong>{html.escape(t("paused_subs", lang))}</strong>
        <span class="badge" style="background:#78350f; color:#fde68a; margin-left:6px;">{len(paused_subs)}</span>
        <span class="muted" style="margin-left:8px; font-size:0.83rem;">{html.escape(t("paused_subs_desc", lang))}</span>
      </div>
    </div>
    {f"""
    <table>
      <thead><tr><th>{html.escape(t("th_title", lang))}</th><th>{html.escape(t("th_folder", lang))}</th><th>{html.escape(t("th_status", lang))}</th><th>{html.escape(t("th_mode", lang))}</th><th style="text-align:right;">Aktion</th></tr></thead>
      <tbody>{paused_sub_rows}</tbody>
    </table>
    """ if paused_subs else f"<span class='muted'>{html.escape(t('no_paused_subs', lang))}</span>"}
  </div>

  <div style="display:flex; justify-content:space-between; align-items:center; margin:20px 0 10px 0; flex-wrap:wrap; gap:10px;">
    <div style="display:flex; align-items:center; gap:12px; flex-wrap:wrap;">
      <h4 style="margin:0;">{html.escape(t("all_media_folders", lang))} (<span id="visibleShowsCount">{len(sorted_shows)}</span>)</h4>
      <div style="display:inline-flex; gap:4px; background:#1e2430; padding:3px; border-radius:6px;">
        <span class="muted" style="font-size:0.75rem; padding:4px 6px;">{html.escape(t("format_label", lang))}</span>
        <button type="button" class="filter-tab-btn active" onclick="filterMediaCards('all', this)">{html.escape(t("filter_all", lang))}</button>
        <button type="button" class="filter-tab-btn" onclick="filterMediaCards('strm', this)">{html.escape(t("filter_strm", lang))}</button>
        <button type="button" class="filter-tab-btn" onclick="filterMediaCards('mp4', this)">{html.escape(t("filter_mp4", lang))}</button>
      </div>
      <div style="display:inline-flex; gap:4px; background:#1e2430; padding:3px; border-radius:6px; flex-wrap:wrap;">
        <span class="muted" style="font-size:0.75rem; padding:4px 6px;">{html.escape(t("cat_filter_label", lang))}</span>
        <button type="button" class="cat-filter-btn active" onclick="filterCategoryCards('all', this)">{html.escape(t("filter_all", lang))}</button>
        <button type="button" class="cat-filter-btn" onclick="filterCategoryCards('movies', this)">🎬 {html.escape(t("cat_movies", lang))}</button>
        <button type="button" class="cat-filter-btn" onclick="filterCategoryCards('mediathek', this)">🏛️ {html.escape(t("cat_oerr", lang))}</button>
        <button type="button" class="cat-filter-btn" onclick="filterCategoryCards('youtube', this)">🍿 YouTube</button>
        <button type="button" class="cat-filter-btn" onclick="filterCategoryCards('archive', this)">📜 Archive.org</button>
        <button type="button" class="cat-filter-btn" onclick="filterCategoryCards('subs', this)">🔔 {html.escape(t("cat_subs", lang))}</button>
      </div>
    </div>
    <div style="display:flex; align-items:center; gap:12px;">
      <label class="chk" style="font-size:0.86rem; cursor:pointer;">
        <input type="checkbox" id="selectAllShowsCb" onchange="toggleSelectAllShows(this)"> {html.escape(t("select_all_visible", lang))}
      </label>
      <button type="button" id="batchDeleteBtn" class="btn-danger-sm" style="display:none; background:#dc2626; font-weight:600; padding:6px 14px; font-size:0.85rem;" onclick="batchDeleteSelectedShows()">🗑️ {html.escape(t("delete_selected", lang))} (0)</button>
    </div>
  </div>
  <div id="mediaCardsContainer">
    {shows_cards_html if shows_cards_html else f"<div class='card muted'>{html.escape(t('no_media_yet', lang))}</div>"}
  </div>

  <div id="stickyBatchBar" style="display:none; position:fixed; bottom:20px; left:50%; transform:translateX(-50%); background:#1e2430; border:1px solid #3b82f6; box-shadow:0 8px 24px rgba(0,0,0,0.8); padding:10px 20px; border-radius:30px; z-index:9999; align-items:center; gap:16px;">
    <span id="stickyBatchText" style="font-size:0.9rem; font-weight:600; color:#fff;">0 {html.escape(t("selected_folders_suffix", lang))}</span>
    <button type="button" class="btn-danger-sm" style="background:#dc2626; padding:6px 16px; font-weight:600; border-radius:20px;" onclick="batchDeleteSelectedShows()">🗑️ {html.escape(t("delete_selected", lang))}</button>
    <button type="button" onclick="cancelBatchSelection()" style="background:none; border:none; color:#9ca3af; cursor:pointer; font-size:0.85rem;">{html.escape(t("cancel", lang))}</button>
  </div>
  ''' if tab == 'library' else ''}

  {f'''
  <div class="card">
    <h3 style="margin-top:0;">{html.escape(t("set_header", lang))}</h3>
    <form method="post" action="/settings" class="form-grid" style="max-width:620px;">
      <label>
        {html.escape(t("set_media_root", lang))}
        <input type="text" name="media_root" value="{html.escape(cfg.get('media_root','/media'))}" required>
      </label>
      <label>
        {html.escape(t("set_base_url", lang))}
        <input type="text" name="base_url" value="{html.escape(cfg.get('base_url','http://localhost:8082'))}" required>
      </label>

      <div style="border-top:1px solid #222630; padding-top:12px; margin-top:6px;">
        <strong style="color:#93c5fd; font-size:0.95rem;">{html.escape(t("set_jf_title", lang))}</strong>
        <label style="margin-top:8px;">
          {html.escape(t("set_jf_url", lang))}
          <input type="text" name="jellyfin_url" value="{html.escape(cfg.get('jellyfin_url','http://localhost:8096'))}">
        </label>
        <label>
          {html.escape(t("set_jf_key", lang))}
          <input type="text" name="jellyfin_api_key" value="{html.escape(cfg.get('jellyfin_api_key',''))}">
        </label>
        <div style="margin-top:6px;">
          <button type="button" class="btn-sm" onclick="testJellyfin()">{html.escape(t("set_jf_test", lang))}</button>
          <span id="jfResult" style="margin-left:10px; font-size:0.88rem;"></span>
        </div>
      </div>

      <div style="border-top:1px solid #222630; padding-top:12px; margin-top:6px;">
        <strong style="color:#fcd34d; font-size:0.95rem;">{html.escape(t("set_plex_title", lang))}</strong>
        <label style="margin-top:8px;">
          {html.escape(t("set_plex_url", lang))}
          <input type="text" name="plex_url" value="{html.escape(cfg.get('plex_url','http://localhost:32400'))}">
        </label>
        <label>
          {html.escape(t("set_plex_token", lang))}
          <input type="text" name="plex_token" value="{html.escape(cfg.get('plex_token',''))}">
        </label>
        <div style="margin-top:6px;">
          <button type="button" class="btn-sm" onclick="testPlex()">{html.escape(t("set_plex_test", lang))}</button>
          <span id="plexResult" style="margin-left:10px; font-size:0.88rem;"></span>
        </div>
      </div>

      <div style="border-top:1px solid #222630; padding-top:12px; margin-top:6px;">
        <strong style="font-size:0.95rem;">{html.escape(t("set_gen_title", lang))}</strong>
        <label style="margin-top:8px;">
          {html.escape(t("set_lang", lang))}
          <select name="ui_language">
            <option value="en" {'selected' if cfg.get('ui_language','en')=='en' else ''}>English (Default)</option>
            <option value="de" {'selected' if cfg.get('ui_language','en')=='de' else ''}>Deutsch</option>
          </select>
        </label>
        <label>
          {html.escape(t("set_default_region", lang))}
          <select name="default_region">
            {"".join([f'<option value="{rk}" {"selected" if cfg.get("default_region","dach")==rk else ""}>{rv["flag"]} {html.escape(rv["label"])}</option>' for rk, rv in EUROPEAN_REGIONS.items()])}
          </select>
        </label>
        <label style="margin-top:8px;">
          {html.escape(t("set_def_mode", lang))}
          <select name="default_mode">
            <option value="strm" {'selected' if cfg.get('default_mode')=='strm' else ''}>{html.escape(t("set_mode_strm", lang))}</option>
            <option value="mp4" {'selected' if cfg.get('default_mode')=='mp4' else ''}>{html.escape(t("set_mode_mp4", lang))}</option>
          </select>
        </label>
        <label>
          {html.escape(t("set_export_root", lang))}
          <input type="text" name="export_root" value="{html.escape(cfg.get('export_root',''))}" placeholder="{html.escape(t('set_export_ph', lang))}">
        </label>
        <label>
          {html.escape(t("set_sync_interval", lang))}
          <input type="number" name="sync_interval_hours" value="{cfg.get('sync_interval_hours',6)}" min="1" max="168">
        </label>
        <label class="chk">
          <input type="checkbox" name="use_proxy_in_strm" {'checked' if cfg.get('use_proxy_in_strm', False) else ''}>
          {html.escape(t("set_proxy_strm", lang))}
        </label>
        <label class="chk">
          <input type="checkbox" name="auto_cleanup_expired" {'checked' if cfg.get('auto_cleanup_expired', True) else ''}>
          {html.escape(t("set_auto_cleanup", lang))}
        </label>
        <label class="chk">
          <input type="checkbox" name="auto_heal_streams" {'checked' if cfg.get('auto_heal_streams', True) else ''}>
          {html.escape(t("set_auto_heal", lang))}
        </label>
      </div>

      <div style="margin-top:12px;">
        <button type="submit" class="btn">{html.escape(t("set_save_btn", lang))}</button>
      </div>
    </form>
  </div>
  ''' if tab == 'settings' else ''}

  <script>
    const UI = {json.dumps(I18N.get(lang, I18N["en"]))};
    window.instantHoldUntil = 0;
    function showInstantProgress(msg, holdMs) {{
      sessionStorage.removeItem('progressBoxDismissed');
      window.progressBoxDismissed = false;
      window.instantHoldUntil = holdMs ? (Date.now() + holdMs) : 0;
      const box = document.getElementById('progressBox');
      if (box) {{
        box.style.display = 'block';
        document.getElementById('progressText').innerText = msg || UI.processing;
        document.getElementById('progressFill').style.width = holdMs ? '100%' : '35%';
      }}
    }}

    let hideTimeout = null;
    async function checkProgress() {{
      try {{
        const res = await fetch('/api/progress');
        const data = await res.json();
        const box = document.getElementById('progressBox');
        if (!box) return;

        const dls = data.downloads || [];
        const qList = document.getElementById('downloadsQueueList');

        // Update individual episode rows in table if present
        dls.forEach(dl => {{
          const rowBtn = document.getElementById('btn-dl-' + dl.id);
          if (rowBtn) {{
            if (dl.status === 'downloading') {{
              rowBtn.disabled = true;
              const spd = dl.speed ? ' (' + dl.speed + ')' : '';
              rowBtn.innerText = '⏳ ' + dl.percent + '%' + spd;
            }} else if (dl.status === 'failed') {{
              rowBtn.disabled = false;
              rowBtn.innerText = '🔄 ' + UI.js_retry;
              rowBtn.style.background = '#dc2626';
            }} else if (dl.status === 'finished') {{
              rowBtn.outerHTML = '<span class="badge ok" style="background:#065f46; color:#a7f3d0; font-weight:600; padding:3px 8px;">💾 ' + UI.js_dl_done_badge + '</span>';
            }}
          }}
        }});

        const isDismissed = (sessionStorage.getItem('progressBoxDismissed') === 'true' || window.progressBoxDismissed);
        if (isDismissed) return;

        // Multi-Download Queue Rendering
        if (dls.length > 0) {{
          box.style.display = 'block';
          if (hideTimeout) {{ clearTimeout(hideTimeout); hideTimeout = null; }}
          qList.style.display = 'block';
          let qHtml = '<div style="display:flex; justify-content:space-between; align-items:center; margin-bottom:6px;"><span class="muted" style="font-size:0.75rem;">' + UI.queue_label + '</span><button type="button" onclick="clearDownloadsQueue()" style="background:none; border:none; color:#94a3b8; cursor:pointer; font-size:0.72rem;">✕ ' + UI.clear_list + '</button></div>';
          let activeCount = 0;
          dls.forEach(dl => {{
            const isFin = dl.status === 'finished';
            const isFail = dl.status === 'failed';
            const statusIcon = isFin ? '✓' : (isFail ? '✗' : '⬇️');
            const statusColor = isFin ? '#86efac' : (isFail ? '#f87171' : '#38bdf8');
            if (!isFin && !isFail) activeCount++;

            const retryBtn = isFail ? ('<button type="button" class="btn-sm" style="background:#2563eb; padding:2px 6px; font-size:0.7rem; margin-left:6px;" data-id="' + dl.id + '" data-title="' + encodeURIComponent(dl.title || '') + '" onclick="retryDownloadFromBtn(this)">🔄 ' + UI.js_retry + '</button>') : '';
            const spdBadge = (!isFin && !isFail && dl.speed) ? (' <span style="background:#0f172a; border:1px solid #0284c7; color:#38bdf8; font-size:0.7rem; font-weight:600; padding:1px 5px; border-radius:3px; margin-left:6px;">⚡ ' + dl.speed + '</span>') : '';

            qHtml += '<div style="margin-bottom:8px; background:#1e2430; padding:6px; border-radius:4px;">' +
              '<div style="display:flex; justify-content:space-between; align-items:center;">' +
                '<span style="overflow:hidden; text-overflow:ellipsis; white-space:nowrap; max-width:170px; color:' + statusColor + ';">' + statusIcon + ' ' + (dl.title || '') + '</span>' +
                '<span><strong style="color:' + statusColor + ';">' + dl.percent + '%</strong>' + spdBadge + retryBtn + '</span>' +
              '</div>' +
              '<div style="background:#111827; height:5px; border-radius:2px; margin-top:4px;">' +
                '<div style="background:' + statusColor + '; height:100%; width:' + dl.percent + '%; transition:width 0.3s;"></div>' +
              '</div>' +
              (dl.mb_total > 0 ? ('<div style="font-size:0.72rem; color:#9ca3af; display:flex; justify-content:space-between; margin-top:2px;"><span>' + (!isFin && !isFail && dl.speed ? ('⚡ ' + dl.speed) : '') + '</span><span>' + dl.mb_done + ' / ' + dl.mb_total + ' MB</span></div>') : '') +
              (isFail && dl.error ? ('<div style="font-size:0.7rem; color:#fca5a5; margin-top:3px; word-break:break-word;">' + dl.error + '</div>') : '') +
            '</div>';
          }});
          qList.innerHTML = qHtml;
          document.getElementById('progressText').innerText = activeCount > 0 ? (UI.js_dls_active + ' (' + activeCount + ')...') : UI.js_dls_done;
          document.getElementById('progressFill').style.width = activeCount > 0 ? '75%' : '100%';
          if (activeCount === 0 && dls.length > 0 && !hideTimeout) {{
            hideTimeout = setTimeout(() => {{
              dismissProgressBox();
              hideTimeout = null;
            }}, 5000);
          }}
        }} else {{
          if (qList) qList.style.display = 'none';
          if (data.active) {{
            if (hideTimeout) {{ clearTimeout(hideTimeout); hideTimeout = null; }}
            box.style.display = 'block';
            document.getElementById('progressText').innerText = data.current ? data.current : UI.processing;
            document.getElementById('progressFill').style.width = (data.percent || 0) + '%';
          }} else {{
            if (data.last_msg) {{
              box.style.display = 'block';
              document.getElementById('progressFill').style.width = '100%';
              const isErr = data.last_msg.toLowerCase().includes('fehler') || data.last_msg.toLowerCase().includes('error');
              const color = isErr ? '#f87171' : '#86efac';
              const icon = isErr ? '✗ ' : '✓ ';
              document.getElementById('progressText').innerHTML = '<span style="color:' + color + '; font-weight:600;">' + icon + data.last_msg + '</span>';
              if (!hideTimeout) {{
                hideTimeout = setTimeout(() => {{
                  box.style.display = 'none';
                  hideTimeout = null;
                }}, 3500);
              }}
            }} else if (!hideTimeout && box.style.display === 'block') {{
              if (!window.instantHoldUntil || Date.now() >= window.instantHoldUntil) {{
                window.instantHoldUntil = 0;
                box.style.display = 'none';
              }}
            }}
          }}
        }}
      }} catch (e) {{}}
    }}
    setInterval(checkProgress, 1200);

    async function testJellyfin() {{
      const el = document.getElementById('jfResult');
      el.innerHTML = '<span class="muted">' + UI.js_testing + '</span>';
      const jfUrl = document.querySelector('input[name="jellyfin_url"]')?.value || '';
      const jfKey = document.querySelector('input[name="jellyfin_api_key"]')?.value || '';
      try {{
        const res = await fetch('/api/test-jellyfin?url=' + encodeURIComponent(jfUrl) + '&key=' + encodeURIComponent(jfKey));
        const d = await res.json();
        el.innerHTML = d.ok ? '<span style="color:#86efac;">✓ ' + d.msg + '</span>' : '<span class="err">✗ ' + d.msg + '</span>';
      }} catch(e) {{
        el.innerHTML = '<span class="err">✗ ' + UI.js_error_prefix + ' ' + e + '</span>';
      }}
    }}

    
    // --- IN-PLACE FOLGE LÖSCHEN OHNE RELOAD ---
    
    // --- PROGRESS BOX DISMISS & DOWNLOAD RETRY ---
    window.progressBoxDismissed = false;

    function dismissProgressBox(event) {{
      if (event) {{
        event.preventDefault();
        event.stopPropagation();
      }}
      sessionStorage.setItem('progressBoxDismissed', 'true');
      window.progressBoxDismissed = true;
      const box = document.getElementById('progressBox');
      if (box) box.style.display = 'none';
    }}

    async function cancelCurrentTask(event) {{
      if (event) {{
        event.preventDefault();
        event.stopPropagation();
      }}
      try {{
        await fetch('/api/cancel', {{method: 'POST'}});
        showInstantProgress('Vorgang abgebrochen.');
      }} catch(e) {{}}
    }}

    async function retryDownload(entryId, title) {{
      window.progressBoxDismissed = false;
      triggerSingleDownload(entryId, title);
    }}

    function retryDownloadFromBtn(btn) {{
      const entryId = btn.getAttribute('data-id');
      const title = decodeURIComponent(btn.getAttribute('data-title') || '');
      retryDownload(entryId, title);
    }}

    function deleteSingleShowFromBtn(event, btn) {{
      const showName = btn.getAttribute('data-show') || '';
      const dirPath = btn.getAttribute('data-dir') || '';
      return deleteSingleShow(event, showName, dirPath, btn);
    }}

    async function deleteSingleShow(event, showName, dirPath, btnEl) {{
      event.preventDefault();
      event.stopPropagation();
      const isMov = (showName === '🎬 Spielfilme' || showName === '🎬 Movies' || showName === 'Spielfilme' || showName === 'Movies');
      const confirmPrompt = isMov
        ? UI.js_confirm_del_movies
        : UI.js_confirm_del_show_pre + ' "' + showName + '" ' + UI.js_confirm_del_show_post;
      if (!confirm(confirmPrompt)) return;
      const btn = btnEl || event.target;
      const card = btn.closest('.card');
      btn.disabled = true;
      btn.innerText = UI.js_deleting;
      showInstantProgress(UI.js_deleting_show + ' ' + showName + '...');

      try {{
        const res = await fetch('/api/delete-shows/batch', {{
          method: 'POST',
          headers: {{'Content-Type': 'application/json'}},
          body: JSON.stringify({{shows: [showName], dirs: [dirPath || '']}})
        }});
        const d = await res.json();
        if (d.ok) {{
          if (card) card.remove();
          updateVisibleCount();
          showInstantProgress(UI.js_deleted_show + ' ' + showName);
        }} else {{
          alert(UI.js_error_prefix + ' ' + d.msg);
          btn.disabled = false;
          btn.innerText = '🗑️ ' + UI.lib_del_show_files;
        }}
      }} catch (err) {{
        alert(UI.js_error_prefix + ' ' + err);
        btn.disabled = false;
        btn.innerText = '🗑️ ' + UI.lib_del_show_files;
      }}
    }}

    async function clearDownloadsQueue() {{
      try {{
        await fetch('/api/downloads/clear', {{method: 'POST'}});
        const qList = document.getElementById('downloadsQueueList');
        if (qList) qList.innerHTML = '';
        dismissProgressBox();
      }} catch (e) {{}}
    }}

    // --- EPISODEN-BATCH-LOESCHEN (DOM-BASIERT, ROBUST GEGEN LEERZEICHEN) ---
    function onEpisodeCheckChange(checkbox) {{
      const details = checkbox.closest('details');
      if (!details) return;
      const cbs = details.querySelectorAll('.ep-batch-cb:checked');
      const btn = details.querySelector('.ep-batch-delete-btn');
      if (btn) {{
        if (cbs.length > 0) {{
          btn.style.display = 'inline-block';
          btn.innerText = '🗑️ ' + UI.delete_selected + ' (' + cbs.length + ')';
        }} else {{
          btn.style.display = 'none';
        }}
      }}
    }}

    function toggleSelectAllEpisodes(masterCb) {{
      const details = masterCb.closest('details');
      if (!details) return;
      const cbs = details.querySelectorAll('.ep-batch-cb');
      cbs.forEach(cb => {{ cb.checked = masterCb.checked; }});
      const checkedCount = details.querySelectorAll('.ep-batch-cb:checked').length;
      const btn = details.querySelector('.ep-batch-delete-btn');
      if (btn) {{
        if (checkedCount > 0) {{
          btn.style.display = 'inline-block';
          btn.innerText = '🗑️ ' + UI.delete_selected + ' (' + checkedCount + ')';
        }} else {{
          btn.style.display = 'none';
        }}
      }}
    }}

    async function batchDeleteSelectedEpisodes(btn) {{
      const details = btn.closest('details');
      if (!details) return;
      const cbs = Array.from(details.querySelectorAll('.ep-batch-cb:checked'));
      if (cbs.length === 0) return;
      if (!confirm(UI.js_confirm_del_eps)) return;

      const eids = cbs.map(cb => cb.value);
      showInstantProgress(UI.js_deleting_eps);
      try {{
        const res = await fetch('/api/delete-entries/batch', {{
          method: 'POST',
          headers: {{'Content-Type': 'application/json'}},
          body: JSON.stringify({{entry_ids: eids}})
        }});
        const d = await res.json();
        if (d.ok) {{
          eids.forEach(eid => {{
            const row = document.getElementById('ep-row-' + eid);
            if (row) row.remove();
          }});
          btn.style.display = 'none';
          const masterCb = details.querySelector('.select-all-eps-cb');
          if (masterCb) masterCb.checked = false;

          const card = details.closest('.card');
          if (card) {{
            const remaining = details.querySelectorAll('tbody tr').length;
            const badge = card.querySelector('.ep-count-badge');
            if (badge) badge.innerText = remaining;
            const sum = details.querySelector('summary');
            if (sum) {{
              const label = sum.innerText.includes("Filme") ? "Filme anzeigen (" : "Folgen anzeigen (";
              sum.innerText = label + remaining + ') ▾';
            }}
            if (remaining === 0) {{
              card.remove();
              updateVisibleCount();
            }}
          }}
        }} else {{
          alert(UI.js_error_prefix + ' ' + d.msg);
        }}
      }} catch (err) {{
        alert(UI.js_error_prefix + ' ' + err);
      }}
    }}

    async function testStreamEntry(btn, entryId) {{
      const orig = btn.innerText;
      const origBg = btn.style.background;
      btn.disabled = true;
      btn.innerText = '⏳ ...';
      let resultOk = null;
      let resultMsg = '';
      try {{
        const res = await fetch('/api/test-stream/' + entryId);
        const d = await res.json();
        resultOk = !!d.ok;
        resultMsg = d.msg || '';
        showInstantProgress((d.ok ? '✅ ' : '❌ ') + resultMsg, 6500);
        btn.title = resultMsg;
        if (!d.ok) alert('❌ ' + resultMsg);
      }} catch (e) {{
        resultOk = false;
        resultMsg = String(e);
        showInstantProgress('❌ Test-Fehler: ' + resultMsg, 6500);
        alert('Test-Fehler: ' + e);
      }} finally {{
        btn.disabled = false;
        if (resultOk !== null) {{
          btn.innerText = resultOk ? '✅ OK' : '❌ Fehler';
          btn.style.background = resultOk ? '#15803d' : '#dc2626';
          setTimeout(() => {{
            btn.innerText = orig;
            btn.style.background = origBg || '#334155';
          }}, 5000);
        }} else {{
          btn.innerText = orig;
        }}
      }}
    }}

    // --- AJAX DOWNLOAD TRIGGER (KEIN RELOAD) ---
    async function triggerSingleDownload(entryId, title) {{
      const btn = document.getElementById('btn-dl-' + entryId);
      if (btn) {{
        btn.disabled = true;
        btn.innerText = '⏳ ' + UI.js_queued;
      }}
      showInstantProgress(UI.js_queuing + ' ' + title);
      try {{
        const res = await fetch('/api/upgrade/' + entryId, {{method: 'POST'}});
        const d = await res.json();
      }} catch (e) {{
        alert('Fehler beim Starten: ' + e);
        if (btn) {{ btn.disabled = false; btn.innerText = '⬇️ ' + UI.btn_dl_mp4; }}
      }}
    }}

    async function deleteSingleEpisode(event, entryId) {{
      if (!confirm(UI.js_confirm_del_ep)) return;
      const btn = event.target;
      const tr = document.getElementById("ep-row-" + entryId) || btn.closest("tr");
      const card = btn.closest(".card");
      btn.disabled = true;
      btn.innerText = UI.js_deleting;

      try {{
        const res = await fetch("/api/delete-entry/" + entryId, {{method: "POST"}});
        const data = await res.json();
        if (data.ok) {{
          if (tr) tr.remove();
          if (card) {{
            const badge = card.querySelector(".ep-count-badge");
            if (badge) {{
              let count = parseInt(badge.innerText) || 0;
              if (count > 1) {{
                badge.innerText = (count - 1);
                const sum = card.querySelector("summary");
                if (sum) {{
                  const label = sum.innerText.includes("Filme") ? "Filme anzeigen (" : "Folgen anzeigen (";
                  sum.innerText = label + (count - 1) + ") ▾";
                }}
              }} else {{
                card.remove();
                updateVisibleCount();
              }}
            }}
          }}
        }} else {{
          alert(UI.js_error_prefix + " " + (data.msg || ""));
          btn.disabled = false;
          btn.innerText = "🗑️ " + UI.btn_delete;
        }}
      }} catch (err) {{
        alert(UI.js_net_error + ": " + err);
        btn.disabled = false;
        btn.innerText = "🗑️ " + UI.btn_delete;
      }}
    }}


    // --- DISCOVER 1-KLICK IMPORT (Base64-Decoded UTF-8) ---
    async function importDiscoverCard(btn, mode) {{
      const origText = btn.innerText;
      btn.disabled = true;
      btn.innerText = "⏳ " + UI.js_importing;
      try {{
        const b64 = btn.getAttribute("data-payload") || "";
        const binary = atob(b64);
        const bytes = new Uint8Array(binary.length);
        for (let i = 0; i < binary.length; i++) {{
          bytes[i] = binary.charCodeAt(i);
        }}
        const payloadStr = new TextDecoder().decode(bytes);
        const payload = JSON.parse(payloadStr);
        payload.mode = mode;
        const cardActions = btn.closest(".discover-actions");
        const catSel = cardActions ? cardActions.querySelector(".discover-cat-select") : null;
        if (catSel) {{
          payload.category = catSel.value;
          payload.is_movie = (catSel.value === "Filme");
        }}
        showInstantProgress(UI.js_importing + " " + (payload.title || ""));
        const res = await fetch("/api/import-discover", {{
          method: "POST",
          headers: {{"Content-Type": "application/json"}},
          body: JSON.stringify(payload)
        }});
        const d = await res.json();
        if (d.ok) {{
          btn.innerText = "✅ " + UI.js_archived;
          btn.style.background = "#10b981";
          btn.style.color = "#fff";
        }} else {{
          alert(UI.js_error_prefix + " " + (d.msg || UI.js_import_failed));
          btn.disabled = false;
          btn.innerText = origText;
        }}
      }} catch (err) {{
        alert(UI.js_net_error + ": " + err);
        btn.disabled = false;
        btn.innerText = origText;
      }}
    }}

    // --- HARDLINK EXPORT ---
    async function exportSingleHardlink(entryId, title) {{
      showInstantProgress(UI.js_exporting);
      try {{
        const res = await fetch("/api/export-hardlink", {{
          method: "POST",
          headers: {{"Content-Type": "application/json"}},
          body: JSON.stringify({{entry_id: entryId}})
        }});
        const d = await res.json();
        alert(d.msg);
      }} catch (e) {{
        alert("Export-Fehler: " + e);
      }}
    }}

    async function exportShowHardlink(showName) {{
      showInstantProgress(UI.js_exporting);
      try {{
        const res = await fetch("/api/export-hardlink", {{
          method: "POST",
          headers: {{"Content-Type": "application/json"}},
          body: JSON.stringify({{show_name: showName}})
        }});
        const d = await res.json();
        alert(d.msg);
      }} catch (e) {{
        alert("Export-Fehler: " + e);
      }}
    }}

    // --- BATCH SELECTION & FILTERING ---
    function updateBatchToolbar() {{
      const cbs = document.querySelectorAll(".show-batch-cb:checked");
      const btn = document.getElementById("batchDeleteBtn");
      const sticky = document.getElementById("stickyBatchBar");
      const stickyTxt = document.getElementById("stickyBatchText");

      if (cbs.length > 0) {{
        if (btn) {{
          btn.style.display = "inline-block";
          btn.innerText = "🗑️ " + UI.delete_selected + " (" + cbs.length + ")";
        }}
        if (sticky) {{
          sticky.style.display = "flex";
          if (stickyTxt) stickyTxt.innerText = cbs.length + " " + UI.selected_folders_suffix;
        }}
      }} else {{
        if (btn) btn.style.display = "none";
        if (sticky) sticky.style.display = "none";
      }}
    }}

    function cancelBatchSelection() {{
      document.querySelectorAll(".show-batch-cb").forEach(cb => {{ cb.checked = false; }});
      const masterCb = document.getElementById("selectAllShowsCb");
      if (masterCb) masterCb.checked = false;
      updateBatchToolbar();
    }}

    function toggleSelectAllShows(masterCb) {{
      const cards = document.querySelectorAll(".show-card");
      cards.forEach(card => {{
        if (card.style.display !== "none") {{
          const cb = card.querySelector(".show-batch-cb");
          if (cb) cb.checked = masterCb.checked;
        }}
      }});
      updateBatchToolbar();
    }}

    async function batchDeleteSelectedShows() {{
      const cbs = Array.from(document.querySelectorAll(".show-batch-cb:checked"));
      if (cbs.length === 0) return;
      if (!confirm(UI.js_confirm_del_shows)) return;

      const showNames = cbs.map(cb => cb.value);
      const dirPaths = cbs.map(cb => cb.getAttribute("data-dir") || "");
      showInstantProgress(UI.js_deleting_shows);
      try {{
        const res = await fetch("/api/delete-shows/batch", {{
          method: "POST",
          headers: {{"Content-Type": "application/json"}},
          body: JSON.stringify({{shows: showNames, dirs: dirPaths}})
        }});
        const d = await res.json();
        if (d.ok) {{
          cbs.forEach(cb => {{
            const card = cb.closest(".card");
            if (card) card.remove();
          }});
          updateVisibleCount();
          updateBatchToolbar();
        }} else {{
          alert(UI.js_error_prefix + " " + d.msg);
        }}
      }} catch (err) {{
        alert(UI.js_error_prefix + " " + err);
      }}
    }}

    let currentCatFilter = 'all';
    let currentModeFilter = 'all';

    function applyCombinedFilters() {{
      const q = (document.getElementById('librarySearchInput')?.value || '').toLowerCase().trim();
      document.querySelectorAll('.show-card').forEach(card => {{
        const mode = card.getAttribute('data-mode') || 'both';
        const prov = card.getAttribute('data-provider') || '';
        const isMov = card.getAttribute('data-movie') === 'true';
        const hasSub = card.getAttribute('data-sub') === 'true';
        const text = card.innerText.toLowerCase();

        const matchSearch = !q || text.includes(q);
        const matchMode = (currentModeFilter === 'all') || (mode === 'both') || (mode === currentModeFilter);

        let matchCat = true;
        if (currentCatFilter === 'movies') {{
          matchCat = isMov;
        }} else if (currentCatFilter === 'mediathek') {{
          matchCat = !isMov && (prov === 'mediathek' || prov === 'oerr');
        }} else if (currentCatFilter === 'youtube') {{
          matchCat = (prov === 'youtube');
        }} else if (currentCatFilter === 'archive') {{
          matchCat = (prov === 'archive.org' || prov === 'archive');
        }} else if (currentCatFilter === 'subs') {{
          matchCat = hasSub;
        }}

        card.style.display = (matchSearch && matchMode && matchCat) ? '' : 'none';
      }});
      updateVisibleCount();
    }}

    function filterCategoryCards(cat, btn) {{
      currentCatFilter = cat;
      document.querySelectorAll('.cat-filter-btn').forEach(b => b.classList.remove('active'));
      if (btn) btn.classList.add('active');
      applyCombinedFilters();
    }}

    function filterMediaCards(mode, btn) {{
      currentModeFilter = mode;
      document.querySelectorAll(".filter-tab-btn").forEach(b => b.classList.remove("active"));
      if (btn) btn.classList.add("active");
      applyCombinedFilters();
    }}

    function updateVisibleCount() {{
      const visible = Array.from(document.querySelectorAll(".show-card")).filter(c => c.style.display !== "none").length;
      const el = document.getElementById("visibleShowsCount");
      if (el) el.innerText = visible;
    }}

    // --- SUCH-HISTORIE HELPERS ---
    async function removeSearchTerm(e, term) {{
      e.preventDefault();
      e.stopPropagation();
      const chip = e.target.closest(".badge");
      try {{
        await fetch("/api/search-history/remove", {{
          method: "POST",
          headers: {{"Content-Type": "application/json"}},
          body: JSON.stringify({{term: term}})
        }});
        if (chip) chip.remove();
      }} catch (err) {{}}
    }}

    async function clearSearchHistory() {{
      try {{
        await fetch("/api/search-history/clear", {{method: "POST"}});
        location.reload();
      }} catch (err) {{}}
    }}

    async function testPlex() {{
      const el = document.getElementById('plexResult');
      el.innerHTML = '<span class="muted">' + UI.js_testing + '</span>';
      const plexUrl = document.querySelector('input[name="plex_url"]')?.value || '';
      const plexToken = document.querySelector('input[name="plex_token"]')?.value || '';
      try {{
        const res = await fetch('/api/test-plex?url=' + encodeURIComponent(plexUrl) + '&token=' + encodeURIComponent(plexToken));
        const d = await res.json();
        el.innerHTML = d.ok ? '<span style="color:#86efac;">✓ ' + d.msg + '</span>' : '<span class="err">✗ ' + d.msg + '</span>';
      }} catch(e) {{
        el.innerHTML = '<span class="err">✗ ' + UI.js_error_prefix + ' ' + e + '</span>';
      }}
    }}

    async function setUiLanguage(newLang) {{
      try {{
        await fetch('/api/language', {{
          method: 'POST',
          headers: {{'Content-Type': 'application/json'}},
          body: JSON.stringify({{lang: newLang}})
        }});
        location.reload();
      }} catch (e) {{
        alert('Error switching language: ' + e);
      }}
    }}
  </script>
</body>
</html>
"""


@app.post("/import")
def route_import(
    show_title: str = Form(...),
    channel: str = Form(""),
    raw_items: str = Form(...),
    category: str = Form("Serien"),
    mode: str = Form("strm"),
    subscribe: Optional[str] = Form(None),
    is_movie: Optional[str] = Form(None),
    return_tab: str = Form("library"),
    search_q: str = Form(""),
    search_channel: str = Form("")
):
    try:
        items = json.loads(raw_items)
    except Exception:
        items = []

    threading.Thread(
        target=import_mediathek_items,
        args=(show_title, channel, items, mode, bool(subscribe), category, bool(is_movie)),
        daemon=True
    ).start()

    if return_tab == "search" and search_q:
        import urllib.parse
        q_enc = urllib.parse.quote(search_q)
        ch_enc = urllib.parse.quote(search_channel)
        return RedirectResponse(f"/?tab=search&q={q_enc}&channel={ch_enc}", status_code=303)
    return RedirectResponse("/?tab=library", status_code=303)


@app.post("/settings")
def route_settings(
    media_root: str = Form("/media"),
    export_root: str = Form(""),
    base_url: str = Form("http://localhost:8082"),
    jellyfin_url: str = Form("http://localhost:8096"),
    jellyfin_api_key: str = Form(""),
    plex_url: str = Form("http://localhost:32400"),
    plex_token: str = Form(""),
    default_mode: str = Form("strm"),
    ui_language: str = Form("en"),
    default_region: str = Form("dach"),
    sync_interval_hours: int = Form(6),
    use_proxy_in_strm: Optional[str] = Form(None),
    auto_cleanup_expired: Optional[str] = Form(None),
    auto_heal_streams: Optional[str] = Form(None)
):
    cfg = load_config()
    cfg["media_root"] = media_root.strip() or "/media"
    cfg["export_root"] = export_root.strip()
    cfg["base_url"] = base_url.strip().rstrip("/")
    cfg["jellyfin_url"] = jellyfin_url.strip().rstrip("/")
    cfg["jellyfin_api_key"] = jellyfin_api_key.strip()
    cfg["plex_url"] = plex_url.strip().rstrip("/")
    cfg["plex_token"] = plex_token.strip()
    cfg["default_mode"] = default_mode
    cfg["ui_language"] = ui_language if ui_language in ("en", "de") else "en"
    cfg["default_region"] = default_region if default_region in EUROPEAN_REGIONS else "dach"
    cfg["sync_interval_hours"] = max(1, sync_interval_hours)
    cfg["use_proxy_in_strm"] = bool(use_proxy_in_strm)
    cfg["auto_cleanup_expired"] = bool(auto_cleanup_expired)
    cfg["auto_heal_streams"] = bool(auto_heal_streams)
    save_config(cfg)
    return RedirectResponse("/?tab=settings", status_code=303)
