import io
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import tkinter as tk
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from tkinter import messagebox

import customtkinter as ctk
import requests
from PIL import Image
from playwright.sync_api import sync_playwright

if getattr(sys, "frozen", False):
    APP_DIR = Path(sys.executable).resolve().parent
else:
    APP_DIR = Path(__file__).resolve().parent

CONFIG_PATH = APP_DIR / "servers.json"
OFFLINE_DIR = APP_DIR / "offline_vault"
OFFLINE_DIR.mkdir(exist_ok=True)
CACHE_DIR = APP_DIR / ".cache_posters"
CACHE_DIR.mkdir(exist_ok=True)

DEFAULT_MPV = r"C:\Program Files\MPV Player\mpv.exe"
DEFAULT_FFMPEG = (
    r"C:\Users\Daniel Jabez Enage\AppData\Local\Microsoft\WinGet\Packages"
    r"\Gyan.FFmpeg_Microsoft.Winget.Source_8wekyb3d8bbwe\ffmpeg-9.1-full_build\bin\ffmpeg.exe"
)


def load_config() -> dict:
    if not CONFIG_PATH.exists():
        default_cfg = {
            "tmdb_api_key": "YOUR_TMDB_V3_API_KEY",
            "mpv_path": DEFAULT_MPV,
            "ffmpeg_path": DEFAULT_FFMPEG,
            "servers": [
                {
                    "name": "Server 1 (Vidfast)",
                    "movie_url": "https://vidfast.vc/movie/{id}?autoplay=true",
                    "tv_url": "https://vidfast.vc/tv/{id}/{season}/{episode}?autoplay=true",
                    "referer": "https://cinehd.ac/",
                }
            ],
        }
        CONFIG_PATH.write_text(json.dumps(default_cfg, indent=2), encoding="utf-8")
    cfg = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
    cfg.setdefault("mpv_path", DEFAULT_MPV)
    cfg.setdefault("ffmpeg_path", DEFAULT_FFMPEG)
    cfg.setdefault("servers", [])
    return cfg


def save_config(cfg: dict):
    CONFIG_PATH.write_text(json.dumps(cfg, indent=2), encoding="utf-8")


def sanitize_filename(name: str) -> str:
    return re.sub(r'[\\/*?:"<>|]', "", name).strip()


def sniff_stream_url(embed_url: str, referer: str = "", timeout_ms: int = 25000):
    if any(ext in embed_url.lower() for ext in (".m3u8", ".mp4")):
        return embed_url, {"Referer": referer} if referer else {}

    parent_origin = referer if referer.startswith("http") else "https://cinehd.ac/"
    wrapper_url = parent_origin.rstrip("/") + "/watch"
    captured_url = None
    captured_headers = {"Referer": parent_origin}
    seen_xhr = []

    with sync_playwright() as p:
        launch_args = ["--headless=new", "--disable-blink-features=AutomationControlled"]
        brave_exe = Path(r"C:\Program Files\BraveSoftware\Brave-Browser\Application\brave.exe")
        if brave_exe.exists():
            browser = p.chromium.launch(executable_path=str(brave_exe), headless=True, args=launch_args)
        else:
            try:
                browser = p.chromium.launch(channel="msedge", headless=True, args=launch_args)
            except Exception:
                browser = p.chromium.launch(headless=True, args=launch_args)

        context = browser.new_context(
            user_agent="Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
            viewport={"width": 1280, "height": 720},
        )
        context.add_init_script("Object.defineProperty(navigator, 'webdriver', {get: () => undefined});")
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
            req_url = request.url.lower()
            if ".m3u8" in req_url or ".mp4" in req_url:
                record_hit(request.url, request.headers)

        def on_response(response):
            if captured_url:
                return
            try:
                ctype = response.headers.get("content-type", "").lower()
                if "mpegurl" in ctype or "mp4" in ctype:
                    record_hit(response.url, response.request.headers)
                    return
                if response.request.resource_type in ("xhr", "fetch"):
                    if len(seen_xhr) < 5 and "vidfast" in response.url:
                        seen_xhr.append(f"{response.status} {response.url[:65]}")
                    if response.status == 200:
                        head = response.body()[:32].lstrip()
                        if head.startswith(b"#EXTM3U"):
                            record_hit(response.url, response.request.headers)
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
        raise RuntimeError(f"No stream detected from this server.{detail}")
    return captured_url, captured_headers

def start_season_playlist_server(
    app_ref,
    tmdb_id: int,
    base_title: str,
    srv: dict,
    start_season: int,
    start_episode: int,
    first_direct_url: str,
    first_headers: dict,
) -> Path:
    ref_default = first_headers.get("Referer") or srv.get("referer") or "https://vidfast.vc/"
    origin_default = first_headers.get("Origin") or "/".join(ref_default.split("/")[:3])
    ua = (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/131.0.0.0 Safari/537.36"
    )

    episodes_queue = []
    try:
        details = app_ref._tmdb_get(f"tv/{tmdb_id}")
        seasons = sorted(
            s.get("season_number")
            for s in details.get("seasons", [])
            if s.get("season_number", 0) >= start_season
        )
        if not seasons:
            seasons = [start_season]

        for s_num in seasons:
            s_data = app_ref._tmdb_get(f"tv/{tmdb_id}/season/{s_num}")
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
            ep_label = sanitize_filename(f"{base_title} S{s_num:02d}E{e_num:02d}")

            def sync_ui():
                app_ref.season_entry.delete(0, "end")
                app_ref.season_entry.insert(0, str(s_num))
                app_ref.episode_entry.delete(0, "end")
                app_ref.episode_entry.insert(0, str(e_num))
                app_ref._highlight_episode_pill(e_num)
                app_ref.status_label.configure(text=f"Playing: {ep_label}")

            app_ref.after(0, sync_ui)

            try:
                with resolve_lock:
                    if (s_num, e_num) in resolved_cache:
                        target_url, ref, origin = resolved_cache[(s_num, e_num)]
                    else:
                        app_ref.after(
                            0, lambda: app_ref.status_label.configure(text=f"Sniffing {ep_label}...")
                        )
                        page_url = srv["tv_url"].format(id=tmdb_id, season=s_num, episode=e_num)
                        target_url, hdrs = sniff_stream_url(page_url, srv.get("referer", ""))
                        ref = hdrs.get("Referer") or ref_default
                        origin = hdrs.get("Origin") or "/".join(ref.split("/")[:3])
                        resolved_cache[(s_num, e_num)] = (target_url, ref, origin)
                        app_ref.after(
                            0, lambda: app_ref.status_label.configure(text=f"Playing: {ep_label}")
                        )

                # Fetch the HLS playlist with full Referer/Origin headers and rewrite relative URLs
                # so mpv plays at full 1080p speed even after crossing episodes
                r = requests.get(
                    target_url,
                    headers={"User-Agent": ua, "Referer": ref, "Origin": origin},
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


class MediaHubApp(ctk.CTk):
    def __init__(self):
        super().__init__()
        ctk.set_appearance_mode("dark")
        ctk.set_default_color_theme("blue")

        self.title("MediaHub")
        self.geometry("1100x700")
        self.minsize(920, 600)

        self.config_data = load_config()
        self.selected_item = None
        self.search_results = []
        self.poster_ctk_img = None
        self.active_dl_proc = None
        self.cancel_dl_event = threading.Event()
        self.season_numbers = []
        self.episode_map = {}
        self.ep_buttons = {}
        self.active_mpv_proc = None
        self.mpv_stop_event = threading.Event()
        self.mpv_lock = threading.Lock()

        self._build_ui()
        self._load_settings_into_ui()
        self.load_trending()

    def _build_ui(self):
        top_bar = ctk.CTkFrame(self, height=54, corner_radius=10)
        top_bar.pack(fill="x", padx=14, pady=(12, 8))

        self.search_entry = ctk.CTkEntry(
            top_bar, placeholder_text="Search movies or TV series on TMDB...", width=360
        )
        self.search_entry.pack(side="left", padx=(10, 6), pady=8)
        self.search_entry.bind("<Return>", lambda _: self.search_tmdb())

        ctk.CTkButton(top_bar, text="Search", width=90, command=self.search_tmdb).pack(side="left", padx=4)
        ctk.CTkButton(
            top_bar, text="Trending", width=90, fg_color="#334155", hover_color="#475569", command=self.load_trending
        ).pack(side="left", padx=4)

        self.status_label = ctk.CTkLabel(top_bar, text="Ready", text_color="#94A3B8")
        self.status_label.pack(side="right", padx=14)

        self.tabs = ctk.CTkTabview(self, corner_radius=10)
        self.tabs.pack(fill="both", expand=True, padx=14, pady=(0, 14))

        tab_browse = self.tabs.add("Browse & Stream")
        tab_offline = self.tabs.add("Offline Downloads")
        tab_settings = self.tabs.add("Settings")

        # --- BROWSE TAB ---
        left_pane = ctk.CTkFrame(tab_browse, width=330, corner_radius=10)
        left_pane.pack(side="left", fill="y", padx=(0, 8), pady=6)
        left_pane.pack_propagate(False)

        self.results_scroll = ctk.CTkScrollableFrame(left_pane, label_text="Catalog")
        self.results_scroll.pack(fill="both", expand=True, padx=8, pady=8)

        right_pane = ctk.CTkFrame(tab_browse, corner_radius=10)
        right_pane.pack(side="right", fill="both", expand=True, padx=(8, 0), pady=6)

        hero_row = ctk.CTkFrame(right_pane, fg_color="transparent")
        hero_row.pack(fill="x", padx=16, pady=(14, 8))

        self.poster_label = ctk.CTkLabel(
            hero_row,
            text="No Poster",
            width=130,
            height=195,
            fg_color="#1E293B",
            corner_radius=8,
        )
        self.poster_label.pack(side="left", padx=(0, 14))

        meta_col = ctk.CTkFrame(hero_row, fg_color="transparent")
        meta_col.pack(side="left", fill="both", expand=True)

        self.detail_title = ctk.CTkLabel(
            meta_col, text="Select a title", font=("Segoe UI", 20, "bold"), wraplength=470, anchor="w", justify="left"
        )
        self.detail_title.pack(anchor="w")

        self.detail_meta = ctk.CTkLabel(meta_col, text="", text_color="#38BDF8", anchor="w")
        self.detail_meta.pack(anchor="w", pady=(2, 6))

        self.detail_overview = ctk.CTkLabel(
            meta_col, text="", wraplength=470, justify="left", text_color="#CBD5E1", anchor="w"
        )
        self.detail_overview.pack(anchor="w", fill="x")

        # Season & Episode selectors (populated automatically from TMDB for TV shows)
        ep_card = ctk.CTkFrame(right_pane, fg_color="#1E293B", corner_radius=8)
        ep_card.pack(fill="x", padx=16, pady=6)

        ep_row = ctk.CTkFrame(ep_card, fg_color="transparent")
        ep_row.pack(fill="x", padx=10, pady=8)

        ctk.CTkLabel(ep_row, text="Season:").pack(side="left", padx=(0, 4))
        self.season_menu = ctk.CTkOptionMenu(ep_row, values=["1"], width=120, command=self._on_season_selected)
        self.season_menu.pack(side="left", padx=(0, 6))
        self.season_entry = ctk.CTkEntry(ep_row, width=48)
        self.season_entry.insert(0, "1")
        self.season_entry.pack(side="left", padx=(0, 14))

        ctk.CTkLabel(ep_row, text="Episode:").pack(side="left", padx=(0, 4))
        self.episode_menu = ctk.CTkOptionMenu(ep_row, values=["1"], width=220, command=self._on_episode_selected)
        self.episode_menu.pack(side="left", padx=(0, 6))
        self.episode_entry = ctk.CTkEntry(ep_row, width=48)
        self.episode_entry.insert(0, "1")
        self.episode_entry.pack(side="left")

        self.autoplay_var = ctk.BooleanVar(value=True)
        self.autoplay_switch = ctk.CTkSwitch(
         ep_row,
         text="Auto-Play Season",
         variable=self.autoplay_var,
        )
        self.autoplay_switch.pack(side="right", padx=(10, 0))

        # Server & Download Quality selectors
        opt_row = ctk.CTkFrame(right_pane, fg_color="transparent")
        opt_row.pack(fill="x", padx=16, pady=6)

        ctk.CTkLabel(opt_row, text="Server:").pack(side="left", padx=(0, 6))
        server_names = [s["name"] for s in self.config_data.get("servers", [])]
        self.server_var = ctk.StringVar(value=server_names[0] if server_names else "Server 1")
        self.server_menu = ctk.CTkOptionMenu(
            opt_row, values=server_names or ["Server 1"], variable=self.server_var, width=210
        )
        self.server_menu.pack(side="left", padx=(0, 14))

        ctk.CTkLabel(opt_row, text="Download Quality:").pack(side="left", padx=(0, 6))
        self.dl_quality_var = ctk.StringVar(value="Best (Original)")
        self.dl_quality_menu = ctk.CTkOptionMenu(
            opt_row,
            values=["Best (Original)", "720p", "480p"],
            variable=self.dl_quality_var,
            width=150,
        )
        self.dl_quality_menu.pack(side="left")
        self.autoplay_var = ctk.BooleanVar(value=True)
        self.autoplay_switch = ctk.CTkSwitch(
            opt_row,
            text="Auto-Play Next Episode",
            variable=self.autoplay_var,
        )
        self.autoplay_switch.pack(side="left", padx=(14, 0))

        # Action buttons: Stream, Download, Cancel
        btn_row = ctk.CTkFrame(right_pane, fg_color="transparent")
        btn_row.pack(fill="x", padx=16, pady=(8, 6))

        ctk.CTkButton(btn_row, text="▶ Stream Now", height=40, command=self.start_stream).pack(
            side="left", fill="x", expand=True, padx=(0, 6)
        )
        self.dl_btn = ctk.CTkButton(
            btn_row,
            text="⬇ Download MP4",
            height=40,
            fg_color="#059669",
            hover_color="#047857",
            command=self.start_download,
        )
        self.dl_btn.pack(side="left", fill="x", expand=True, padx=6)

        self.cancel_btn = ctk.CTkButton(
            btn_row,
            text="✕ Cancel",
            height=40,
            width=110,
            fg_color="#DC2626",
            hover_color="#B91C1C",
            command=self.cancel_download,
            state="disabled",
        )
        self.cancel_btn.pack(side="right", padx=(6, 0))

        self.progress_bar = ctk.CTkProgressBar(right_pane)
        self.progress_bar.pack(fill="x", padx=16, pady=(10, 4))
        self.progress_bar.set(0)

        self.progress_text = ctk.CTkLabel(right_pane, text="", text_color="#94A3B8")
        self.progress_text.pack(anchor="w", padx=16)

        # --- OFFLINE TAB ---
        offline_top = ctk.CTkFrame(tab_offline, fg_color="transparent")
        offline_top.pack(fill="x", padx=8, pady=6)
        ctk.CTkButton(
            offline_top, text="Refresh Offline List", width=150, command=self.refresh_offline_list
        ).pack(side="right")

        dl_status_card = ctk.CTkFrame(tab_offline, fg_color="#1E293B", corner_radius=8)
        dl_status_card.pack(fill="x", padx=8, pady=(0, 8))

        dl_header = ctk.CTkFrame(dl_status_card, fg_color="transparent")
        dl_header.pack(fill="x", padx=12, pady=(8, 4))

        self.progress_text = ctk.CTkLabel(
            dl_header, text="No active download", text_color="#E2E8F0", font=("Segoe UI", 13, "bold")
        )
        self.progress_text.pack(side="left")

        self.cancel_btn = ctk.CTkButton(
            dl_header,
            text="✕ Cancel",
            width=90,
            height=28,
            fg_color="#DC2626",
            hover_color="#B91C1C",
            command=self.cancel_download,
            state="disabled",
        )
        self.cancel_btn.pack(side="right")

        self.progress_bar = ctk.CTkProgressBar(dl_status_card, height=14)
        self.progress_bar.pack(fill="x", padx=12, pady=(0, 10))
        self.progress_bar.set(0)

        self.offline_scroll = ctk.CTkScrollableFrame(tab_offline, label_text="Saved Videos (offline_vault)")
        self.offline_scroll.pack(fill="both", expand=True, padx=8, pady=6)
        self.refresh_offline_list()

        # --- SETTINGS TAB ---
        settings_scroll = ctk.CTkScrollableFrame(tab_settings, label_text="Application & Stream Settings (servers.json)")
        settings_scroll.pack(fill="both", expand=True, padx=8, pady=8)

        ctk.CTkLabel(settings_scroll, text="TMDB API Key:").pack(anchor="w", padx=10, pady=(8, 2))
        self.cfg_tmdb_entry = ctk.CTkEntry(settings_scroll, width=520)
        self.cfg_tmdb_entry.pack(anchor="w", padx=10, pady=(0, 8))

        ctk.CTkLabel(settings_scroll, text="mpv.exe Path:").pack(anchor="w", padx=10, pady=(4, 2))
        self.cfg_mpv_entry = ctk.CTkEntry(settings_scroll, width=680)
        self.cfg_mpv_entry.pack(anchor="w", padx=10, pady=(0, 8))

        ctk.CTkLabel(settings_scroll, text="ffmpeg.exe Path:").pack(anchor="w", padx=10, pady=(4, 2))
        self.cfg_ffmpeg_entry = ctk.CTkEntry(settings_scroll, width=680)
        self.cfg_ffmpeg_entry.pack(anchor="w", padx=10, pady=(0, 8))

        ctk.CTkLabel(
            settings_scroll,
            text="Servers JSON Array (edit domains, URLs, or referers directly without rebuilding EXE):",
        ).pack(anchor="w", padx=10, pady=(6, 2))
        self.cfg_servers_box = ctk.CTkTextbox(settings_scroll, height=220, width=780)
        self.cfg_servers_box.pack(anchor="w", padx=10, pady=(0, 10))

        ctk.CTkButton(
            settings_scroll,
            text="Save Settings",
            height=38,
            width=160,
            fg_color="#2563EB",
            hover_color="#1D4ED8",
            command=self._save_settings_from_ui,
        ).pack(anchor="w", padx=10, pady=(4, 14))

    def _parse_episode_selection(self, raw_text: str, max_ep: int = 50) -> list[int]:
        cleaned = (raw_text or "").strip()
        if not cleaned:
            return [1]
        picked = set()
        for part in cleaned.split(","):
            part = part.strip()
            if "-" in part:
                bounds = part.split("-", 1)
                if bounds[0].strip().isdigit() and bounds[1].strip().isdigit():
                    a, b = int(bounds[0].strip()), int(bounds[1].strip())
                    for n in range(min(a, b), max(a, b) + 1):
                        if n > 0:
                            picked.add(n)
            elif part.isdigit():
                n = int(part)
                if n > 0:
                    picked.add(n)
        if not picked:
            cur_match = re.search(r"\d+", self.episode_entry.get() or "1")
            return [int(cur_match.group(0)) if cur_match else 1]
        return sorted(n for n in picked if n <= max(max_ep, max(picked)))

    def _set_dl_ui_progress(self, pct: float, text: str):
        self.progress_bar.set(max(0.0, min(1.0, pct)))
        self.progress_text.configure(text=text)

    def _enqueue_download_jobs(self, jobs: list):
        if self.active_dl_proc and self.active_dl_proc.poll() is None:
            messagebox.showinfo("Download Active", "A download is already in progress. Cancel it first.")
            return
        self.tabs.set("Offline Downloads")
        self.cancel_dl_event.clear()
        self.cancel_btn.configure(state="normal")
        self.dl_btn.configure(state="disabled")
        threading.Thread(target=self._run_download_queue, args=(jobs,), daemon=True).start()

    def _run_download_queue(self, jobs: list):
        total_jobs = len(jobs)
        for idx, (page_url, referer, label, qual) in enumerate(jobs, start=1):
            if self.cancel_dl_event.is_set():
                break
            prefix = f"[{idx}/{total_jobs}] " if total_jobs > 1 else ""
            self._download_worker(page_url, referer, label, qual, status_prefix=prefix)
        self.after(0, lambda: self.cancel_btn.configure(state="disabled"))
        self.after(0, lambda: self.dl_btn.configure(state="normal"))
    
    def _load_settings_into_ui(self):
        self.cfg_tmdb_entry.delete(0, "end")
        self.cfg_tmdb_entry.insert(0, self.config_data.get("tmdb_api_key", ""))

        self.cfg_mpv_entry.delete(0, "end")
        self.cfg_mpv_entry.insert(0, self.config_data.get("mpv_path", DEFAULT_MPV))

        self.cfg_ffmpeg_entry.delete(0, "end")
        self.cfg_ffmpeg_entry.insert(0, self.config_data.get("ffmpeg_path", DEFAULT_FFMPEG))

        self.cfg_servers_box.delete("1.0", "end")
        self.cfg_servers_box.insert("1.0", json.dumps(self.config_data.get("servers", []), indent=2))

    def _save_settings_from_ui(self):
        try:
            servers_parsed = json.loads(self.cfg_servers_box.get("1.0", "end").strip())
            if not isinstance(servers_parsed, list):
                raise ValueError("Servers must be a JSON list [...]")
            self.config_data["tmdb_api_key"] = self.cfg_tmdb_entry.get().strip()
            self.config_data["mpv_path"] = self.cfg_mpv_entry.get().strip() or DEFAULT_MPV
            self.config_data["ffmpeg_path"] = self.cfg_ffmpeg_entry.get().strip() or DEFAULT_FFMPEG
            self.config_data["servers"] = servers_parsed
            save_config(self.config_data)

            names = [s.get("name", f"Server {i+1}") for i, s in enumerate(servers_parsed)]
            self.server_menu.configure(values=names or ["Server 1"])
            if names and self.server_var.get() not in names:
                self.server_var.set(names[0])

            messagebox.showinfo("Settings Saved", "Updated servers.json successfully.")
        except Exception as exc:
            messagebox.showerror("Invalid Settings", f"Could not save settings:\n{exc}")

    def _tmdb_get(self, endpoint: str, params: dict = None):
        params = dict(params or {})
        params["api_key"] = self.config_data.get("tmdb_api_key", "")
        r = requests.get(f"https://api.themoviedb.org/3/{endpoint}", params=params, timeout=12)
        r.raise_for_status()
        return r.json()

    def load_trending(self):
        threading.Thread(target=self._fetch_catalog, args=("trending/all/week", {}), daemon=True).start()

    def search_tmdb(self):
        q = self.search_entry.get().strip()
        if not q:
            return
        threading.Thread(target=self._fetch_catalog, args=("search/multi", {"query": q}), daemon=True).start()

    def _fetch_catalog(self, endpoint: str, params: dict):
        self.after(0, lambda: self.status_label.configure(text="Searching TMDB..."))
        try:
            data = self._tmdb_get(endpoint, params)
            raw = data.get("results", [])
            filtered = [x for x in raw if x.get("media_type") in ("movie", "tv")]
            self.search_results = filtered
            self.after(0, self._render_catalog)
        except Exception as exc:
            err = str(exc)
            self.after(0, lambda: self.status_label.configure(text=f"API Error: {err}"))

    def _render_catalog(self):
        for child in self.results_scroll.winfo_children():
            child.destroy()

        for item in self.search_results:
            mtype = item.get("media_type", "movie")
            title = item.get("title") if mtype == "movie" else item.get("name")
            year = (item.get("release_date") or item.get("first_air_date") or "")[:4]
            badge = "MOVIE" if mtype == "movie" else "TV"

            btn = ctk.CTkButton(
                self.results_scroll,
                text=f"[{badge}] {title} ({year})",
                anchor="w",
                fg_color="#1E293B",
                hover_color="#334155",
                command=lambda it=item: self.select_title(it),
            )
            btn.pack(fill="x", pady=3)

        self.status_label.configure(text=f"Loaded {len(self.search_results)} titles")

    def select_title(self, item: dict):
        self.selected_item = item
        mtype = item.get("media_type", "movie")
        title = item.get("title") if mtype == "movie" else item.get("name")
        year = (item.get("release_date") or item.get("first_air_date") or "")[:4]

        self.detail_title.configure(text=f"{title} ({year})")
        self.detail_meta.configure(text=f"Type: {mtype.upper()}   |   TMDB ID: {item.get('id')}")
        self.detail_overview.configure(text=item.get("overview") or "No synopsis available.")

        poster_path = item.get("poster_path")
        if poster_path:
            threading.Thread(target=self._load_poster, args=(poster_path,), daemon=True).start()
        else:
            self.poster_label.configure(image=None, text="No Poster")

        if mtype == "tv" and item.get("id"):
            threading.Thread(target=self._load_tv_seasons, args=(item["id"],), daemon=True).start()
        else:
            self.season_menu.configure(values=["1"])
            self.season_menu.set("1")
            self.episode_menu.configure(values=["1"])
            self.episode_menu.set("1")

    def _load_poster(self, poster_path: str):
        try:
            cache_file = CACHE_DIR / poster_path.lstrip("/")
            if not cache_file.exists():
                resp = requests.get(f"https://image.tmdb.org/t/p/w342{poster_path}", timeout=10)
                resp.raise_for_status()
                cache_file.parent.mkdir(parents=True, exist_ok=True)
                cache_file.write_bytes(resp.content)

            pil_img = Image.open(cache_file).convert("RGB")
            ctk_img = ctk.CTkImage(light_image=pil_img, dark_image=pil_img, size=(130, 195))
            self.after(0, lambda img=ctk_img: self._apply_poster(img))
        except Exception:
            pass

    def _apply_poster(self, ctk_img):
        self.poster_ctk_img = ctk_img
        self.poster_label.configure(image=ctk_img, text="")

    def _load_tv_seasons(self, tv_id: int):
        try:
            details = self._tmdb_get(f"tv/{tv_id}")
            seasons = [
                s.get("season_number")
                for s in details.get("seasons", [])
                if s.get("season_number", 0) > 0
            ]
            if not seasons:
                seasons = [1]
            self.season_numbers = seasons
            labels = [f"Season {n}" for n in seasons]
            self.after(0, lambda: self.season_menu.configure(values=labels))
            self.after(0, lambda: self.season_menu.set(labels[0]))
            self._load_tv_episodes(tv_id, seasons[0])
        except Exception:
            pass

    def _on_season_selected(self, choice: str):
        m = re.search(r"(\d+)", choice)
        s_num = int(m.group(1)) if m else 1
        self.season_entry.delete(0, "end")
        self.season_entry.insert(0, str(s_num))
        if self.selected_item and self.selected_item.get("media_type") == "tv":
            threading.Thread(
                target=self._load_tv_episodes, args=(self.selected_item["id"], s_num), daemon=True
            ).start()

    def _load_tv_episodes(self, tv_id: int, season_num: int):
        try:
            s_data = self._tmdb_get(f"tv/{tv_id}/season/{season_num}")
            eps = s_data.get("episodes", [])
            if not eps:
                return
            ep_labels = []
            ep_lookup = {}
            for ep in eps:
                num = ep.get("episode_number", 1)
                name = ep.get("name") or f"Episode {num}"
                lbl = f"E{num:02d} - {name[:32]}"
                ep_labels.append(lbl)
                ep_lookup[lbl] = num

            self.episode_map = ep_lookup
            first_lbl = ep_labels[0]
            first_num = ep_lookup[first_lbl]

            def update_ep_ui():
                self.episode_menu.configure(values=ep_labels)
                self.episode_menu.set(first_lbl)
                self.episode_entry.delete(0, "end")
                self.episode_entry.insert(0, str(first_num))

            self.after(0, update_ep_ui)
        except Exception:
            pass

    def _on_episode_selected(self, choice: str):
        ep_num = self.episode_map.get(choice)
        if ep_num is None:
            m = re.search(r"E?(\d+)", choice, re.IGNORECASE)
            ep_num = int(m.group(1)) if m else 1
        self.episode_entry.delete(0, "end")
        self.episode_entry.insert(0, str(ep_num))
        
    def _render_episode_grid(self, eps: list):
     for child in self.ep_grid_frame.winfo_children():
         child.destroy()
     self.ep_buttons.clear()

     cols = 10
     for idx, ep in enumerate(eps):
         num = ep.get("episode_number", idx + 1)
         r, c = divmod(idx, cols)
         btn = ctk.CTkButton(
             self.ep_grid_frame,
             text=f"{num:02d}",
             width=42,
             height=30,
             fg_color="#1E293B",
             hover_color="#2563EB",
             command=lambda n=num: self._jump_to_episode_pill(n),
         )
         btn.grid(row=r, column=c, padx=3, pady=3)
         self.ep_buttons[num] = btn

     self._highlight_episode_pill(1)

    def _highlight_episode_pill(self, ep_num: int):
     for num, btn in self.ep_buttons.items():
         btn.configure(fg_color="#2563EB" if num == ep_num else "#1E293B")

    def _jump_to_episode_pill(self, ep_num: int):
     self.episode_entry.delete(0, "end")
     self.episode_entry.insert(0, str(ep_num))
     self._highlight_episode_pill(ep_num)
     for lbl, num in self.episode_map.items():
         if num == ep_num:
             self.episode_menu.set(lbl)
             break
    
    def _build_target_url(self):
        if not self.selected_item:
            messagebox.showwarning("No Title", "Select a movie or series first.")
            return None, None, None

        mtype = self.selected_item.get("media_type", "movie")
        tmdb_id = self.selected_item.get("id")
        base_title = self.selected_item.get("title") or self.selected_item.get("name") or "Media"

        s_match = re.search(r"\d+", self.season_entry.get() or "")
        e_match = re.search(r"\d+", self.episode_entry.get() or "")
        season = int(s_match.group(0)) if s_match else 1
        episode = int(e_match.group(0)) if e_match else 1

        srv_name = self.server_var.get()
        srv = next((s for s in self.config_data.get("servers", []) if s.get("name") == srv_name), None)
        if not srv:
            messagebox.showerror("Server Missing", f"No server config found for '{srv_name}'.")
            return None, None, None

        if mtype == "movie":
            url = srv["movie_url"].format(id=tmdb_id)
            label = sanitize_filename(base_title)
        else:
            tv_tmpl = srv.get("tv_url", "")
            if not tv_tmpl:
                messagebox.showerror("TV URL Missing", f"'{srv_name}' has no tv_url configured in Settings.")
                return None, None, None
            url = tv_tmpl.format(id=tmdb_id, season=season, episode=episode)
            label = sanitize_filename(f"{base_title} S{season:02d}E{episode:02d}")

        return url, srv.get("referer", ""), label

    def start_stream(self):
        url, referer, label = self._build_target_url()
        if not url:
            return
        threading.Thread(target=self._resolve_and_play, args=(url, referer, label), daemon=True).start()

    def _send_mpv_command(self, pipe_name: str, payload: dict):
        try:
            with open(pipe_name, "r+b", buffering=0) as pipe:
                raw = (json.dumps(payload) + "\n").encode("utf-8")
                pipe.write(raw)
        except Exception:
            pass

    def _next_tv_coords(self, season_num: int, episode_num: int):
        if not self.selected_item or self.selected_item.get("media_type") != "tv":
            return None
        tv_id = self.selected_item.get("id")
        try:
            s_data = self._tmdb_get(f"tv/{tv_id}/season/{season_num}")
            eps = [e.get("episode_number") for e in s_data.get("episodes", []) if e.get("episode_number")]
            if eps and episode_num < max(eps):
                next_ep = next((n for n in sorted(eps) if n > episode_num), episode_num + 1)
                return season_num, next_ep

            details = self._tmdb_get(f"tv/{tv_id}")
            seasons = sorted(
                s.get("season_number")
                for s in details.get("seasons", [])
                if s.get("season_number", 0) > season_num
            )
            if seasons:
                return seasons[0], 1
        except Exception:
            pass
        return season_num, episode_num + 1

    def _advance_episode_in_mpv(self, pipe_name: str, current_season: int, current_episode: int):
        coords = self._next_tv_coords(current_season, current_episode)
        if not coords:
            return None
        next_s, next_e = coords
        mtype = self.selected_item.get("media_type", "tv")
        tmdb_id = self.selected_item.get("id")
        base_title = self.selected_item.get("name") or self.selected_item.get("title") or "Episode"

        srv_name = self.server_var.get()
        srv = next((s for s in self.config_data.get("servers", []) if s.get("name") == srv_name), None)
        if not srv or mtype != "tv":
            return None

        next_label = sanitize_filename(f"{base_title} S{next_s:02d}E{next_e:02d}")
        next_page_url = srv["tv_url"].format(id=tmdb_id, season=next_s, episode=next_e)
        referer = srv.get("referer", "")

        def sync_ui():
            self.season_entry.delete(0, "end")
            self.season_entry.insert(0, str(next_s))
            self.episode_entry.delete(0, "end")
            self.episode_entry.insert(0, str(next_e))
            self.status_label.configure(text=f"Sniffing {next_label}...")

        self.after(0, sync_ui)
        direct_url, headers = sniff_stream_url(next_page_url, referer)
        ref = headers.get("Referer", referer or "https://vidfast.vc/")
        origin = headers.get("Origin") or "/".join(ref.split("/")[:3])
        ua = (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) "
            "Chrome/131.0.0.0 Safari/537.36"
        )

        self._send_mpv_command(pipe_name, {"command": ["set_property", "user-agent", ua]})
        self._send_mpv_command(
            pipe_name,
            {"command": ["set_property", "http-header-fields", [f"Referer: {ref}", f"Origin: {origin}"]]},
        )
        self._send_mpv_command(pipe_name, {"command": ["set_property", "title", next_label]})
        self._send_mpv_command(pipe_name, {"command": ["loadfile", direct_url, "replace"]})
        self.after(0, lambda lbl=next_label: self.status_label.configure(text=f"Playing: {lbl}"))
        return next_s, next_e

    def _watch_mpv_ipc(self, pipe_name: str, proc: subprocess.Popen, start_season: int, start_episode: int):
        cur_s, cur_e = start_season, start_episode
        advancing = False

        for _ in range(40):
            if self.mpv_stop_event.is_set() or proc.poll() is not None:
                return
            try:
                with open(pipe_name, "r+b", buffering=0) as pipe:
                    while not self.mpv_stop_event.is_set() and proc.poll() is None:
                        line = pipe.readline()
                        if not line:
                            time.sleep(0.1)
                            continue
                        text = line.decode("utf-8", errors="ignore")

                        manual_next = '"mediahub_next_episode"' in text
                        auto_eof = (
                            self.autoplay_var.get()
                            and '"event":"end-file"' in text.replace(" ", "")
                            and '"reason":"eof"' in text.replace(" ", "")
                        )

                        if (manual_next or auto_eof) and not advancing and self.selected_item and self.selected_item.get("media_type") == "tv":
                            advancing = True
                            try:
                                nxt = self._advance_episode_in_mpv(pipe_name, cur_s, cur_e)
                                if nxt:
                                    cur_s, cur_e = nxt
                            finally:
                                advancing = False
                return
            except OSError:
                time.sleep(0.25)

    def _ensure_mpv_input_conf(self) -> Path:
        conf_path = CACHE_DIR / "mediahub_mpv_input.conf"
        conf_path.write_text(
            "playlist-next script-message mediahub_next_episode\n"
            "Shift+n script-message mediahub_next_episode\n",
            encoding="utf-8",
        )
        return conf_path

    def _resolve_and_play(self, page_url: str, referer: str, label: str):
        self.after(0, lambda: self.status_label.configure(text="Sniffing stream URL..."))
        try:
            direct_url, headers = sniff_stream_url(page_url, referer)
            ref = headers.get("Referer", referer or "https://vidfast.vc/")
            origin = headers.get("Origin") or "/".join(ref.split("/")[:3])
            ua = (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) "
                "Chrome/131.0.0.0 Safari/537.36"
            )

            self.after(0, lambda: self.status_label.configure(text=f"Playing: {label}"))
            cfg_mpv = Path(self.config_data.get("mpv_path", DEFAULT_MPV))
            mpv_bin = str(cfg_mpv) if cfg_mpv.exists() else shutil.which("mpv")

            if mpv_bin:
                mtype = self.selected_item.get("media_type", "movie") if self.selected_item else "movie"
                srv_name = self.server_var.get()
                srv = next((s for s in self.config_data.get("servers", []) if s.get("name") == srv_name), None)

                if mtype == "tv" and srv and self.selected_item:
                    s_num = int(re.search(r"\d+", self.season_entry.get() or "1").group(0))
                    e_num = int(re.search(r"\d+", self.episode_entry.get() or "1").group(0))
                    base_title = self.selected_item.get("name") or self.selected_item.get("title") or label
                    m3u_file = start_season_playlist_server(
                        self,
                        self.selected_item["id"],
                        base_title,
                        srv,
                        s_num,
                        e_num,
                        direct_url,
                        headers,
                    )
                    play_target = str(m3u_file)
                    keep_open_flag = "--keep-open=no" if self.autoplay_var.get() else "--keep-open=yes"
                else:
                    play_target = direct_url
                    keep_open_flag = "--keep-open=yes"

                cmd = [
                    mpv_bin,
                    f"--user-agent={ua}",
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
                    play_target,
                ]
                if mtype == "movie":
                    cmd.insert(1, f"--force-media-title={label}")
                subprocess.Popen(cmd)
            else:
                os.startfile(direct_url)
        except Exception as exc:
            err = re.sub(r"\x1b\[[0-9;]*m", "", str(exc))
            self.after(0, lambda: self.status_label.configure(text="Server failed — switch server"))
            self.after(0, lambda: messagebox.showerror("Stream Error", err))

    def start_download(self):
        if not self.selected_item:
            messagebox.showwarning("No Title", "Select a movie or series first.")
            return

        mtype = self.selected_item.get("media_type", "movie")
        tmdb_id = self.selected_item.get("id")
        base_title = self.selected_item.get("title") or self.selected_item.get("name") or "Media"
        srv_name = self.server_var.get()
        srv = next((s for s in self.config_data.get("servers", []) if s.get("name") == srv_name), None)
        if not srv:
            messagebox.showerror("Server Missing", f"No server config found for '{srv_name}'.")
            return

        if mtype == "movie":
            url = srv["movie_url"].format(id=tmdb_id)
            label = sanitize_filename(base_title)
            self._enqueue_download_jobs(
                [(url, srv.get("referer", ""), label, self.dl_quality_var.get())]
            )
            return

        # TV series: pop open an episode selector dialog before downloading
        cur_s = re.search(r"\d+", self.season_entry.get() or "1").group(0)
        cur_e = re.search(r"\d+", self.episode_entry.get() or "1").group(0)

        popup = ctk.CTkToplevel(self)
        popup.title(f"Download Episodes — {base_title}")
        popup.geometry("420x250")
        popup.transient(self)
        popup.grab_set()

        ctk.CTkLabel(
            popup,
            text=f"Choose Episodes for {base_title}",
            font=("Segoe UI", 16, "bold"),
        ).pack(anchor="w", padx=16, pady=(14, 6))

        row1 = ctk.CTkFrame(popup, fg_color="transparent")
        row1.pack(fill="x", padx=16, pady=6)

        ctk.CTkLabel(row1, text="Season:").pack(side="left", padx=(0, 6))
        pop_season = ctk.CTkEntry(row1, width=70)
        pop_season.insert(0, cur_s)
        pop_season.pack(side="left", padx=(0, 16))

        ctk.CTkLabel(row1, text="Episode(s):").pack(side="left", padx=(0, 6))
        pop_ep = ctk.CTkEntry(row1, width=160)
        pop_ep.insert(0, cur_e)
        pop_ep.pack(side="left")

        ctk.CTkLabel(
            popup,
            text="Tip: Enter one number (e.g. 1), comma list (1,2,3), or range (1-5).",
            text_color="#94A3B8",
            font=("Segoe UI", 11),
        ).pack(anchor="w", padx=16, pady=(0, 8))

        row2 = ctk.CTkFrame(popup, fg_color="transparent")
        row2.pack(fill="x", padx=16, pady=6)

        ctk.CTkLabel(row2, text="Quality:").pack(side="left", padx=(0, 8))
        pop_qual = ctk.CTkOptionMenu(
            row2,
            values=["Best (Original)", "720p", "480p"],
            width=160,
        )
        pop_qual.set(self.dl_quality_var.get())
        pop_qual.pack(side="left")

        def confirm_dl():
            s_match = re.search(r"\d+", pop_season.get() or "1")
            s_num = int(s_match.group(0)) if s_match else 1
            max_ep = len(self.episode_map) or 50
            ep_list = self._parse_episode_selection(pop_ep.get(), max_ep=max_ep)
            qual = pop_qual.get()
            popup.destroy()

            jobs = []
            for e_num in ep_list:
                ep_url = srv["tv_url"].format(id=tmdb_id, season=s_num, episode=e_num)
                ep_label = sanitize_filename(f"{base_title} S{s_num:02d}E{e_num:02d}")
                jobs.append((ep_url, srv.get("referer", ""), ep_label, qual))
            self._enqueue_download_jobs(jobs)

        btn_bar = ctk.CTkFrame(popup, fg_color="transparent")
        btn_bar.pack(fill="x", padx=16, pady=(12, 12))

        ctk.CTkButton(
            btn_bar,
            text="Start Download",
            fg_color="#059669",
            hover_color="#047857",
            command=confirm_dl,
        ).pack(side="right", padx=(8, 0))
        ctk.CTkButton(
            btn_bar,
            text="Cancel",
            fg_color="#334155",
            hover_color="#475569",
            command=popup.destroy,
        ).pack(side="right")

    def cancel_download(self):
        self.cancel_dl_event.set()
        proc = self.active_dl_proc
        if proc and proc.poll() is None:
            try:
                proc.terminate()
                proc.wait(timeout=3)
            except Exception:
                try:
                    proc.kill()
                except Exception:
                    pass
        self._set_dl_ui_progress(0.0, "Download cancelled.")

    
    def _download_worker(
        self,
        page_url: str,
        referer: str,
        label: str,
        quality_choice: str,
        status_prefix: str = "",
    ):
        out_mp4 = Path(OFFLINE_DIR / f"{label}.mp4")
        cfg_ff = Path(self.config_data.get("ffmpeg_path", DEFAULT_FFMPEG))
        ffmpeg_bin = str(cfg_ff) if cfg_ff.exists() else (shutil.which("ffmpeg") or "ffmpeg")

        try:
            self.after(
                0,
                lambda: self._set_dl_ui_progress(
                    0.0, f"{status_prefix}Sniffing stream for {label}..."
                ),
            )
            direct_url, headers = sniff_stream_url(page_url, referer)

            if self.cancel_dl_event.is_set():
                return

            ref = headers.get("Referer", referer or "https://vidfast.vc/")
            origin = headers.get("Origin") or "/".join(ref.split("/")[:3])
            ua = (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) "
                "Chrome/131.0.0.0 Safari/537.36"
            )

            self.after(
                0,
                lambda: self._set_dl_ui_progress(
                    0.0, f"{status_prefix}Downloading {label} ({quality_choice})..."
                ),
            )
            raw_headers = f"Referer: {ref}\r\nOrigin: {origin}\r\n"
            common_in = [
                ffmpeg_bin,
                "-y",
                "-loglevel",
                "info",
                "-protocol_whitelist",
                "file,http,https,tcp,tls,crypto",
                "-reconnect",
                "1",
                "-reconnect_streamed",
                "1",
                "-reconnect_delay_max",
                "5",
                "-rw_timeout",
                "10000000",
                "-user_agent",
                ua,
                "-headers",
                raw_headers,
                "-i",
                direct_url,
            ]

            if quality_choice == "720p":
                attempts = [
                    common_in
                    + [
                        "-map",
                        "0:v:0?",
                        "-map",
                        "0:a:0?",
                        "-vf",
                        "scale=-2:720",
                        "-c:v",
                        "libx264",
                        "-preset",
                        "fast",
                        "-crf",
                        "22",
                        "-c:a",
                        "aac",
                        "-b:a",
                        "128k",
                        str(out_mp4),
                    ]
                ]
            elif quality_choice == "480p":
                attempts = [
                    common_in
                    + [
                        "-map",
                        "0:v:0?",
                        "-map",
                        "0:a:0?",
                        "-vf",
                        "scale=-2:480",
                        "-c:v",
                        "libx264",
                        "-preset",
                        "veryfast",
                        "-crf",
                        "24",
                        "-c:a",
                        "aac",
                        "-b:a",
                        "96k",
                        str(out_mp4),
                    ]
                ]
            else:
                attempts = [
                    common_in
                    + [
                        "-map",
                        "0:v:0?",
                        "-map",
                        "0:a:0?",
                        "-c",
                        "copy",
                        "-bsf:a",
                        "aac_adtstoasc",
                        str(out_mp4),
                    ],
                    common_in
                    + [
                        "-map",
                        "0:v:0?",
                        "-map",
                        "0:a:0?",
                        "-c:v",
                        "libx264",
                        "-preset",
                        "fast",
                        "-crf",
                        "20",
                        "-c:a",
                        "aac",
                        "-b:a",
                        "160k",
                        str(out_mp4),
                    ],
                ]

            create_flags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
            tail_lines = []
            success = False

            for idx, cmd in enumerate(attempts):
                if self.cancel_dl_event.is_set():
                    break
                if idx == 1:
                    self.after(
                        0,
                        lambda: self._set_dl_ui_progress(
                            0.0,
                            f"{status_prefix}Stream copy unsupported — encoding {label} to MP4...",
                        ),
                    )
                out_mp4.unlink(missing_ok=True)
                tail_lines = []

                proc = subprocess.Popen(
                    cmd,
                    stderr=subprocess.PIPE,
                    stdout=subprocess.DEVNULL,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    creationflags=create_flags,
                )
                self.active_dl_proc = proc

                duration_sec = 0.0
                for line in proc.stderr:
                    if self.cancel_dl_event.is_set():
                        break
                    clean = line.strip()
                    if clean:
                        tail_lines.append(clean)
                        if len(tail_lines) > 15:
                            tail_lines.pop(0)
                    if "Duration:" in line and duration_sec == 0.0:
                        m = re.search(r"Duration:\s*(\d+):(\d+):(\d+\.\d+)", line)
                        if m:
                            duration_sec = (
                                int(m.group(1)) * 3600
                                + int(m.group(2)) * 60
                                + float(m.group(3))
                            )
                    elif "time=" in line and duration_sec > 0.0:
                        m = re.search(r"time=(\d+):(\d+):(\d+\.\d+)", line)
                        if m:
                            cur = (
                                int(m.group(1)) * 3600
                                + int(m.group(2)) * 60
                                + float(m.group(3))
                            )
                            pct = min(cur / duration_sec, 0.99)
                            self.after(
                                0,
                                lambda p=pct, txt=f"{status_prefix}Downloading {label}: {p*100:.1f}%": self._set_dl_ui_progress(
                                    p, txt
                                ),
                            )

                proc.wait()
                self.active_dl_proc = None

                if self.cancel_dl_event.is_set():
                    out_mp4.unlink(missing_ok=True)
                    self.after(0, lambda: self._set_dl_ui_progress(0.0, "Download cancelled."))
                    return

                if proc.returncode == 0 and out_mp4.exists() and out_mp4.stat().st_size > 0:
                    success = True
                    break

            if not success:
                out_mp4.unlink(missing_ok=True)
                detail = "\n".join(tail_lines[-6:]) if tail_lines else "Unknown FFmpeg error."
                raise RuntimeError(f"FFmpeg failed to save the stream:\n{detail}")

            self.after(
                0,
                lambda: self._set_dl_ui_progress(1.0, f"{status_prefix}Saved: {label}.mp4"),
            )
            self.after(0, self.refresh_offline_list)
        except Exception as exc:
            self.active_dl_proc = None
            if self.cancel_dl_event.is_set():
                out_mp4.unlink(missing_ok=True)
                return
            err = re.sub(r"\x1b\[[0-9;]*m", "", str(exc))
            self.after(
                0,
                lambda: self.progress_text.configure(
                    text="Download failed — try another server"
                ),
            )
            self.after(0, lambda: messagebox.showerror("Download Error", err))

    def refresh_offline_list(self):
        for child in self.offline_scroll.winfo_children():
            child.destroy()

        files = sorted(OFFLINE_DIR.glob("*.mp4"))
        if not files:
            ctk.CTkLabel(self.offline_scroll, text="No offline videos downloaded yet.").pack(pady=20)
            return

        for f in files:
            size_mb = f.stat().st_size / (1024 * 1024)
            row = ctk.CTkFrame(self.offline_scroll)
            row.pack(fill="x", pady=4)

            ctk.CTkLabel(row, text=f"{f.name}  ({size_mb:.1f} MB)").pack(side="left", padx=10, pady=6)
            ctk.CTkButton(
                row,
                text="Delete",
                width=70,
                fg_color="#DC2626",
                hover_color="#B91C1C",
                command=lambda p=f: self._delete_offline(p),
            ).pack(side="right", padx=6)
            ctk.CTkButton(
                row,
                text="Play Offline",
                width=95,
                command=lambda p=f: os.startfile(str(p)),
            ).pack(side="right", padx=6)

    def _delete_offline(self, path: Path):
        path.unlink(missing_ok=True)
        self.refresh_offline_list()


if __name__ == "__main__":
    app = MediaHubApp()
    app.mainloop()