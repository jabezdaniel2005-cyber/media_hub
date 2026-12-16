import json
import os
import re
import shutil
import subprocess
import threading
import time
import urllib.parse
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from tkinter import messagebox

import requests
from playwright.sync_api import sync_playwright

from config_manager import (
    CACHE_DIR,
    DEFAULT_MPV,
    is_on_autoembed,
    record_taste_signal,
    sanitize_filename,
    upsert_watch_history,
)

USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/131.0.0.0 Safari/537.36"
)

_IGNORE_URL_TERMS = (
    "blank.mp4",
    "dummy",
    "preroll",
    "doubleclick",
    "googlesyndication",
    "analytics",
    "umami",
    "pixel",
    ".vtt",
    ".srt",
    "favicon",
    "/_protection/",
)


def _is_ignored_url(url: str) -> bool:
    low = url.lower()
    return any(bad in low for bad in _IGNORE_URL_TERMS)


def sniff_stream_url(embed_url: str, referer: str = "", timeout_ms: int = 28000):
    if not _is_ignored_url(embed_url) and any(
        ext in embed_url.lower() for ext in (".m3u8", ".mp4")
    ):
        return embed_url, {"Referer": referer} if referer else {}

    parent_origin = (
        referer
        if referer.startswith("http")
        else "https://ww25.soap2day.day/"
    )
    wrapper_url = parent_origin.rstrip("/") + "/watch"
    captured_url = None
    captured_headers = {"Referer": parent_origin}
    seen_xhr = []

    with sync_playwright() as p:
        launch_args = [
            "--headless=new",
            "--disable-blink-features=AutomationControlled",
            "--mute-audio",
        ]
        brave_exe = Path(r"C:\Program Files\BraveSoftware\Brave-Browser\Application\brave.exe")
        if brave_exe.exists():
            browser = p.chromium.launch(
                executable_path=str(brave_exe), headless=True, args=launch_args
            )
        else:
            try:
                browser = p.chromium.launch(channel="msedge", headless=True, args=launch_args)
            except Exception:
                browser = p.chromium.launch(headless=True, args=launch_args)

        context = browser.new_context(
            user_agent=USER_AGENT,
            viewport={"width": 1280, "height": 720},
        )
        context.add_init_script(
            "Object.defineProperty(navigator, 'webdriver', {get: () => undefined});"
        )
        page = context.new_page()
        context.on("page", lambda popup: popup.close())

        def record_hit(url: str, req_headers: dict):
            nonlocal captured_url, captured_headers
            if captured_url:
                return
            captured_url = url
            if "referer" in req_headers:
                captured_headers["Referer"] = req_headers["referer"]
            if "origin" in req_headers:
                captured_headers["Origin"] = req_headers["origin"]

        def on_request(request):
            if captured_url:
                return
            url = request.url
            if _is_ignored_url(url):
                return
            low = url.lower()
            if ".m3u8" in low:
                record_hit(url, request.headers)
            elif ".mp4" in low and request.resource_type in ("media", "xhr", "fetch"):
                record_hit(url, request.headers)

        def on_response(response):
            if captured_url:
                return
            try:
                url = response.url
                if _is_ignored_url(url) or response.status not in (200, 206):
                    return
                ctype = response.headers.get("content-type", "").lower()
                low_url = url.lower()
                if "mpegurl" in ctype or ".m3u8" in low_url:
                    record_hit(url, response.request.headers)
                    return
                if "video/mp4" in ctype or ".mp4" in low_url:
                    clen = int(response.headers.get("content-length", "0") or "0")
                    if clen == 0 or clen > 500_000:
                        record_hit(url, response.request.headers)
                    return
                if response.request.resource_type in ("xhr", "fetch"):
                    if len(seen_xhr) < 4:
                        seen_xhr.append(f"{response.status} {url[:60]}")
                    head = response.body()[:32].lstrip()
                    if head.startswith(b"#EXTM3U"):
                        record_hit(url, response.request.headers)
            except Exception:
                pass

        page.on("request", on_request)
        page.on("response", on_response)

        wrapper_html = (
            '<!doctype html><html><body style="margin:0;background:#000">'
            f'<iframe src="{embed_url}" allow="autoplay; encrypted-media" '
            'referrerpolicy="origin" style="width:1280px;height:720px;border:0"></iframe>'
            "</body></html>"
        )
        page.route(
            wrapper_url,
            lambda route: route.fulfill(status=200, content_type="text/html", body=wrapper_html),
        )

        try:
            page.goto(wrapper_url, wait_until="domcontentloaded", timeout=timeout_ms)
            elapsed = 0
            clicked = False
            while not captured_url and elapsed < timeout_ms:
                page.wait_for_timeout(500)
                elapsed += 500
                if elapsed == 3000 and not clicked:
                    clicked = True
                    try:
                        page.mouse.click(640, 360)
                    except Exception:
                        pass
        finally:
            browser.close()

    if not captured_url:
        detail = f"\nSeen: {', '.join(seen_xhr)}" if seen_xhr else ""
        raise RuntimeError(f"No valid stream detected from this server.{detail}")
    return captured_url, captured_headers


def _monitor_mpv_progress(
    app_ref,
    proc: subprocess.Popen,
    pipe_path: str,
    item: dict | None,
    base_title: str,
    state_ref: dict,
):
    """Polls mpv IPC pipe to save exact playback timestamp and percentage into watch_history.json."""
    mtype = (item or {}).get("media_type", "movie")
    tmdb_id = (item or {}).get("id", 0)
    poster_path = (item or {}).get("poster_path", "")
    key = f"{mtype}_{tmdb_id}" if tmdb_id else f"{mtype}_{sanitize_filename(base_title)}"
    taste_boosted = False

    for _ in range(25):
        if proc.poll() is not None:
            return
        if os.path.exists(pipe_path):
            break
        time.sleep(0.3)

    while proc.poll() is None:
        try:
            with open(pipe_path, "r+b", buffering=0) as pipe:
                pipe.write(
                    b'{"command": ["get_property", "time-pos"], "request_id": 1}\n'
                    b'{"command": ["get_property", "duration"], "request_id": 2}\n'
                    b'{"command": ["get_property", "path"], "request_id": 3}\n'
                )
                pos = None
                dur = None
                cur_path = None
                for _ in range(8):
                    raw = pipe.readline()
                    if not raw:
                        break
                    msg = json.loads(raw.decode("utf-8", errors="ignore"))
                    if msg.get("request_id") == 1 and msg.get("error") == "success":
                        pos = float(msg.get("data") or 0.0)
                    elif msg.get("request_id") == 2 and msg.get("error") == "success":
                        dur = float(msg.get("data") or 0.0)
                    elif msg.get("request_id") == 3 and msg.get("error") == "success":
                        cur_path = str(msg.get("data") or "")
                    if pos is not None and dur is not None and cur_path is not None:
                        break

                if cur_path:
                    m_ep = re.search(r"[\\/].*?\s+S(\d+)E(\d+)\.mp4$", cur_path, re.IGNORECASE)
                    if m_ep:
                        state_ref["season"] = int(m_ep.group(1))
                        state_ref["episode"] = int(m_ep.group(2))

                if pos is not None and pos > 1.0:
                    s_num = state_ref.get("season", 1)
                    e_num = state_ref.get("episode", 1)
                    pct = int(min(100, round((pos / dur) * 100))) if (dur and dur > 0) else 0
                    upsert_watch_history(
                        {
                            "key": key,
                            "tmdb_id": tmdb_id,
                            "media_type": mtype,
                            "title": base_title,
                            "poster_path": poster_path,
                            "season": s_num,
                            "episode": e_num,
                            "position_sec": round(pos, 1),
                            "duration_sec": round(dur or 0.0, 1),
                            "percent": pct,
                        }
                    )
                    if pct >= 25 and not taste_boosted:
                        taste_boosted = True
                        record_taste_signal(item, weight=2.0)
        except Exception:
            pass
        time.sleep(3.0)

    if app_ref:
        app_ref.after(0, app_ref.refresh_history_if_visible)


def build_episode_m3u(
    playlist_path: Path, entries: list[tuple[int, int, str]], start_index: int = 0
) -> Path:
    ordered = entries[start_index:] + entries[:start_index] if start_index > 0 else entries
    lines = ["#EXTM3U"]
    for s_val, e_val, target in ordered:
        lines.append(f"#EXTINF:-1,S{s_val:02d}E{e_val:02d}")
        lines.append(str(target))
    playlist_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return playlist_path


def _collect_offline_tv_playlist(base_title: str, current_mp4: Path, s_num: int, e_num: int):
    safe_base = sanitize_filename(base_title)
    ep_items = []
    search_dirs = [current_mp4.parent]
    if current_mp4.parent.name.lower() != "offline":
        search_dirs.append(current_mp4.parent.parent)

    seen_paths = set()
    for folder in search_dirs:
        if not folder.exists():
            continue
        for mp4 in folder.glob("*.mp4"):
            if mp4.resolve() in seen_paths:
                continue
            m = re.match(r"^(.+?)\s+S(\d+)E(\d+)$", mp4.stem, re.IGNORECASE)
            if not m:
                continue
            if sanitize_filename(m.group(1).strip()) == safe_base:
                seen_paths.add(mp4.resolve())
                ep_items.append((int(m.group(2)), int(m.group(3)), mp4))

    if not ep_items:
        return None, 0

    ep_items.sort(key=lambda x: (x[0], x[1]))
    start_idx = 0
    for idx, (s_val, e_val, p) in enumerate(ep_items):
        if p.resolve() == current_mp4.resolve() or (s_val == s_num and e_val == e_num):
            start_idx = idx
            break

    playlist_entries = [(s_val, e_val, str(p)) for s_val, e_val, p in ep_items]
    return playlist_entries, start_idx


def start_season_playlist_server(
    app_ref,
    tmdb_id: int,
    base_title: str,
    srv: dict,
    start_season: int,
    start_episode: int,
    first_direct_url: str,
    first_headers: dict,
    state_ref: dict,
) -> Path:
    ref_default = (
        first_headers.get("Referer")
        or srv.get("referer")
        or "https://ww25.soap2day.day/series/friends-gh93b/"
    )
    origin_default = first_headers.get("Origin") or "/".join(ref_default.split("/")[:3])

    episodes_queue = []
    try:
        details = app_ref.tmdb_get(f"tv/{tmdb_id}")
        seasons = sorted(
            s.get("season_number")
            for s in details.get("seasons", [])
            if s.get("season_number", 0) >= start_season
        ) or [start_season]

        for s_num in seasons:
            s_data = app_ref.tmdb_get(f"tv/{tmdb_id}/season/{s_num}")
            eps = sorted(
                e.get("episode_number")
                for e in s_data.get("episodes", [])
                if e.get("episode_number")
            )
            for e_num in eps:
                if s_num == start_season and e_num < start_episode:
                    continue
                episodes_queue.append((s_num, e_num))
    except Exception:
        episodes_queue = [(start_season, e) for e in range(start_episode, start_episode + 24)]

    if not episodes_queue:
        episodes_queue = [(start_season, start_episode)]

    resolved_cache = {(start_season, start_episode): (first_direct_url, ref_default, origin_default)}
    resolve_lock = threading.Lock()

    class EpisodeResolverHandler(BaseHTTPRequestHandler):
        def log_message(self, format, *args):
            pass

        def do_GET(self):
            parsed = urllib.parse.urlparse(self.path)
            if parsed.path != "/ep.m3u8":
                self.send_error(404)
                return

            qs = urllib.parse.parse_qs(parsed.query)
            s_num = int(qs.get("s", [start_season])[0])
            e_num = int(qs.get("e", [start_episode])[0])
            state_ref["season"] = s_num
            state_ref["episode"] = e_num
            ep_label = sanitize_filename(f"{base_title} S{s_num:02d}E{e_num:02d}")

            app_ref.after(
                0, lambda: app_ref.sync_active_episode_ui(s_num, e_num, f"Playing: {ep_label}")
            )

            try:
                with resolve_lock:
                    if (s_num, e_num) in resolved_cache:
                        target_url, ref, origin = resolved_cache[(s_num, e_num)]
                    else:
                        app_ref.after(0, lambda: app_ref.set_status(f"Sniffing {ep_label}..."))
                        page_url = srv["tv_url"].format(id=tmdb_id, season=s_num, episode=e_num)
                        target_url, hdrs = sniff_stream_url(page_url, ref_default)
                        ref = hdrs.get("Referer") or ref_default
                        origin = hdrs.get("Origin") or "/".join(ref.split("/")[:3])
                        resolved_cache[(s_num, e_num)] = (target_url, ref, origin)
                        app_ref.after(0, lambda: app_ref.set_status(f"Playing: {ep_label}"))

                r = requests.get(
                    target_url,
                    headers={"User-Agent": USER_AGENT, "Referer": ref, "Origin": origin},
                    timeout=15,
                )
                r.raise_for_status()
                base_manifest_url = r.url
                rewritten = []
                for raw_line in r.text.splitlines():
                    line = raw_line.strip()
                    if not line:
                        rewritten.append(raw_line)
                    elif line.startswith("#"):
                        if 'URI="' in line:
                            line = re.sub(
                                r'URI="([^"]+)"',
                                lambda m: f'URI="{urllib.parse.urljoin(base_manifest_url, m.group(1))}"',
                                line,
                            )
                        rewritten.append(line)
                    else:
                        rewritten.append(urllib.parse.urljoin(base_manifest_url, line))

                body = "\n".join(rewritten).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/vnd.apple.mpegurl")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
            except Exception:
                self.send_error(502)

    server = ThreadingHTTPServer(("127.0.0.1", 0), EpisodeResolverHandler)
    port = server.server_address[1]
    threading.Thread(target=server.serve_forever, daemon=True).start()

    m3u_path = CACHE_DIR / "current_season.m3u"
    lines = ["#EXTM3U"]
    for s_num, e_num in episodes_queue:
        ep_title = f"{base_title} S{s_num:02d}E{e_num:02d}"
        lines.append(f"#EXTINF:-1,{ep_title}")
        lines.append(f"http://127.0.0.1:{port}/ep.m3u8?s={s_num}&e={e_num}")

    m3u_path.write_text("\n".join(lines), encoding="utf-8")
    return m3u_path


def play_offline_file(
    app_ref,
    mp4_path: Path,
    item: dict | None,
    base_title: str,
    s_num: int = 1,
    e_num: int = 1,
    start_sec: float = 0.0,
):
    cfg_mpv = Path(app_ref.config_data.get("mpv_path", DEFAULT_MPV))
    mpv_bin = str(cfg_mpv) if cfg_mpv.exists() else shutil.which("mpv")
    if not mpv_bin:
        os.startfile(str(mp4_path))
        return

    pipe_path = rf"\\.\pipe\mpv-mediahub-{uuid.uuid4().hex[:8]}"
    state_ref = {"season": s_num, "episode": e_num}
    record_taste_signal(item, weight=1.0)

    mtype = (item or {}).get("media_type", "movie")
    tmdb_id = (item or {}).get("id", 0)
    key = f"{mtype}_{tmdb_id}" if tmdb_id else f"{mtype}_{sanitize_filename(base_title)}"
    upsert_watch_history(
        {
            "key": key,
            "tmdb_id": tmdb_id,
            "media_type": mtype,
            "title": base_title,
            "poster_path": (item or {}).get("poster_path", ""),
            "season": s_num,
            "episode": e_num,
            "position_sec": round(start_sec, 1),
            "duration_sec": 0.0,
            "percent": 0,
        }
    )

    autoplay_enabled = bool(app_ref.autoplay_var.get()) if hasattr(app_ref, "autoplay_var") else True
    play_target = str(mp4_path)
    keep_open_flag = "--keep-open=yes"
    playlist_entries = None

    if mtype == "tv":
        playlist_entries, start_idx = _collect_offline_tv_playlist(base_title, mp4_path, s_num, e_num)
        if playlist_entries and len(playlist_entries) > 1:
            m3u_path = CACHE_DIR / f"offline_{sanitize_filename(base_title)}.m3u"
            build_episode_m3u(m3u_path, playlist_entries, start_index=start_idx)
            play_target = str(m3u_path)
            keep_open_flag = "--keep-open=no" if autoplay_enabled else "--keep-open=yes"

    cmd = [
        mpv_bin,
        f"--input-ipc-server={pipe_path}",
        "--osc=yes",
        "--script-opts=osc-visibility=always",
        keep_open_flag,
    ]
    if start_sec > 3.0:
        cmd.append(f"--start={int(start_sec)}")
    if mtype == "movie" or play_target == str(mp4_path):
        cmd.append(f"--force-media-title={mp4_path.stem}")
    cmd.append(play_target)

    proc = subprocess.Popen(cmd)
    threading.Thread(
        target=_monitor_mpv_progress,
        args=(app_ref, proc, pipe_path, item, base_title, state_ref),
        daemon=True,
    ).start()

    if mtype == "tv":
        search_dirs = [mp4_path.parent]
        if mp4_path.parent.name.lower() != "offline":
            search_dirs.append(mp4_path.parent.parent)
        initial_paths = [Path(t) for _, _, t in (playlist_entries or [(s_num, e_num, str(mp4_path))])]

        threading.Thread(
            target=_watch_and_append_offline_episodes,
            args=(proc, pipe_path, base_title, search_dirs, initial_paths),
            daemon=True,
        ).start()

def _watch_and_append_offline_episodes(
    proc: subprocess.Popen,
    pipe_path: str,
    base_title: str,
    search_dirs: list[Path],
    initial_paths: set[Path],
):
    """Appends newly completed offline episodes to the running mpv playlist via IPC."""
    known_resolved = {p.resolve() for p in initial_paths if p.exists()}
    last_sizes: dict[Path, int] = {}
    safe_base = sanitize_filename(base_title)
    req_id = 100

    for _ in range(25):
        if proc.poll() is not None:
            return
        if os.path.exists(pipe_path):
            break
        time.sleep(0.3)

    while proc.poll() is None:
        candidates = []
        seen_in_scan = set()
        for folder in search_dirs:
            if not folder.exists():
                continue
            for mp4 in folder.glob("*.mp4"):
                res = mp4.resolve()
                if res in known_resolved or res in seen_in_scan:
                    continue
                m = re.match(r"^(.+?)\s+S(\d+)E(\d+)$", mp4.stem, re.IGNORECASE)
                if not m:
                    continue
                if sanitize_filename(m.group(1).strip()) == safe_base:
                    seen_in_scan.add(res)
                    candidates.append((int(m.group(2)), int(m.group(3)), mp4))

        candidates.sort(key=lambda x: (x[0], x[1]))

        for _, _, mp4 in candidates:
            if mp4.with_suffix(mp4.suffix + ".part").exists() or mp4.with_suffix(".tmp").exists():
                continue
            try:
                cur_size = mp4.stat().st_size
            except OSError:
                continue
            if cur_size <= 0:
                continue

            prev_size = last_sizes.get(mp4)
            last_sizes[mp4] = cur_size
            if prev_size is None or cur_size != prev_size:
                continue

            try:
                req_id += 1
                payload = json.dumps(
                    {"command": ["loadfile", str(mp4), "append"], "request_id": req_id}
                ).encode("utf-8") + b"\n"
                with open(pipe_path, "r+b", buffering=0) as pipe:
                    pipe.write(payload)
                known_resolved.add(mp4.resolve())
                last_sizes.pop(mp4, None)
            except Exception:
                pass

        time.sleep(3.0)


def resolve_and_play_stream(
    app_ref, page_url: str, referer: str, label: str, start_sec: float = 0.0
):
    app_ref.after(0, lambda: app_ref.set_status("Sniffing stream URL..."))
    try:
        srv_name = app_ref.server_var.get()
        srv = next(
            (s for s in app_ref.config_data.get("servers", []) if s.get("name") == srv_name),
            None,
        )
        initial_ref = (
            (referer or "").strip()
            or ((srv or {}).get("referer") or "").strip()
            or "https://ww25.soap2day.day/"
        )

        if "autoembed.me" in page_url.lower() and "is_on_autoembed" in globals():
            m_tv = re.search(r"/tv/tmdb/(\d+)-(\d+)-(\d+)", page_url)
            m_mv = re.search(r"/movie/tmdb/(\d+)", page_url)
            available = None
            if m_tv:
                available = is_on_autoembed(
                    "tv", m_tv.group(1), int(m_tv.group(2)), int(m_tv.group(3))
                )
            elif m_mv:
                available = is_on_autoembed("movie", m_mv.group(1))

            if available is False:
                raise RuntimeError("Title/episode is not listed on AutoEmbed.")

        direct_url, headers = sniff_stream_url(page_url, initial_ref)
        ref = headers.get("Referer") or initial_ref
        origin = headers.get("Origin") or "/".join(ref.split("/")[:3])

        cfg_mpv = Path(app_ref.config_data.get("mpv_path", DEFAULT_MPV))
        mpv_bin = str(cfg_mpv) if cfg_mpv.exists() else shutil.which("mpv")
        if not mpv_bin:
            raise RuntimeError(
                "mpv.exe was not found. Set a valid mpv path in Settings or install mpv."
            )

        app_ref.after(0, lambda: app_ref.set_status(f"Playing: {label}"))

        item = app_ref.selected_item
        mtype = item.get("media_type", "movie") if item else "movie"
        base_title = (item.get("name") or item.get("title") or label) if item else label
        record_taste_signal(item, weight=1.5)

        s_num = 1
        e_num = 1
        if mtype == "tv":
            s_match = re.search(r"\d+", app_ref.season_entry.get() or "1")
            e_match = re.search(r"\d+", app_ref.episode_entry.get() or "1")
            s_num = int(s_match.group(0)) if s_match else 1
            e_num = int(e_match.group(0)) if e_match else 1

        state_ref = {"season": s_num, "episode": e_num}
        tmdb_id = (item or {}).get("id", 0)
        key = f"{mtype}_{tmdb_id}" if tmdb_id else f"{mtype}_{sanitize_filename(base_title)}"
        upsert_watch_history(
            {
                "key": key,
                "tmdb_id": tmdb_id,
                "media_type": mtype,
                "title": base_title,
                "poster_path": (item or {}).get("poster_path", ""),
                "season": s_num,
                "episode": e_num,
                "position_sec": round(start_sec, 1),
                "duration_sec": 0.0,
                "percent": 0,
            }
        )

        if mtype == "tv" and srv and item and item.get("id"):
            m3u_file = start_season_playlist_server(
                app_ref,
                item["id"],
                base_title,
                srv,
                s_num,
                e_num,
                direct_url,
                headers,
                state_ref,
            )
            play_target = str(m3u_file)
            keep_open_flag = (
                "--keep-open=no" if app_ref.autoplay_var.get() else "--keep-open=yes"
            )
        else:
            play_target = direct_url
            keep_open_flag = "--keep-open=yes"

        pipe_path = rf"\\.\pipe\mpv-mediahub-{uuid.uuid4().hex[:8]}"
        cmd = [
            mpv_bin,
            f"--input-ipc-server={pipe_path}",
            f"--user-agent={USER_AGENT}",
            f"--http-header-fields=Referer: {ref},Origin: {origin}",
            "--stream-lavf-o=http_persistent=1,reconnect=1,reconnect_streamed=1,reconnect_delay_max=5",
            "--osc=yes",
            "--script-opts=osc-visibility=always",
            keep_open_flag,
            "--cache=yes",
            "--cache-pause-initial=yes",
            "--cache-pause-wait=3",
            "--demuxer-readahead-secs=120",
            "--demuxer-max-bytes=300MiB",
            "--hls-bitrate=max",
        ]
        if start_sec > 3.0:
            cmd.append(f"--start={int(start_sec)}")
        if mtype == "movie":
            cmd.append(f"--force-media-title={label}")
        cmd.append(play_target)

        proc = subprocess.Popen(cmd)
        threading.Thread(
            target=_monitor_mpv_progress,
            args=(app_ref, proc, pipe_path, item, base_title, state_ref),
            daemon=True,
        ).start()
    except Exception as exc:
        err = re.sub(r"\x1b\[[0-9;]*m", "", str(exc))
        app_ref.after(0, lambda: app_ref.set_status("Server failed — switch server"))
        app_ref.after(0, lambda: messagebox.showerror("Stream Error", err))
