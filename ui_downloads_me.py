import io
import json
import threading
import time
from tkinter import messagebox

import customtkinter as ctk
import requests
from PIL import Image

from config_manager import (
    DEFAULT_FFMPEG,
    DEFAULT_MPV,
    META_DIR,
    OFFLINE_DIR,
    clear_watch_history,
    format_timestamp,
    get_grouped_offline_folders,
    load_user_profile,
    load_watch_history,
    reset_user_profile,
    sanitize_filename,
    save_config,
)
from icon_factory import get_icon
from stream_engine import play_offline_file, resolve_and_play_stream
from ui_browse import retain_image


# ==========================================
# 1. DOWNLOADS PAGE (Title Folders + Dedicated Offline Player View)
# ==========================================
def build_downloads_page(app, parent):
    app.off_poster_ctk_img = None
    app.off_current_folder = None
    app.off_selected_target = None  # (mp4_path, s_num, e_num)
    app.off_ep_buttons = {}

    # View A: Active Downloads + Title Folders List
    app.dl_list_view = ctk.CTkFrame(parent, fg_color="transparent")
    app.dl_list_view.pack(fill="both", expand=True)

    top_bar = ctk.CTkFrame(app.dl_list_view, fg_color="transparent")
    top_bar.pack(fill="x", padx=14, pady=(10, 6))

    ctk.CTkLabel(
        top_bar,
        text="Active Downloads (Up to 2 simultaneous • Auto-Resumable)",
        font=("Segoe UI", 15, "bold"),
        text_color="#F8FAFC",
    ).pack(side="left")

    ctk.CTkButton(
        top_bar,
        text="Refresh",
        image=get_icon("refresh", 16),
        compound="left",
        width=105,
        height=32,
        fg_color="#1E293B",
        hover_color="#334155",
        command=lambda: render_offline_folders(app),
    ).pack(side="right")

    app.dl_cards = {}
    app.active_dl_container = ctk.CTkFrame(app.dl_list_view, fg_color="transparent")
    app.active_dl_container.pack(fill="x", padx=14, pady=(0, 8))

    app.empty_dl_label = ctk.CTkLabel(
        app.active_dl_container,
        text="No active downloads",
        text_color="#64748B",
        font=("Segoe UI", 12),
    )
    app.empty_dl_label.pack(anchor="w", padx=4, pady=2)

    ctk.CTkLabel(
        app.dl_list_view,
        text="Downloaded Title Folders (Click a title to open & play offline)",
        font=("Segoe UI", 15, "bold"),
        text_color="#10B981",
    ).pack(anchor="w", padx=14, pady=(4, 4))

    app.offline_scroll = ctk.CTkScrollableFrame(app.dl_list_view, fg_color="#0B1120")
    app.offline_scroll.pack(fill="both", expand=True, padx=14, pady=(0, 6))

    # View B: Dedicated Offline Title Player View (completely separate from online Browse!)
    app.dl_detail_view = ctk.CTkFrame(parent, fg_color="#0F172A", corner_radius=10)
    _build_offline_detail_view(app, app.dl_detail_view)

    render_offline_folders(app)


def _build_offline_detail_view(app, parent):
    nav_row = ctk.CTkFrame(parent, fg_color="transparent")
    nav_row.pack(fill="x", padx=14, pady=(12, 6))

    ctk.CTkButton(
        nav_row,
        text="Back to Downloads",
        image=get_icon("back", 18),
        compound="left",
        width=165,
        height=34,
        fg_color="#1E293B",
        hover_color="#334155",
        font=("Segoe UI", 13, "bold"),
        command=lambda: show_downloads_list_view(app),
    ).pack(side="left")

    ctk.CTkLabel(
        nav_row,
        text="OFFLINE LIBRARY",
        font=("Segoe UI", 12, "bold"),
        text_color="#10B981",
    ).pack(side="right", padx=6)

    top_info = ctk.CTkFrame(parent, fg_color="transparent")
    top_info.pack(fill="x", padx=16, pady=(6, 10))

    app.off_poster_label = ctk.CTkLabel(
        top_info,
        text="Offline",
        width=150,
        height=215,
        fg_color="#1E293B",
        corner_radius=8,
        font=("Segoe UI", 13, "bold"),
        text_color="#94A3B8",
    )
    app.off_poster_label.pack(side="left", padx=(0, 16))

    meta_col = ctk.CTkFrame(top_info, fg_color="transparent")
    meta_col.pack(side="left", fill="both", expand=True)

    app.off_detail_title = ctk.CTkLabel(
        meta_col,
        text="Offline Title",
        font=("Segoe UI", 22, "bold"),
        anchor="w",
        wraplength=560,
        justify="left",
    )
    app.off_detail_title.pack(fill="x", pady=(0, 4))

    app.off_detail_meta = ctk.CTkLabel(
        meta_col,
        text="",
        text_color="#10B981",
        anchor="w",
        font=("Segoe UI", 13, "bold"),
    )
    app.off_detail_meta.pack(fill="x", pady=(0, 8))

    app.off_detail_overview = ctk.CTkLabel(
        meta_col,
        text="",
        text_color="#CBD5E1",
        anchor="nw",
        justify="left",
        wraplength=560,
    )
    app.off_detail_overview.pack(fill="both", expand=True)

    # Big Offline Play / Resume Action Bar
    action_row = ctk.CTkFrame(parent, fg_color="transparent")
    action_row.pack(fill="x", padx=16, pady=(4, 10))

    app.off_play_btn = ctk.CTkButton(
        action_row,
        text="Play Offline",
        image=get_icon("play", 18),
        compound="left",
        height=46,
        font=("Segoe UI", 15, "bold"),
        fg_color="#10B981",
        hover_color="#059669",
        text_color="#052E16",
        command=lambda: _on_play_offline_clicked(app, resume=False),
    )
    app.off_play_btn.pack(side="left", fill="x", expand=True, padx=(0, 8))

    app.off_resume_btn = ctk.CTkButton(
        action_row,
        text="Resume",
        height=46,
        width=185,
        font=("Segoe UI", 14, "bold"),
        fg_color="#0D9488",
        hover_color="#0F766E",
        command=lambda: _on_play_offline_clicked(app, resume=True),
    )

    # Downloaded Episodes Card (created BEFORE adding its label)
    app.off_ep_card = ctk.CTkFrame(parent, fg_color="#1E293B", corner_radius=8)

    ctk.CTkLabel(
        app.off_ep_card,
        text="Downloaded Episodes (Loads full show playlist into mpv — use >>| / |<< to skip):",
        font=("Segoe UI", 13, "bold"),
        text_color="#F8FAFC",
    ).pack(anchor="w", padx=12, pady=(10, 6))

    app.off_ep_scroll = ctk.CTkScrollableFrame(app.off_ep_card, height=130, fg_color="#0F172A")
    app.off_ep_scroll.pack(fill="both", expand=True, padx=12, pady=(0, 12))


def show_downloads_list_view(app):
    app.dl_detail_view.pack_forget()
    app.dl_list_view.pack(fill="both", expand=True, padx=12, pady=(0, 4))
    render_offline_folders(app)


def open_offline_detail_view(app, folder_grp: dict):
    app.off_current_folder = folder_grp
    title = folder_grp["folder_title"]
    mtype = folder_grp["media_type"]
    meta = folder_grp.get("meta") or {}
    total_mb = folder_grp["total_mb"]

    # Hide or show episode selector immediately
    if mtype == "tv":
        app.off_ep_card.pack(fill="both", expand=True, padx=16, pady=(0, 12))
    else:
        app.off_ep_card.pack_forget()

    app.dl_list_view.pack_forget()
    app.dl_detail_view.pack(fill="both", expand=True, padx=12, pady=(4, 4))

    app.off_detail_title.configure(text=title)
    if mtype == "tv":
        ep_count = len(folder_grp["episodes"])
        app.off_detail_meta.configure(
            text=f"OFFLINE TV SERIES  •  {ep_count} Episode(s) Downloaded  •  {total_mb:.1f} MB"
        )
    else:
        app.off_detail_meta.configure(text=f"OFFLINE MOVIE  •  {total_mb:.1f} MB")

    app.off_detail_overview.configure(
        text=meta.get("overview")
        or "Saved locally in your offline library. Ready to play without internet."
    )

    # Detach old poster safely
    retain_image(app, app.off_poster_ctk_img)
    app.off_poster_ctk_img = None
    try:
        app.off_poster_label._image = None
        app.off_poster_label._label.configure(image="")
    except Exception:
        pass

    poster_path = meta.get("poster_path", "")
    if poster_path:
        app.off_poster_label.configure(text="Loading...")
        threading.Thread(
            target=_load_offline_poster_worker, args=(app, poster_path, title), daemon=True
        ).start()
    else:
        app.off_poster_label.configure(text="Offline\nTitle")

    # Configure Play target & Episode pills
    for child in app.off_ep_scroll.winfo_children():
        child.destroy()
    app.off_ep_buttons.clear()

    if mtype == "movie":
        mp4_path = folder_grp["files"][0]
        app.off_selected_target = (mp4_path, 1, 1)
        app.off_play_btn.configure(text="Play Offline Movie")
    else:
        sorted_eps = sorted(folder_grp["episodes"].items())  # [((s, e), Path), ...]
        if sorted_eps:
            first_s, first_e = sorted_eps[0][0]
            first_path = sorted_eps[0][1]
            app.off_selected_target = (first_path, first_s, first_e)
            app.off_play_btn.configure(text=f"Play S{first_s:02d}E{first_e:02d}")

        cols = 6
        for idx, ((s_num, e_num), mp4_path) in enumerate(sorted_eps):
            r, c = divmod(idx, cols)
            size_mb = mp4_path.stat().st_size / (1024 * 1024)
            btn = ctk.CTkButton(
                app.off_ep_scroll,
                text=f"S{s_num:02d}E{e_num:02d}\n({size_mb:.0f} MB)",
                width=110,
                height=44,
                fg_color="#1E293B",
                hover_color="#2563EB",
                font=("Segoe UI", 12, "bold"),
                command=lambda p=mp4_path, s=s_num, e=e_num: _select_offline_ep(app, p, s, e),
            )
            btn.grid(row=r, column=c, padx=5, pady=5)
            app.off_ep_buttons[(s_num, e_num)] = btn

        if sorted_eps:
            _highlight_offline_ep(app, sorted_eps[0][0])

    # Check Watch History for Resume button
    hist = load_watch_history()
    tmdb_id = meta.get("id", 0)
    hist_key = f"{mtype}_{tmdb_id}" if tmdb_id else f"{mtype}_{sanitize_filename(title)}"
    match = next(
        (h for h in hist if h.get("key") == hist_key and h.get("position_sec", 0) > 10), None
    )
    if match:
        ts = format_timestamp(match["position_sec"])
        lbl = (
            f"Resume S{match['season']:02d}E{match['episode']:02d} ({ts})"
            if mtype == "tv"
            else f"Resume ({ts})"
        )
        app.off_resume_btn.configure(text=lbl)
        app.off_resume_btn.pack(side="right", padx=(8, 0))
        app._off_resume_entry = match
    else:
        app.off_resume_btn.pack_forget()
        app._off_resume_entry = None


def _select_offline_ep(app, mp4_path, s_num: int, e_num: int):
    app.off_selected_target = (mp4_path, s_num, e_num)
    app.off_play_btn.configure(text=f"Play S{s_num:02d}E{e_num:02d}")
    _highlight_offline_ep(app, (s_num, e_num))


def _highlight_offline_ep(app, active_key: tuple[int, int]):
    for key, btn in app.off_ep_buttons.items():
        if key == active_key:
            btn.configure(fg_color="#2563EB")
        else:
            btn.configure(fg_color="#1E293B")


def _on_play_offline_clicked(app, resume: bool = False):
    grp = app.off_current_folder
    if not grp:
        return
    title = grp["folder_title"]
    mtype = grp["media_type"]
    meta = grp.get("meta") or {}
    item = {
        "id": meta.get("id", 0),
        "media_type": mtype,
        "title": title,
        "name": title,
        "poster_path": meta.get("poster_path", ""),
        "genre_ids": meta.get("genre_ids", []),
    }

    if resume and getattr(app, "_off_resume_entry", None):
        entry = app._off_resume_entry
        start_sec = float(entry.get("position_sec", 0.0))
        if mtype == "tv":
            s_num = int(entry.get("season", 1))
            e_num = int(entry.get("episode", 1))
            mp4_path = grp["episodes"].get((s_num, e_num))
            if mp4_path and mp4_path.exists():
                play_offline_file(app, mp4_path, item, title, s_num, e_num, start_sec)
                return
        else:
            mp4_path = grp["files"][0]
            play_offline_file(app, mp4_path, item, title, start_sec=start_sec)
            return

    if not app.off_selected_target:
        return
    mp4_path, s_num, e_num = app.off_selected_target
    play_offline_file(app, mp4_path, item, title, s_num=s_num, e_num=e_num, start_sec=0.0)


def _load_offline_poster_worker(app, poster_path: str, expected_title: str):
    try:
        r = requests.get(f"https://image.tmdb.org/t/p/w342{poster_path}", timeout=10)
        r.raise_for_status()
        pil_img = Image.open(io.BytesIO(r.content))
        ctk_img = ctk.CTkImage(light_image=pil_img, dark_image=pil_img, size=(150, 215))
        app.after(0, lambda: _set_offline_poster(app, ctk_img, expected_title))
    except Exception:
        pass


def _set_offline_poster(app, img, expected_title: str):
    if not app.off_current_folder or app.off_current_folder.get("folder_title") != expected_title:
        retain_image(app, img)
        return
    retain_image(app, app.off_poster_ctk_img)
    app.off_poster_ctk_img = img
    try:
        app.off_poster_label.configure(image=img, text="")
    except Exception:
        pass


def create_download_card(app, task_id: str, label: str, quality: str):
    app.empty_dl_label.pack_forget()

    card = ctk.CTkFrame(app.active_dl_container, fg_color="#1E293B", corner_radius=8)
    card.pack(fill="x", pady=4)

    header = ctk.CTkFrame(card, fg_color="transparent")
    header.pack(fill="x", padx=12, pady=(8, 4))

    status_lbl = ctk.CTkLabel(
        header,
        text=f"Queued: {label} ({quality})...",
        text_color="#E2E8F0",
        font=("Segoe UI", 13, "bold"),
    )
    status_lbl.pack(side="left")

    cancel_btn = ctk.CTkButton(
        header,
        text="✕ Cancel",
        width=85,
        height=26,
        fg_color="#DC2626",
        hover_color="#B91C1C",
        command=lambda tid=task_id: app.downloader.cancel_task(tid),
    )
    cancel_btn.pack(side="right")

    retry_btn = ctk.CTkButton(
        header,
        text="↻ Retry",
        width=80,
        height=26,
        fg_color="#2563EB",
        hover_color="#1D4ED8",
        command=lambda tid=task_id: app.downloader.retry_task(tid),
    )

    bar = ctk.CTkProgressBar(card, height=12)
    bar.pack(fill="x", padx=12, pady=(0, 10))
    bar.set(0)

    app.dl_cards[task_id] = {
        "card": card,
        "status": status_lbl,
        "bar": bar,
        "cancel": cancel_btn,
        "retry": retry_btn,
    }


def update_download_card(app, task_id: str, pct: float, text: str):
    entry = app.dl_cards.get(task_id)
    if not entry:
        return
    if pct < 0:
        entry["bar"].set(0.0)
        entry["status"].configure(text=text, text_color="#FCA5A5")
        entry["cancel"].configure(
            text="✕ Dismiss", fg_color="#475569", hover_color="#64748B"
        )
        entry["retry"].pack(side="right", padx=(0, 6))
    else:
        entry["bar"].set(max(0.0, min(1.0, pct)))
        entry["status"].configure(text=text, text_color="#E2E8F0")


def remove_download_card(app, task_id: str):
    entry = app.dl_cards.pop(task_id, None)
    if entry:
        entry["card"].destroy()
    if not app.dl_cards:
        app.empty_dl_label.pack(anchor="w", padx=4, pady=2)


def render_offline_folders(app):
    for child in app.offline_scroll.winfo_children():
        child.destroy()

    folders = get_grouped_offline_folders()
    if not folders:
        ctk.CTkLabel(
            app.offline_scroll,
            text="No downloaded movies or shows yet.",
            text_color="#94A3B8",
        ).pack(pady=30)
        return

    for grp in folders:
        title = grp["folder_title"]
        is_tv = grp["media_type"] == "tv"
        count = len(grp["files"])
        total_mb = grp["total_mb"]

        row = ctk.CTkFrame(app.offline_scroll, fg_color="#1E293B", corner_radius=10)
        row.pack(fill="x", pady=5, padx=4)

        icon_lbl = ctk.CTkLabel(
            row,
            text="",
            image=get_icon("folder", 28),
            width=46,
            height=46,
            fg_color="#0F172A",
            corner_radius=8,
        )
        icon_lbl.pack(side="left", padx=(10, 12), pady=10)

        info_col = ctk.CTkFrame(row, fg_color="transparent")
        info_col.pack(side="left", fill="both", expand=True, pady=8)

        title_lbl = ctk.CTkLabel(
            info_col,
            text=title,
            font=("Segoe UI", 15, "bold"),
            text_color="#F8FAFC",
            anchor="w",
        )
        title_lbl.pack(fill="x")

        sub_txt = (
            f"TV Folder • {count} episode(s) downloaded • {total_mb:.1f} MB"
            if is_tv
            else f"Movie • {total_mb:.1f} MB"
        )
        sub_lbl = ctk.CTkLabel(
            info_col,
            text=sub_txt,
            font=("Segoe UI", 12),
            text_color="#94A3B8",
            anchor="w",
        )
        sub_lbl.pack(fill="x")

        ctk.CTkButton(
            row,
            text="Delete",
            width=75,
            height=32,
            fg_color="#DC2626",
            hover_color="#B91C1C",
            command=lambda g=grp: _delete_folder_group(app, g),
        ).pack(side="right", padx=(6, 12))

        open_btn = ctk.CTkButton(
            row,
            text="Open Episodes" if is_tv else "Open Movie",
            width=125,
            height=32,
            fg_color="#10B981",
            hover_color="#059669",
            text_color="#052E16",
            font=("Segoe UI", 12, "bold"),
            command=lambda g=grp: app.open_offline_folder(g),
        )
        open_btn.pack(side="right", padx=6)

        for w in (row, icon_lbl, title_lbl, sub_lbl):
            w.bind("<Button-1>", lambda _, g=grp: app.open_offline_folder(g))


def _delete_folder_group(app, grp: dict):
    for f in grp["files"]:
        f.unlink(missing_ok=True)
    meta_file = META_DIR / f"{sanitize_filename(grp['folder_title'])}.json"
    meta_file.unlink(missing_ok=True)
    render_offline_folders(app)


# ==========================================
# 2. ME / ACCOUNT PAGE (History, Taste, Settings)
# ==========================================
def build_me_page(app, parent):
    app.me_submode = "history"
    app.history_filter = "all"

    header = ctk.CTkFrame(parent, fg_color="#0F172A", corner_radius=10)
    header.pack(fill="x", padx=14, pady=(10, 6))

    ctk.CTkLabel(
        header,
        text="My Account & Activity",
        font=("Segoe UI", 18, "bold"),
        text_color="#F8FAFC",
    ).pack(side="left", padx=14, pady=10)

    app.me_sub_btns = {}
    for key, lbl, ico in [
        ("settings", "Settings", "settings"),
        ("taste", "My Vibes & Taste", "categories"),
        ("history", "Watch History", "history"),
    ]:
        btn = ctk.CTkButton(
            header,
            text=lbl,
            image=get_icon(ico, 16),
            compound="left",
            width=140,
            height=32,
            command=lambda k=key: switch_me_subpage(app, k),
        )
        btn.pack(side="right", padx=6, pady=8)
        app.me_sub_btns[key] = btn

    app.me_body = ctk.CTkFrame(parent, fg_color="transparent")
    app.me_body.pack(fill="both", expand=True, padx=14, pady=(0, 6))

    app.history_frame = ctk.CTkFrame(app.me_body, fg_color="transparent")
    app.taste_frame = ctk.CTkFrame(app.me_body, fg_color="#0F172A", corner_radius=10)
    app.settings_frame = ctk.CTkFrame(app.me_body, fg_color="transparent")

    _build_history_subpage(app, app.history_frame)
    _build_taste_subpage(app, app.taste_frame)
    _build_settings_subpage(app, app.settings_frame)

    switch_me_subpage(app, "history")


def switch_me_subpage(app, submode: str):
    app.me_submode = submode
    for k, btn in app.me_sub_btns.items():
        if k == submode:
            btn.configure(fg_color="#10B981", hover_color="#059669", text_color="#052E16")
        else:
            btn.configure(fg_color="#1E293B", hover_color="#334155", text_color="#E2E8F0")

    app.history_frame.pack_forget()
    app.taste_frame.pack_forget()
    app.settings_frame.pack_forget()

    if submode == "history":
        app.history_frame.pack(fill="both", expand=True)
        render_watch_history(app)
    elif submode == "taste":
        app.taste_frame.pack(fill="both", expand=True)
        render_taste_profile(app)
    else:
        app.settings_frame.pack(fill="both", expand=True)


def _build_history_subpage(app, parent):
    filter_row = ctk.CTkFrame(parent, fg_color="transparent")
    filter_row.pack(fill="x", pady=(2, 6))

    app.hist_filter_btns = {}
    for key, lbl in [("all", "All"), ("tv", "TV Series"), ("movie", "Movies")]:
        b = ctk.CTkButton(
            filter_row,
            text=lbl,
            width=95,
            height=30,
            corner_radius=15,
            command=lambda k=key: _set_history_filter(app, k),
        )
        b.pack(side="left", padx=(0, 8))
        app.hist_filter_btns[key] = b

    ctk.CTkButton(
        filter_row,
        text="Clear History",
        width=110,
        height=30,
        fg_color="#1E293B",
        hover_color="#DC2626",
        command=lambda: _clear_all_history(app),
    ).pack(side="right")

    app.history_scroll = ctk.CTkScrollableFrame(parent, fg_color="#0B1120")
    app.history_scroll.pack(fill="both", expand=True)


def _set_history_filter(app, fkey: str):
    app.history_filter = fkey
    render_watch_history(app)


def _clear_all_history(app):
    clear_watch_history()
    render_watch_history(app)


def render_watch_history(app):
    for k, btn in app.hist_filter_btns.items():
        if k == app.history_filter:
            btn.configure(fg_color="#2563EB", text_color="#FFFFFF")
        else:
            btn.configure(fg_color="#1E293B", text_color="#CBD5E1")

    for child in app.history_scroll.winfo_children():
        child.destroy()

    raw = load_watch_history()
    if app.history_filter != "all":
        raw = [x for x in raw if x.get("media_type") == app.history_filter]

    if not raw:
        ctk.CTkLabel(
            app.history_scroll,
            text="No watch history yet. Stream or play any movie/episode to track your exact stop time.",
            text_color="#94A3B8",
        ).pack(pady=35)
        return

    now = time.time()
    groups = {"Today": [], "This Week": [], "Earlier": []}
    for entry in raw:
        age = now - float(entry.get("updated_at", now))
        if age <= 86400:
            groups["Today"].append(entry)
        elif age <= 86400 * 7:
            groups["This Week"].append(entry)
        else:
            groups["Earlier"].append(entry)

    for bucket, entries in groups.items():
        if not entries:
            continue
        ctk.CTkLabel(
            app.history_scroll,
            text=bucket,
            font=("Segoe UI", 14, "bold"),
            text_color="#94A3B8",
        ).pack(anchor="w", padx=8, pady=(10, 4))

        for entry in entries:
            _render_history_row(app, entry)


def _render_history_row(app, entry: dict):
    card = ctk.CTkFrame(app.history_scroll, fg_color="#1E293B", corner_radius=10)
    card.pack(fill="x", padx=6, pady=5)

    thumb = ctk.CTkLabel(
        card,
        text=format_timestamp(entry.get("position_sec", 0)),
        width=120,
        height=72,
        fg_color="#0F172A",
        corner_radius=8,
        font=("Segoe UI", 12, "bold"),
        text_color="#10B981",
    )
    thumb.pack(side="left", padx=10, pady=8)

    poster_path = entry.get("poster_path")
    if poster_path:
        threading.Thread(
            target=_load_history_thumb, args=(app, poster_path, thumb), daemon=True
        ).start()

    info = ctk.CTkFrame(card, fg_color="transparent")
    info.pack(side="left", fill="both", expand=True, pady=8)

    title = entry.get("title", "Untitled")
    mtype = entry.get("media_type", "movie")
    pos_str = format_timestamp(entry.get("position_sec", 0))
    dur_sec = float(entry.get("duration_sec", 0))
    dur_str = f" / {format_timestamp(dur_sec)}" if dur_sec > 0 else ""
    pct = int(entry.get("percent", 0))

    ctk.CTkLabel(
        info,
        text=title,
        font=("Segoe UI", 15, "bold"),
        text_color="#F8FAFC",
        anchor="w",
    ).pack(fill="x")

    if mtype == "tv":
        sub = f"Season {entry.get('season', 1)}, episode {entry.get('episode', 1)}  •  Stopped at {pos_str}{dur_str}  •  Watched {pct}%"
    else:
        sub = f"Movie  •  Stopped at {pos_str}{dur_str}  •  Watched {pct}%"

    ctk.CTkLabel(
        info,
        text=sub,
        font=("Segoe UI", 12),
        text_color="#94A3B8",
        anchor="w",
    ).pack(fill="x", pady=(2, 4))

    pbar = ctk.CTkProgressBar(info, height=6, progress_color="#10B981")
    pbar.pack(fill="x", padx=(0, 14))
    pbar.set(max(0.0, min(1.0, pct / 100.0)))

    ctk.CTkButton(
        card,
        text=f"Resume ({pos_str})",
        image=get_icon("play", 15),
        compound="left",
        width=135,
        height=34,
        fg_color="#10B981",
        hover_color="#059669",
        text_color="#052E16",
        font=("Segoe UI", 12, "bold"),
        command=lambda e=entry: _resume_from_history(app, e),
    ).pack(side="right", padx=12)


def _load_history_thumb(app, poster_path: str, label_widget):
    try:
        r = requests.get(f"https://image.tmdb.org/t/p/w185{poster_path}", timeout=10)
        r.raise_for_status()
        pil_img = Image.open(io.BytesIO(r.content))
        ctk_img = ctk.CTkImage(light_image=pil_img, dark_image=pil_img, size=(54, 72))
        retain_image(app, ctk_img)
        app.after(0, lambda: _safe_hist_img(label_widget, ctk_img))
    except Exception:
        pass


def _safe_hist_img(widget, img):
    try:
        if widget.winfo_exists():
            widget.configure(image=img, compound="left")
    except Exception:
        pass


def _resume_from_history(app, entry: dict):
    item = {
        "id": entry.get("tmdb_id", 0),
        "media_type": entry.get("media_type", "movie"),
        "title": entry.get("title", "Video"),
        "name": entry.get("title", "Video"),
        "poster_path": entry.get("poster_path", ""),
    }
    app.selected_item = item
    start_sec = float(entry.get("position_sec", 0.0))
    base_title = item["title"]
    safe_base = sanitize_filename(base_title)

    if item["media_type"] == "tv":
        s_num = int(entry.get("season", 1))
        e_num = int(entry.get("episode", 1))
        offline_mp4 = OFFLINE_DIR / f"{safe_base} S{s_num:02d}E{e_num:02d}.mp4"
        if offline_mp4.exists():
            play_offline_file(app, offline_mp4, item, base_title, s_num, e_num, start_sec)
            return
        srv_name = app.server_var.get()
        srv = next((s for s in app.config_data.get("servers", []) if s.get("name") == srv_name), None)
        if srv and item["id"]:
            url = srv["tv_url"].format(id=item["id"], season=s_num, episode=e_num)
            label = sanitize_filename(f"{base_title} S{s_num:02d}E{e_num:02d}")
            active_ref = (
                app.referer_var.get().strip()
                if hasattr(app, "referer_var") and app.referer_var.get().strip()
                else srv.get("referer", "")
            )
            threading.Thread(
                target=resolve_and_play_stream,
                args=(app, url, active_ref, label, start_sec),
                daemon=True,
            ).start()
    else:
        offline_mp4 = OFFLINE_DIR / f"{safe_base}.mp4"
        if offline_mp4.exists():
            play_offline_file(app, offline_mp4, item, base_title, start_sec=start_sec)
            return
        srv_name = app.server_var.get()
        srv = next((s for s in app.config_data.get("servers", []) if s.get("name") == srv_name), None)
        if srv and item["id"]:
            url = srv["movie_url"].format(id=item["id"])
            active_ref = (
                app.referer_var.get().strip()
                if hasattr(app, "referer_var") and app.referer_var.get().strip()
                else srv.get("referer", "")
            )
            threading.Thread(
                target=resolve_and_play_stream,
                args=(app, url, active_ref, safe_base, start_sec),
                daemon=True,
            ).start()


def _build_taste_subpage(app, parent):
    app.taste_container = ctk.CTkScrollableFrame(parent, fg_color="transparent")
    app.taste_container.pack(fill="both", expand=True, padx=12, pady=12)


def render_taste_profile(app):
    for child in app.taste_container.winfo_children():
        child.destroy()

    ctk.CTkLabel(
        app.taste_container,
        text="What MediaHub Knows You Like",
        font=("Segoe UI", 17, "bold"),
        text_color="#10B981",
    ).pack(anchor="w", pady=(4, 4))

    ctk.CTkLabel(
        app.taste_container,
        text="Every show or movie you stream past 25% or download increases your affinity for its genres and tunes 'Picked For You' on the Home screen.",
        font=("Segoe UI", 12),
        text_color="#94A3B8",
        wraplength=760,
        justify="left",
    ).pack(anchor="w", pady=(0, 12))

    prof = load_user_profile()
    scores = prof.get("genre_scores", {})
    if not scores:
        ctk.CTkLabel(
            app.taste_container,
            text="No taste signals recorded yet — watch or download a few titles first!",
            text_color="#CBD5E1",
        ).pack(pady=20)
        return

    id_to_name = {
        "28": "Action",
        "12": "Adventure",
        "16": "Animation",
        "35": "Comedy",
        "80": "Crime",
        "99": "Documentary",
        "18": "Drama",
        "10751": "Family",
        "14": "Fantasy",
        "36": "History",
        "27": "Horror",
        "10402": "Music",
        "9648": "Mystery",
        "10749": "Romance",
        "878": "Sci-Fi",
        "53": "Thriller",
        "10759": "Action & Adventure",
        "10765": "Sci-Fi & Fantasy",
    }

    ranked = sorted(scores.items(), key=lambda kv: kv[1], reverse=True)
    max_score = ranked[0][1] or 1.0

    for gid, val in ranked[:8]:
        gname = id_to_name.get(str(gid), f"Genre #{gid}")
        row = ctk.CTkFrame(app.taste_container, fg_color="#1E293B", corner_radius=8)
        row.pack(fill="x", pady=4)
        ctk.CTkLabel(row, text=gname, width=180, anchor="w", font=("Segoe UI", 13, "bold")).pack(
            side="left", padx=12, pady=8
        )
        bar = ctk.CTkProgressBar(row, height=10, progress_color="#10B981")
        bar.pack(side="left", fill="x", expand=True, padx=10)
        bar.set(min(1.0, val / max_score))
        ctk.CTkLabel(row, text=f"{val:.1f} pts", width=70, text_color="#94A3B8").pack(
            side="right", padx=12
        )

    ctk.CTkButton(
        app.taste_container,
        text="Reset Taste Profile",
        width=160,
        fg_color="#DC2626",
        hover_color="#B91C1C",
        command=lambda: (reset_user_profile(), render_taste_profile(app)),
    ).pack(anchor="w", pady=14)


def _build_settings_subpage(app, parent):
    settings_scroll = ctk.CTkScrollableFrame(
        parent, label_text="Application & Stream Settings (servers.json)"
    )
    settings_scroll.pack(fill="both", expand=True)

    ctk.CTkLabel(settings_scroll, text="TMDB API Key:").pack(anchor="w", padx=10, pady=(8, 2))
    app.cfg_tmdb_entry = ctk.CTkEntry(settings_scroll, width=520)
    app.cfg_tmdb_entry.pack(anchor="w", padx=10, pady=(0, 8))

    ctk.CTkLabel(settings_scroll, text="mpv.exe Path:").pack(anchor="w", padx=10, pady=(4, 2))
    app.cfg_mpv_entry = ctk.CTkEntry(settings_scroll, width=680)
    app.cfg_mpv_entry.pack(anchor="w", padx=10, pady=(0, 8))

    ctk.CTkLabel(settings_scroll, text="ffmpeg.exe Path:").pack(anchor="w", padx=10, pady=(4, 2))
    app.cfg_ffmpeg_entry = ctk.CTkEntry(settings_scroll, width=680)
    app.cfg_ffmpeg_entry.pack(anchor="w", padx=10, pady=(0, 8))

    ctk.CTkLabel(
        settings_scroll,
        text="Servers JSON Array (edit domains, URLs, or referers directly without rebuilding EXE):",
    ).pack(anchor="w", padx=10, pady=(6, 2))
    app.cfg_servers_box = ctk.CTkTextbox(settings_scroll, height=200, width=780)
    app.cfg_servers_box.pack(anchor="w", padx=10, pady=(0, 10))

    ctk.CTkButton(
        settings_scroll,
        text="Save Settings",
        height=38,
        width=160,
        fg_color="#2563EB",
        hover_color="#1D4ED8",
        command=lambda: _save_settings_from_ui(app),
    ).pack(anchor="w", padx=10, pady=(4, 14))


def load_settings_into_ui(app):
    app.cfg_tmdb_entry.delete(0, "end")
    app.cfg_tmdb_entry.insert(0, app.config_data.get("tmdb_api_key", ""))

    app.cfg_mpv_entry.delete(0, "end")
    app.cfg_mpv_entry.insert(0, app.config_data.get("mpv_path", DEFAULT_MPV))

    app.cfg_ffmpeg_entry.delete(0, "end")
    app.cfg_ffmpeg_entry.insert(0, app.config_data.get("ffmpeg_path", DEFAULT_FFMPEG))

    app.cfg_servers_box.delete("1.0", "end")
    app.cfg_servers_box.insert("1.0", json.dumps(app.config_data.get("servers", []), indent=2))


def _save_settings_from_ui(app):
    try:
        servers_parsed = json.loads(app.cfg_servers_box.get("1.0", "end").strip())
        if not isinstance(servers_parsed, list):
            raise ValueError("Servers must be a JSON list [...]")
        app.config_data["tmdb_api_key"] = app.cfg_tmdb_entry.get().strip()
        app.config_data["mpv_path"] = app.cfg_mpv_entry.get().strip() or DEFAULT_MPV
        app.config_data["ffmpeg_path"] = app.cfg_ffmpeg_entry.get().strip() or DEFAULT_FFMPEG
        app.config_data["servers"] = servers_parsed
        save_config(app.config_data)

        names = [s.get("name", f"Server {i+1}") for i, s in enumerate(servers_parsed)]
        app.server_menu.configure(values=names or ["Server 1"])
        if names and app.server_var.get() not in names:
            app.server_var.set(names[0])

        cur_srv = next(
            (s for s in servers_parsed if s.get("name") == app.server_var.get()), None
        )
        if cur_srv and hasattr(app, "referer_var"):
            app.referer_var.set(cur_srv.get("referer", ""))

        messagebox.showinfo("Settings Saved", "Updated servers.json successfully.")
    except Exception as exc:
        messagebox.showerror("Invalid Settings", f"Could not save settings:\n{exc}")