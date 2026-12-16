import json
import re
import time
from pathlib import Path
import requests

BASE_DIR = Path(__file__).resolve().parent
OFFLINE_DIR = BASE_DIR / "offline_vault"
META_DIR = OFFLINE_DIR / ".meta"
CACHE_DIR = BASE_DIR / ".cache"
CONFIG_PATH = BASE_DIR / "servers.json"
HISTORY_PATH = BASE_DIR / "watch_history.json"
PROFILE_PATH = BASE_DIR / "user_profile.json"

OFFLINE_DIR.mkdir(parents=True, exist_ok=True)
META_DIR.mkdir(parents=True, exist_ok=True)
CACHE_DIR.mkdir(parents=True, exist_ok=True)

DEFAULT_MPV = r"C:\Users\Administrator\AppData\Local\Programs\mpv.net\mpv.exe"
DEFAULT_FFMPEG = r"C:\ffmpeg\bin\ffmpeg.exe"

DEFAULT_CONFIG = {
    "tmdb_api_key": "5f438982f539e036e9fe864f95958a57",
    "mpv_path": DEFAULT_MPV,
    "ffmpeg_path": DEFAULT_FFMPEG,
    "servers": [
        {
            "name": "Server 1st (VidFast Pro via Soap2day)",
            "movie_url": "https://vidfast.pro/movie/{id}",
            "tv_url": "https://vidfast.pro/tv/{id}/{season}/{episode}",
            "referer": "https://ww25.soap2day.day/series/friends-gh93b/",
        },
        {
            "name": "Server 1b (VidFast VC via Soap2day)",
            "movie_url": "https://vidfast.vc/movie/{id}?autoplay=true",
            "tv_url": "https://vidfast.vc/tv/{id}/{season}/{episode}?autoplay=true",
            "referer": "https://ww25.soap2day.day/series/friends-gh93b/",
        },
        {
            "name": "Server 1 (VidLink Pro)",
            "movie_url": "https://vidlink.pro/movie/{id}",
            "tv_url": "https://vidlink.pro/tv/{id}/{season}/{episode}",
            "referer": "https://vidlink.pro/",
        },
        {
            "name": "Server 2 (Videasy)",
            "movie_url": "https://player.videasy.net/movie/{id}",
            "tv_url": "https://player.videasy.net/tv/{id}/{season}/{episode}",
            "referer": "https://player.videasy.net/",
        },
        {
            "name": "Server 3 (VidKing)",
            "movie_url": "https://www.vidking.net/embed/movie/{id}",
            "tv_url": "https://www.vidking.net/embed/tv/{id}/{season}/{episode}",
            "referer": "https://www.vidking.net/",
        },
        {
            "name": "Server 4 (VidFast Pro)",
            "movie_url": "https://vidfast.pro/movie/{id}",
            "tv_url": "https://vidfast.pro/tv/{id}/{season}/{episode}",
            "referer": "https://vidfast.pro/",
        },
        {
            "name": "Server 5 (VidSrc ME)",
            "movie_url": "https://vidsrcme.ru/embed/movie/{id}",
            "tv_url": "https://vidsrcme.ru/embed/tv/{id}/{season}/{episode}",
            "referer": "https://vidsrcme.ru/",
        },
        {
            "name": "Server 6 (AutoEmbed)",
            "movie_url": "https://autoembed.me/movie/tmdb/{id}",
            "tv_url": "https://autoembed.me/tv/tmdb/{id}-{season}-{episode}",
            "referer": "https://autoembed.me/",
        },
        {
            "name": "Server 7 (2Embed)",
            "movie_url": "https://www.2embed.cc/embed/{id}",
            "tv_url": "https://www.2embed.cc/embedtv/{id}&s={season}&e={episode}",
            "referer": "https://www.2embed.cc/",
        },
        {
            "name": "Server 8 (Mapple)",
            "movie_url": "https://mapple.uk/watch/movie/{id}",
            "tv_url": "https://mapple.uk/watch/tv/{id}-{season}-{episode}",
            "referer": "https://mapple.uk/",
        },
        {
            "name": "Server 9 (CineSrc)",
            "movie_url": "https://cinesrc.st/embed/movie/{id}",
            "tv_url": "https://cinesrc.st/embed/tv/{id}?s={season}&e={episode}",
            "referer": "https://cinesrc.st/",
        },
    ],
}

GENRE_OPTIONS = {
    "All Genres": None,
    "Action & Adventure": "28|10759",
    "Sci-Fi & Fantasy": "878|14|10765",
    "Animation": "16",
    "Horror & Mystery": "27|9648",
    "Drama": "18",
    "Comedy": "35",
    "Romance": "10749",
    "Crime & Thriller": "80|53",
}

VIBE_OPTIONS = {
    "Any Vibe": {},
    "Bittersweet & Melancholic": {"with_genres": "18,10749", "vote_average.gte": "7.2"},
    "Dark & Rule-Bound": {"with_genres": "9648|53|80", "vote_average.gte": "7.0"},
    "Mind-Bending Sci-Fi": {"with_genres": "878|10765", "vote_average.gte": "7.0"},
    "Cozy & Slice of Life": {"with_genres": "35|16", "vote_average.gte": "7.0"},
    "High-Stakes Survival": {"with_genres": "28|27|53", "vote_average.gte": "6.8"},
}


def load_config() -> dict:
    if not CONFIG_PATH.exists():
        save_config(DEFAULT_CONFIG)
        return json.loads(json.dumps(DEFAULT_CONFIG))
    try:
        data = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
        for k, v in DEFAULT_CONFIG.items():
            data.setdefault(k, v)
        return data
    except Exception:
        return json.loads(json.dumps(DEFAULT_CONFIG))


def save_config(cfg: dict):
    CONFIG_PATH.write_text(json.dumps(cfg, indent=2), encoding="utf-8")


def tmdb_get(api_key: str, endpoint: str, params: dict | None = None) -> dict:
    key = (api_key or "").strip()
    if not key:
        raise ValueError("Missing TMDB API Key in Settings.")
    query = {"api_key": key}
    if params:
        query.update(params)
    r = requests.get(f"https://api.themoviedb.org/3/{endpoint}", params=query, timeout=12)
    r.raise_for_status()
    return r.json()


def sanitize_filename(name: str) -> str:
    return re.sub(r'[\\/*?:"<>|]', "", name).strip() or "video"


def format_timestamp(seconds: float) -> str:
    sec = max(0, int(seconds))
    h, rem = divmod(sec, 3600)
    m, s = divmod(rem, 60)
    if h > 0:
        return f"{h:02d}:{m:02d}:{s:02d}"
    return f"{m:02d}:{s:02d}"


# --- Watch History Persistence ---
def load_watch_history() -> list[dict]:
    if not HISTORY_PATH.exists():
        return []
    try:
        items = json.loads(HISTORY_PATH.read_text(encoding="utf-8"))
        return sorted(items, key=lambda x: x.get("updated_at", 0), reverse=True)
    except Exception:
        return []


def upsert_watch_history(entry: dict):
    items = load_watch_history()
    key = entry.get("key")
    if not key:
        return
    entry["updated_at"] = time.time()
    filtered = [x for x in items if x.get("key") != key]
    filtered.insert(0, entry)
    HISTORY_PATH.write_text(json.dumps(filtered[:150], indent=2), encoding="utf-8")


def clear_watch_history():
    HISTORY_PATH.write_text("[]", encoding="utf-8")


# --- Taste Profile Learning ---
def load_user_profile() -> dict:
    if not PROFILE_PATH.exists():
        return {"genre_scores": {}, "interacted_ids": []}
    try:
        data = json.loads(PROFILE_PATH.read_text(encoding="utf-8"))
        data.setdefault("genre_scores", {})
        data.setdefault("interacted_ids", [])
        return data
    except Exception:
        return {"genre_scores": {}, "interacted_ids": []}


def record_taste_signal(item: dict | None, weight: float = 1.0):
    if not item:
        return
    prof = load_user_profile()
    scores = prof["genre_scores"]
    g_ids = list(item.get("genre_ids") or [])
    for g_obj in item.get("genres") or []:
        if isinstance(g_obj, dict) and g_obj.get("id"):
            g_ids.append(g_obj["id"])

    for gid in set(g_ids):
        k = str(gid)
        scores[k] = round(float(scores.get(k, 0.0)) + weight, 2)

    tid = item.get("id")
    if tid and tid not in prof["interacted_ids"]:
        prof["interacted_ids"].append(tid)
        prof["interacted_ids"] = prof["interacted_ids"][-100:]

    PROFILE_PATH.write_text(json.dumps(prof, indent=2), encoding="utf-8")


def reset_user_profile():
    PROFILE_PATH.write_text(
        json.dumps({"genre_scores": {}, "interacted_ids": []}, indent=2), encoding="utf-8"
    )


# --- Offline Title Folder Grouping & Metadata ---
def save_title_metadata(base_title: str, item: dict | None):
    if not item:
        return
    safe = sanitize_filename(base_title)
    meta_file = META_DIR / f"{safe}.json"
    payload = {
        "id": item.get("id"),
        "media_type": item.get("media_type", "movie"),
        "title": item.get("title") or item.get("name") or base_title,
        "name": item.get("name") or item.get("title") or base_title,
        "poster_path": item.get("poster_path", ""),
        "overview": item.get("overview", ""),
        "genre_ids": item.get("genre_ids", []),
        "release_date": item.get("release_date", ""),
        "first_air_date": item.get("first_air_date", ""),
    }
    meta_file.write_text(json.dumps(payload, indent=2), encoding="utf-8")


def get_grouped_offline_folders() -> list[dict]:
    folders: dict[str, dict] = {}
    for mp4 in sorted(OFFLINE_DIR.glob("*.mp4")):
        stem = mp4.stem
        m = re.match(r"^(.*?)\s+S(\d+)E(\d+)$", stem, re.IGNORECASE)
        if m:
            folder_title = m.group(1).strip()
            s_num = int(m.group(2))
            e_num = int(m.group(3))
            is_tv = True
        else:
            folder_title = stem
            s_num = 1
            e_num = 1
            is_tv = False

        grp = folders.setdefault(
            folder_title,
            {
                "folder_title": folder_title,
                "media_type": "tv" if is_tv else "movie",
                "files": [],
                "episodes": {},
                "total_mb": 0.0,
                "meta": {},
            },
        )
        size_mb = mp4.stat().st_size / (1024 * 1024)
        grp["files"].append(mp4)
        grp["total_mb"] += size_mb
        if is_tv:
            grp["media_type"] = "tv"
            grp["episodes"][(s_num, e_num)] = mp4

    for title, grp in folders.items():
        meta_file = META_DIR / f"{sanitize_filename(title)}.json"
        if meta_file.exists():
            try:
                grp["meta"] = json.loads(meta_file.read_text(encoding="utf-8"))
            except Exception:
                pass

    return sorted(folders.values(), key=lambda g: g["folder_title"].lower())

_AUTOEMBED_LIST_URLS = {
    "movie_tmdb": "https://autoembed.me/ids/movie_list_tmdb.txt",
    "tv_tmdb": "https://autoembed.me/ids/tv_list_tmdb.txt",
    "eps_tmdb": "https://autoembed.me/ids/eps_list_tmdb.txt",
}


def load_autoembed_id_set(list_key: str, max_age_sec: int = 86400) -> set[str]:
    url = _AUTOEMBED_LIST_URLS.get(list_key)
    if not url:
        return set()
    cache_file = CACHE_DIR / f"autoembed_{list_key}.txt"
    if cache_file.exists() and (time.time() - cache_file.stat().st_mtime) < max_age_sec:
        return set(cache_file.read_text(encoding="utf-8").splitlines())

    r = requests.get(url, timeout=15)
    r.raise_for_status()
    cache_file.write_text(r.text, encoding="utf-8")
    return set(r.text.splitlines())


def is_on_autoembed(
    media_type: str, tmdb_id: int | str, season: int = 1, episode: int = 1
) -> bool | None:
    try:
        tid = str(tmdb_id).strip()
        if media_type == "movie":
            return tid in load_autoembed_id_set("movie_tmdb")
        if media_type == "tv":
            ep_key = f"{tid}_{int(season)}x{int(episode)}"
            eps_set = load_autoembed_id_set("eps_tmdb")
            if eps_set:
                return ep_key in eps_set
            return tid in load_autoembed_id_set("tv_tmdb")
        return None
    except Exception:
        return None