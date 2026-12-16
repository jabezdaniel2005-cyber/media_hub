import io
import re
import threading
import customtkinter as ctk
import requests
from PIL import Image

from config_manager import (
    GENRE_OPTIONS,
    VIBE_OPTIONS,
    format_timestamp,
    load_user_profile,
    load_watch_history,
    sanitize_filename,
)
from download_manager import parse_episode_selection
from icon_factory import get_icon
from stream_engine import resolve_and_play_stream


def build_browse_tab(app, parent):
    app.poster_thumb_cache = {}
    app._retained_images = []
    app.browse_mode = "trends"  # "trends" | "movies" | "tv" | "search"
    app.browse_page = 1
    app.browse_items = []
    app.picked_items = []

    # 1. Top Search & Categories Bar
    top_bar = ctk.CTkFrame(parent, fg_color="#0F172A", corner_radius=10)
    top_bar.pack(fill="x", padx=12, pady=(10, 6))

    app.search_entry = ctk.CTkEntry(
        top_bar,
        placeholder_text="Search movies or TV series on TMDB...",
        height=36,
    )
    app.search_entry.pack(side="left", fill="x", expand=True, padx=(10, 6), pady=8)
    app.search_entry.bind("<Return>", lambda _: search_tmdb(app))

    ctk.CTkButton(
        top_bar,
        text="Search",
        image=get_icon("search", 18),
        compound="left",
        width=105,
        height=36,
        fg_color="#2563EB",
        hover_color="#1D4ED8",
        command=lambda: search_tmdb(app),
    ).pack(side="left", padx=4)

    app.cat_toggle_btn = ctk.CTkButton(
        top_bar,
        text="Categories & Vibes",
        image=get_icon("categories", 18),
        compound="left",
        width=165,
        height=36,
        fg_color="#1E293B",
        hover_color="#334155",
        command=lambda: _toggle_categories_bar(app),
    ).pack(side="left", padx=(4, 10))

    # 2. Sub-Tabs: TRENDS | MOVIES | TV
    sub_bar = ctk.CTkFrame(parent, fg_color="transparent")
    sub_bar.pack(fill="x", padx=14, pady=(2, 6))

    app.subtab_buttons = {}
    for key, label in [("trends", "Trends"), ("movies", "Movies"), ("tv", "TV")]:
        btn = ctk.CTkButton(
            sub_bar,
            text=label,
            width=95,
            height=30,
            corner_radius=15,
            font=("Segoe UI", 13, "bold"),
            command=lambda k=key: switch_browse_mode(app, k),
        )
        btn.pack(side="left", padx=(0, 8))
        app.subtab_buttons[key] = btn

    app.status_label = ctk.CTkLabel(
        sub_bar, text="Ready", text_color="#94A3B8", font=("Segoe UI", 12)
    )
    app.status_label.pack(side="right", padx=6)

    # 3. Expandable Categories & Vibes Filter Panel
    app.cat_panel = ctk.CTkFrame(parent, fg_color="#1E293B", corner_radius=8)
    app.cat_panel_visible = True
    app.cat_panel.pack(fill="x", padx=12, pady=(0, 6))

    cat_row1 = ctk.CTkFrame(app.cat_panel, fg_color="transparent")
    cat_row1.pack(fill="x", padx=10, pady=(8, 4))
    ctk.CTkLabel(
        cat_row1, text="Genre:", font=("Segoe UI", 12, "bold"), text_color="#94A3B8"
    ).pack(side="left", padx=(0, 8))
    app.genre_var = ctk.StringVar(value="All Genres")
    app.genre_menu = ctk.CTkOptionMenu(
        cat_row1,
        variable=app.genre_var,
        values=list(GENRE_OPTIONS.keys()),
        width=185,
        command=lambda _: _on_filter_changed(app),
    )
    app.genre_menu.pack(side="left", padx=(0, 16))

    ctk.CTkLabel(
        cat_row1, text="Vibe:", font=("Segoe UI", 12, "bold"), text_color="#94A3B8"
    ).pack(side="left", padx=(0, 8))
    app.vibe_var = ctk.StringVar(value="Any Vibe")
    app.vibe_menu = ctk.CTkOptionMenu(
        cat_row1,
        variable=app.vibe_var,
        values=list(VIBE_OPTIONS.keys()),
        width=225,
        command=lambda _: _on_filter_changed(app),
    )
    app.vibe_menu.pack(side="left")

    # 4. Main Content Container (swaps between Poster Grid and Online Title Detail View)
    app.browse_content_area = ctk.CTkFrame(parent, fg_color="transparent")
    app.browse_content_area.pack(fill="both", expand=True, padx=12, pady=(0, 4))

    app.grid_scroll = ctk.CTkScrollableFrame(app.browse_content_area, fg_color="#0B1120")
    app.grid_scroll.pack(fill="both", expand=True)

    app.detail_frame = ctk.CTkFrame(app.browse_content_area, fg_color="#0F172A", corner_radius=10)
    _build_detail_view(app, app.detail_frame)

    _update_subtab_styles(app)


def retain_image(app, old_img):
    if old_img is not None:
        app._retained_images.append(old_img)
        if len(app._retained_images) > 12:
            app._retained_images = app._retained_images[-12:]


def _toggle_categories_bar(app):
    if app.cat_panel_visible:
        app.cat_panel.pack_forget()
        app.cat_panel_visible = False
    else:
        app.cat_panel.pack(fill="x", padx=12, pady=(0, 6), before=app.browse_content_area)
        app.cat_panel_visible = True


def _update_subtab_styles(app):
    for key, btn in app.subtab_buttons.items():
        if key == app.browse_mode:
            btn.configure(fg_color="#10B981", hover_color="#059669", text_color="#052E16")
        else:
            btn.configure(fg_color="#1E293B", hover_color="#334155", text_color="#E2E8F0")


def _on_filter_changed(app):
    if app.browse_mode == "trends":
        switch_browse_mode(app, "movies")
    else:
        switch_browse_mode(app, app.browse_mode)


def switch_browse_mode(app, mode: str):
    app.browse_mode = mode
    app.browse_page = 1
    app.browse_items = []
    _update_subtab_styles(app)
    show_grid_view(app)
    threading.Thread(target=_fetch_browse_worker, args=(app, mode, 1, False), daemon=True).start()


def search_tmdb(app):
    q = app.search_entry.get().strip()
    if not q:
        return
    app.browse_mode = "search"
    app.browse_page = 1
    app.browse_items = []
    _update_subtab_styles(app)
    show_grid_view(app)
    threading.Thread(target=_fetch_search_worker, args=(app, q, 1, False), daemon=True).start()


def load_more_browse(app):
    next_page = app.browse_page + 1
    if app.browse_mode == "search":
        q = app.search_entry.get().strip()
        if q:
            threading.Thread(
                target=_fetch_search_worker, args=(app, q, next_page, True), daemon=True
            ).start()
    else:
        threading.Thread(
            target=_fetch_browse_worker, args=(app, app.browse_mode, next_page, True), daemon=True
        ).start()


def _fetch_search_worker(app, query: str, page: int, append: bool):
    app.after(0, lambda: app.set_status(f"Searching '{query}'..."))
    try:
        data = app.tmdb_get("search/multi", {"query": query, "page": page})
        results = [x for x in data.get("results", []) if x.get("media_type") in ("movie", "tv")]
        app.browse_page = page
        if append:
            app.browse_items.extend(results)
        else:
            app.browse_items = results
            app.picked_items = []
        app.after(0, lambda: _render_poster_grid(app, f"Search Results: {query}"))
    except Exception as exc:
        err = str(exc)
        app.after(0, lambda: app.set_status(f"API Error: {err}"))


def _fetch_browse_worker(app, mode: str, page: int, append: bool):
    app.after(0, lambda: app.set_status(f"Loading {mode.upper()}..."))
    try:
        if mode == "trends":
            data = app.tmdb_get("trending/all/week", {"page": page})
            results = [x for x in data.get("results", []) if x.get("media_type") in ("movie", "tv")]

            picked = []
            if page == 1:
                prof = load_user_profile()
                scores = prof.get("genre_scores", {})
                if scores:
                    top_genres = sorted(scores.items(), key=lambda kv: kv[1], reverse=True)[:2]
                    genre_query = "|".join(g[0] for g in top_genres)
                    rec_data = app.tmdb_get(
                        "discover/movie",
                        {"with_genres": genre_query, "sort_by": "popularity.desc", "page": 1},
                    )
                    for r in rec_data.get("results", [])[:8]:
                        r["media_type"] = "movie"
                        picked.append(r)

            app.browse_page = page
            if append:
                app.browse_items.extend(results)
            else:
                app.browse_items = results
                app.picked_items = picked
            app.after(0, lambda: _render_poster_grid(app, "Trending Movies & TV"))
        else:
            mtype = "movie" if mode == "movies" else "tv"
            params = {"sort_by": "popularity.desc", "page": page}
            g_val = GENRE_OPTIONS.get(app.genre_var.get())
            if g_val:
                params["with_genres"] = g_val
            vibe_params = VIBE_OPTIONS.get(app.vibe_var.get(), {})
            for k, v in vibe_params.items():
                if k == "with_genres" and "with_genres" in params:
                    params["with_genres"] = f"{params['with_genres']},{v}"
                else:
                    params[k] = v

            data = app.tmdb_get(f"discover/{mtype}", params)
            results = data.get("results", [])
            for r in results:
                r["media_type"] = mtype

            app.browse_page = page
            if append:
                app.browse_items.extend(results)
            else:
                app.browse_items = results
                app.picked_items = []
            heading = f"All {'Movies' if mtype == 'movie' else 'TV Shows'}"
            if app.genre_var.get() != "All Genres":
                heading += f" • {app.genre_var.get()}"
            if app.vibe_var.get() != "Any Vibe":
                heading += f" • {app.vibe_var.get()}"
            app.after(0, lambda: _render_poster_grid(app, heading))
    except Exception as exc:
        err = str(exc)
        app.after(0, lambda: app.set_status(f"API Error: {err}"))


def show_grid_view(app):
    app.detail_frame.pack_forget()
    app.grid_scroll.pack(fill="both", expand=True)


def _render_poster_grid(app, section_title: str):
    for child in app.grid_scroll.winfo_children():
        child.destroy()

    if app.picked_items:
        ctk.CTkLabel(
            app.grid_scroll,
            text="Picked For You (Based on Your Watch & Download Taste)",
            font=("Segoe UI", 15, "bold"),
            text_color="#10B981",
        ).pack(anchor="w", padx=10, pady=(8, 4))

        picked_grid = ctk.CTkFrame(app.grid_scroll, fg_color="transparent")
        picked_grid.pack(fill="x", padx=6, pady=(0, 10))
        _populate_card_matrix(app, picked_grid, app.picked_items[:4], cols=4)

    ctk.CTkLabel(
        app.grid_scroll,
        text=section_title,
        font=("Segoe UI", 16, "bold"),
        text_color="#F8FAFC",
    ).pack(anchor="w", padx=10, pady=(6, 6))

    if not app.browse_items:
        ctk.CTkLabel(
            app.grid_scroll, text="No titles found for this filter.", text_color="#94A3B8"
        ).pack(pady=30)
        app.set_status("Loaded 0 titles")
        return

    main_grid = ctk.CTkFrame(app.grid_scroll, fg_color="transparent")
    main_grid.pack(fill="x", padx=6)
    _populate_card_matrix(app, main_grid, app.browse_items, cols=4)

    ctk.CTkButton(
        app.grid_scroll,
        text="Load More Titles",
        height=38,
        width=200,
        fg_color="#1E293B",
        hover_color="#334155",
        command=lambda: load_more_browse(app),
    ).pack(pady=16)

    app.set_status(f"Showing {len(app.browse_items)} titles")


def _populate_card_matrix(app, container, items: list[dict], cols: int = 4):
    for c in range(cols):
        container.grid_columnconfigure(c, weight=1, uniform="poster_col")

    for idx, item in enumerate(items):
        r, c = divmod(idx, cols)
        mtype = item.get("media_type", "movie")
        title = item.get("title") or item.get("name") or "Untitled"
        date_str = item.get("release_date") or item.get("first_air_date") or ""
        year = date_str[:4] if len(date_str) >= 4 else ""
        rating = item.get("vote_average", 0.0)

        card = ctk.CTkFrame(container, fg_color="#1E293B", corner_radius=10)
        card.grid(row=r, column=c, padx=6, pady=6, sticky="nsew")

        poster_lbl = ctk.CTkLabel(
            card, text="Loading...", width=165, height=230, fg_color="#0F172A", corner_radius=8
        )
        poster_lbl.pack(padx=8, pady=(8, 4))

        badge_text = f"{'TV' if mtype == 'tv' else 'MOVIE'}{f' • {year}' if year else ''}{f' • ★ {rating:.1f}' if rating else ''}"
        ctk.CTkLabel(
            card,
            text=badge_text,
            font=("Segoe UI", 11, "bold"),
            text_color="#10B981" if mtype == "tv" else "#38BDF8",
        ).pack(anchor="w", padx=10)

        short_title = title if len(title) <= 24 else title[:22] + "..."
        title_lbl = ctk.CTkLabel(
            card,
            text=short_title,
            font=("Segoe UI", 13, "bold"),
            text_color="#F8FAFC",
            anchor="w",
        )
        title_lbl.pack(fill="x", padx=10, pady=(2, 8))

        for widget in (card, poster_lbl, title_lbl):
            widget.bind("<Button-1>", lambda _, it=item: open_title_detail(app, it))

        poster_path = item.get("poster_path")
        if poster_path:
            threading.Thread(
                target=_load_grid_thumb, args=(app, poster_path, poster_lbl), daemon=True
            ).start()
        else:
            poster_lbl.configure(text="No Poster")


def _load_grid_thumb(app, poster_path: str, label_widget):
    try:
        if poster_path in app.poster_thumb_cache:
            ctk_img = app.poster_thumb_cache[poster_path]
        else:
            r = requests.get(f"https://image.tmdb.org/t/p/w342{poster_path}", timeout=10)
            r.raise_for_status()
            pil_img = Image.open(io.BytesIO(r.content))
            ctk_img = ctk.CTkImage(light_image=pil_img, dark_image=pil_img, size=(165, 230))
            app.poster_thumb_cache[poster_path] = ctk_img
        app.after(0, lambda: _apply_thumb_safe(label_widget, ctk_img))
    except Exception:
        pass


def _apply_thumb_safe(widget, img):
    try:
        if widget.winfo_exists():
            widget.configure(image=img, text="")
    except Exception:
        pass


# --- Online Title Detail View ---
def _on_server_selected(app, srv_name: str):
    srv = next((s for s in app.config_data.get("servers", []) if s.get("name") == srv_name), None)
    if srv and hasattr(app, "referer_var"):
        app.referer_var.set(srv.get("referer", ""))


def _build_detail_view(app, parent):
    nav_row = ctk.CTkFrame(parent, fg_color="transparent")
    nav_row.pack(fill="x", padx=12, pady=(10, 4))

    app.online_back_btn = ctk.CTkButton(
        nav_row,
        text="Back",
        image=get_icon("back", 18),
        compound="left",
        width=96,
        height=32,
        fg_color="#1E293B",
        hover_color="#334155",
        font=("Segoe UI", 13, "bold"),
        command=lambda: show_grid_view(app),
    )
    app.online_back_btn.pack(side="left")

    ctk.CTkLabel(
        nav_row, text="ONLINE STREAM & DOWNLOAD", font=("Segoe UI", 12, "bold"), text_color="#38BDF8"
    ).pack(side="right", padx=6)

    top_info = ctk.CTkFrame(parent, fg_color="transparent")
    top_info.pack(fill="x", padx=14, pady=(4, 6))

    app.poster_label = ctk.CTkLabel(
        top_info,
        text="No Poster",
        width=145,
        height=205,
        fg_color="#1E293B",
        corner_radius=8,
    )
    app.poster_label.pack(side="left", padx=(0, 14))

    meta_col = ctk.CTkFrame(top_info, fg_color="transparent")
    meta_col.pack(side="left", fill="both", expand=True)

    app.detail_title = ctk.CTkLabel(
        meta_col,
        text="Select a movie or show",
        font=("Segoe UI", 21, "bold"),
        anchor="w",
        wraplength=560,
        justify="left",
    )
    app.detail_title.pack(fill="x", pady=(0, 4))

    app.detail_meta = ctk.CTkLabel(
        meta_col, text="", text_color="#38BDF8", anchor="w", font=("Segoe UI", 13)
    )
    app.detail_meta.pack(fill="x", pady=(0, 6))

    app.detail_overview = ctk.CTkLabel(
        meta_col,
        text="",
        text_color="#CBD5E1",
        anchor="nw",
        justify="left",
        wraplength=560,
    )
    app.detail_overview.pack(fill="both", expand=True)

    ctrl_card = ctk.CTkFrame(parent, fg_color="#1E293B", corner_radius=8)
    ctrl_card.pack(fill="x", padx=14, pady=6)

    srv_row = ctk.CTkFrame(ctrl_card, fg_color="transparent")
    srv_row.pack(fill="x", padx=10, pady=(8, 4))

    ctk.CTkLabel(srv_row, text="Server:").pack(side="left", padx=(0, 6))
    srv_names = [
        s.get("name", f"Server {i+1}") for i, s in enumerate(app.config_data.get("servers", []))
    ]
    app.server_var = ctk.StringVar(value=srv_names[0] if srv_names else "Server 1")
    app.server_menu = ctk.CTkOptionMenu(
        srv_row,
        variable=app.server_var,
        values=srv_names or ["Server 1"],
        width=230,
        command=lambda choice: _on_server_selected(app, choice),
    )
    app.server_menu.pack(side="left", padx=(0, 14))

    ctk.CTkLabel(srv_row, text="Download Quality:").pack(side="left", padx=(0, 6))
    app.dl_quality_var = ctk.StringVar(value="Best (Original)")
    app.dl_quality_menu = ctk.CTkOptionMenu(
        srv_row,
        variable=app.dl_quality_var,
        values=["Best (Original)", "720p", "480p"],
        width=145,
    )
    app.dl_quality_menu.pack(side="left")

    ref_row = ctk.CTkFrame(ctrl_card, fg_color="transparent")
    ref_row.pack(fill="x", padx=10, pady=(0, 8))

    ctk.CTkLabel(ref_row, text="Referer:").pack(side="left", padx=(0, 6))
    default_ref = app.config_data.get("servers", [{}])[0].get(
        "referer", "https://ww25.soap2day.day/"
    )
    app.referer_var = ctk.StringVar(value=default_ref)
    app.referer_entry = ctk.CTkEntry(ref_row, textvariable=app.referer_var)
    app.referer_entry.pack(side="left", fill="x", expand=True)

    btn_row = ctk.CTkFrame(parent, fg_color="transparent")
    btn_row.pack(fill="x", padx=14, pady=(6, 8))

    app.stream_btn = ctk.CTkButton(
        btn_row,
        text="Stream Now",
        image=get_icon("play", 18),
        compound="left",
        height=44,
        font=("Segoe UI", 15, "bold"),
        fg_color="#2563EB",
        hover_color="#1D4ED8",
        command=lambda: _on_stream_clicked(app),
    )
    app.stream_btn.pack(side="left", fill="x", expand=True, padx=(0, 8))

    app.resume_btn = ctk.CTkButton(
        btn_row,
        text="Resume",
        height=44,
        width=165,
        font=("Segoe UI", 14, "bold"),
        fg_color="#0D9488",
        hover_color="#0F766E",
        command=lambda: _on_resume_clicked(app),
    )

    app.dl_btn = ctk.CTkButton(
        btn_row,
        text="Download MP4",
        image=get_icon("download_inactive", 18),
        compound="left",
        height=44,
        font=("Segoe UI", 15, "bold"),
        fg_color="#059669",
        hover_color="#047857",
        command=lambda: _on_download_clicked(app),
    )
    app.dl_btn.pack(side="right", fill="x", expand=True, padx=(8, 0))

    # TV Season/Episode Controls (explicitly hidden for movies)
    app.ep_card = ctk.CTkFrame(parent, fg_color="#1E293B", corner_radius=8)

    ep_row = ctk.CTkFrame(app.ep_card, fg_color="transparent")
    ep_row.pack(fill="x", padx=10, pady=(8, 4))

    ctk.CTkLabel(ep_row, text="Season:").pack(side="left", padx=(0, 4))
    app.season_menu = ctk.CTkOptionMenu(
        ep_row, values=["1"], width=95, command=lambda c: _on_season_selected(app, c)
    )
    app.season_menu.pack(side="left", padx=(0, 4))
    app.season_entry = ctk.CTkEntry(ep_row, width=40)
    app.season_entry.insert(0, "1")
    app.season_entry.pack(side="left", padx=(0, 10))

    ctk.CTkLabel(ep_row, text="Episode:").pack(side="left", padx=(0, 4))
    app.episode_menu = ctk.CTkOptionMenu(
        ep_row, values=["1"], width=135, command=lambda c: _on_episode_selected(app, c)
    )
    app.episode_menu.pack(side="left", padx=(0, 4))
    app.episode_entry = ctk.CTkEntry(ep_row, width=40)
    app.episode_entry.insert(0, "1")
    app.episode_entry.pack(side="left")

    app.autoplay_var = ctk.BooleanVar(value=True)
    app.autoplay_switch = ctk.CTkSwitch(
        ep_row,
        text="Auto-Play Season",
        variable=app.autoplay_var,
    )
    app.autoplay_switch.pack(side="right", padx=(6, 0))

    app.ep_grid_frame = ctk.CTkScrollableFrame(app.ep_card, height=74, fg_color="#0F172A")
    app.ep_grid_frame.pack(fill="both", expand=True, padx=10, pady=(0, 8))


def open_title_detail(app, item: dict):
    app.selected_item = item
    mtype = item.get("media_type", "movie")

    if mtype == "tv":
        app.ep_card.pack(fill="both", expand=True, padx=14, pady=(0, 10))
    else:
        app.ep_card.pack_forget()
        _clear_episode_grid(app)

    app.grid_scroll.pack_forget()
    app.detail_frame.pack(fill="both", expand=True)

    title = item.get("title") or item.get("name") or "Untitled"
    date_str = item.get("release_date") or item.get("first_air_date") or ""
    year = f" ({date_str[:4]})" if len(date_str) >= 4 else ""

    app.detail_title.configure(text=f"{title}{year}")
    app.detail_meta.configure(text=f"Type: {mtype.upper()}  |  TMDB ID: {item.get('id', 'N/A')}")
    app.detail_overview.configure(text=item.get("overview") or "No description available.")
    app.stream_btn.configure(text="Stream Now")

    hist = load_watch_history()
    hist_key = f"{mtype}_{item.get('id', 0)}"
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
        app.resume_btn.configure(text=lbl)
        app.resume_btn.pack(side="left", padx=4, before=app.dl_btn)
        app._current_resume_entry = match
    else:
        app.resume_btn.pack_forget()
        app._current_resume_entry = None

    retain_image(app, app.poster_ctk_img)
    app.poster_ctk_img = None
    try:
        app.poster_label._image = None
        app.poster_label._label.configure(image="")
    except Exception:
        pass

    poster_path = item.get("poster_path")
    if poster_path:
        app.poster_label.configure(text="Loading...")
        threading.Thread(
            target=_load_poster_worker, args=(app, poster_path, item.get("id")), daemon=True
        ).start()
    else:
        app.poster_label.configure(text="No Poster")

    if mtype == "tv" and item.get("id"):
        threading.Thread(
            target=_load_tv_seasons_worker, args=(app, item["id"]), daemon=True
        ).start()


def _load_poster_worker(app, poster_path: str, expected_id):
    try:
        r = requests.get(f"https://image.tmdb.org/t/p/w342{poster_path}", timeout=10)
        r.raise_for_status()
        pil_img = Image.open(io.BytesIO(r.content))
        ctk_img = ctk.CTkImage(light_image=pil_img, dark_image=pil_img, size=(145, 205))
        app.after(0, lambda: _set_poster(app, ctk_img, expected_id))
    except Exception:
        app.after(0, lambda: app.poster_label.configure(text="Poster Error"))


def _set_poster(app, img, expected_id=None):
    if expected_id is not None and (not app.selected_item or app.selected_item.get("id") != expected_id):
        retain_image(app, img)
        return
    retain_image(app, app.poster_ctk_img)
    app.poster_ctk_img = img
    try:
        app.poster_label.configure(image=img, text="")
    except Exception:
        pass


def _load_tv_seasons_worker(app, tv_id: int):
    try:
        details = app.tmdb_get(f"tv/{tv_id}")
        seasons = sorted(
            s.get("season_number")
            for s in details.get("seasons", [])
            if s.get("season_number", 0) > 0
        )
        if not seasons:
            seasons = [1]
        app.season_numbers = seasons
        first_s = seasons[0]
        s_data = app.tmdb_get(f"tv/{tv_id}/season/{first_s}")
        eps = [
            (e.get("episode_number"), e.get("name") or f"Episode {e.get('episode_number')}")
            for e in s_data.get("episodes", [])
            if e.get("episode_number")
        ]
        app.episode_map[first_s] = eps
        app.after(0, lambda: _apply_season_ui(app, first_s))
    except Exception:
        pass


def _apply_season_ui(app, season_num: int):
    vals = [f"Season {s}" for s in (app.season_numbers or [season_num])]
    app.season_menu.configure(values=vals)
    app.season_menu.set(f"Season {season_num}")
    app.season_entry.delete(0, "end")
    app.season_entry.insert(0, str(season_num))
    _populate_episodes_for_season(app, season_num)


def _on_season_selected(app, choice: str):
    m = re.search(r"\d+", choice)
    if not m:
        return
    s_num = int(m.group(0))
    app.season_entry.delete(0, "end")
    app.season_entry.insert(0, str(s_num))
    if s_num in app.episode_map:
        _populate_episodes_for_season(app, s_num)
    elif app.selected_item and app.selected_item.get("id"):
        tv_id = app.selected_item["id"]
        threading.Thread(
            target=_fetch_single_season_worker, args=(app, tv_id, s_num), daemon=True
        ).start()


def _fetch_single_season_worker(app, tv_id: int, s_num: int):
    try:
        s_data = app.tmdb_get(f"tv/{tv_id}/season/{s_num}")
        eps = [
            (e.get("episode_number"), e.get("name") or f"Episode {e.get('episode_number')}")
            for e in s_data.get("episodes", [])
            if e.get("episode_number")
        ]
        app.episode_map[s_num] = eps
        app.after(0, lambda: _populate_episodes_for_season(app, s_num))
    except Exception:
        pass


def _populate_episodes_for_season(app, s_num: int):
    eps = app.episode_map.get(s_num, [(1, "Episode 1")])
    if not eps:
        eps = [(1, "Episode 1")]
    labels = [f"E{num:02d} - {name[:24]}" for num, name in eps]
    app.episode_menu.configure(values=labels)
    app.episode_menu.set(labels[0])
    app.episode_entry.delete(0, "end")
    app.episode_entry.insert(0, str(eps[0][0]))

    _clear_episode_grid(app)
    cols = 10
    for idx, (num, _) in enumerate(eps):
        r, c = divmod(idx, cols)
        btn = ctk.CTkButton(
            app.ep_grid_frame,
            text=f"{num:02d}",
            width=44,
            height=28,
            fg_color="#1E293B",
            hover_color="#2563EB",
            command=lambda n=num, lbl=labels[idx]: _pick_episode_pill(app, n, lbl),
        )
        btn.grid(row=r, column=c, padx=3, pady=3)
        app.ep_buttons[num] = btn
    highlight_episode_pill(app, eps[0][0])


def _pick_episode_pill(app, ep_num: int, dropdown_label: str):
    app.episode_entry.delete(0, "end")
    app.episode_entry.insert(0, str(ep_num))
    app.episode_menu.set(dropdown_label)
    highlight_episode_pill(app, ep_num)


def highlight_episode_pill(app, active_ep: int):
    for num, btn in app.ep_buttons.items():
        btn.configure(fg_color="#2563EB" if num == active_ep else "#1E293B")


def _on_episode_selected(app, choice: str):
    m = re.search(r"E(\d+)", choice)
    if m:
        ep_num = int(m.group(1))
        app.episode_entry.delete(0, "end")
        app.episode_entry.insert(0, str(ep_num))
        highlight_episode_pill(app, ep_num)


def _clear_episode_grid(app):
    for child in app.ep_grid_frame.winfo_children():
        child.destroy()
    app.ep_buttons.clear()


def _build_stream_target(app, ep_override: int | None = None, s_override: int | None = None):
    if not app.selected_item:
        return None

    srv_name = app.server_var.get()
    srv = next((s for s in app.config_data.get("servers", []) if s.get("name") == srv_name), None)
    if not srv:
        return None

    item = app.selected_item
    mtype = item.get("media_type", "movie")
    tmdb_id = item.get("id", 0)
    base_title = item.get("title") or item.get("name") or "Video"

    if mtype == "tv":
        s_val = (
            s_override
            if s_override is not None
            else int(re.search(r"\d+", app.season_entry.get() or "1").group(0))
        )
        e_val = (
            ep_override
            if ep_override is not None
            else int(re.search(r"\d+", app.episode_entry.get() or "1").group(0))
        )
        url = srv["tv_url"].format(id=tmdb_id, season=s_val, episode=e_val)
        label = sanitize_filename(f"{base_title} S{s_val:02d}E{e_val:02d}")
    else:
        url = srv["movie_url"].format(id=tmdb_id)
        label = sanitize_filename(base_title)

    active_referer = (
        app.referer_var.get().strip()
        if hasattr(app, "referer_var") and app.referer_var.get().strip()
        else srv.get("referer", "")
    )
    return url, active_referer, label


def _on_stream_clicked(app):
    target = _build_stream_target(app)
    if not target:
        return
    url, referer, label = target
    threading.Thread(
        target=resolve_and_play_stream, args=(app, url, referer, label, 0.0), daemon=True
    ).start()


def _on_resume_clicked(app):
    entry = getattr(app, "_current_resume_entry", None)
    if not entry or not app.selected_item:
        return
    start_sec = float(entry.get("position_sec", 0.0))
    mtype = app.selected_item.get("media_type", "movie")

    if mtype == "tv":
        s_num = int(entry.get("season", 1))
        e_num = int(entry.get("episode", 1))
        app.season_entry.delete(0, "end")
        app.season_entry.insert(0, str(s_num))
        app.episode_entry.delete(0, "end")
        app.episode_entry.insert(0, str(e_num))
        target = _build_stream_target(app, ep_override=e_num, s_override=s_num)
    else:
        target = _build_stream_target(app)

    if not target:
        return
    url, referer, label = target
    threading.Thread(
        target=resolve_and_play_stream, args=(app, url, referer, label, start_sec), daemon=True
    ).start()


def _on_download_clicked(app):
    if not app.selected_item:
        return

    qual = app.dl_quality_var.get()
    mtype = app.selected_item.get("media_type", "movie")
    base_title = app.selected_item.get("title") or app.selected_item.get("name") or "Video"

    if mtype == "movie":
        target = _build_stream_target(app)
        if not target:
            return
        url, referer, label = target
        app.downloader.enqueue(
            [(url, referer, label, qual)],
            source_item=app.selected_item,
            base_title=base_title,
        )
        return

    s_num = int(re.search(r"\d+", app.season_entry.get() or "1").group(0))
    cur_ep = int(re.search(r"\d+", app.episode_entry.get() or "1").group(0))
    max_ep = len(app.episode_map.get(s_num, [])) or 50

    dialog = ctk.CTkInputDialog(
        text=(
            f"Season {s_num} — Enter episode(s) to download:\n"
            f"Examples:  {cur_ep}   or   1-5   or   1,3,5-8"
        ),
        title="Download Episodes",
    )
    raw = dialog.get_input()
    if raw is None:
        return

    chosen_eps = parse_episode_selection(raw, fallback_ep=cur_ep, max_ep=max_ep)
    jobs = []
    for ep in chosen_eps:
        t = _build_stream_target(app, ep_override=ep)
        if t:
            url, referer, label = t
            jobs.append((url, referer, label, qual))
    if jobs:
        app.downloader.enqueue(jobs, source_item=app.selected_item, base_title=base_title)