import threading
import customtkinter as ctk

from config_manager import load_config, tmdb_get
from download_manager import DownloadManager
from icon_factory import ensure_default_icons, get_icon
from ui_browse import (
    build_browse_tab,
    highlight_episode_pill,
    show_grid_view,
    switch_browse_mode,
)
from ui_downloads_me import (
    build_downloads_page,
    build_me_page,
    create_download_card,
    load_settings_into_ui,
    open_offline_detail_view,
    remove_download_card,
    render_offline_folders,
    render_watch_history,
    show_downloads_list_view,
    update_download_card,
)


class MediaHubApp(ctk.CTk):
    def __init__(self):
        super().__init__()
        ctk.set_appearance_mode("dark")
        ctk.set_default_color_theme("blue")

        self.title("MediaHub")
        self.geometry("1120x740")
        self.minsize(920, 620)

        ensure_default_icons()
        self.config_data = load_config()
        self.selected_item = None
        self.poster_ctk_img = None
        self.season_numbers = []
        self.episode_map = {}
        self.ep_buttons = {}
        self.active_nav = "home"

        self.downloader = DownloadManager(self, max_concurrent=2)

        self._build_ui()
        load_settings_into_ui(self)
        switch_browse_mode(self, "trends")

    def _build_ui(self):
        # Main Page Stack
        self.page_container = ctk.CTkFrame(self, fg_color="transparent")
        self.page_container.pack(fill="both", expand=True)

        self.page_home = ctk.CTkFrame(self.page_container, fg_color="transparent")
        self.page_downloads = ctk.CTkFrame(self.page_container, fg_color="transparent")
        self.page_me = ctk.CTkFrame(self.page_container, fg_color="transparent")

        build_browse_tab(self, self.page_home)
        build_downloads_page(self, self.page_downloads)
        build_me_page(self, self.page_me)

        # Floating Bottom Navigation Bar
        nav_outer = ctk.CTkFrame(self, fg_color="transparent")
        nav_outer.pack(fill="x", pady=(4, 10))

        nav_pill = ctk.CTkFrame(
            nav_outer,
            fg_color="#0F172A",
            corner_radius=24,
            border_width=1,
            border_color="#1E293B",
        )
        nav_pill.pack(anchor="center")

        self.nav_buttons = {}
        nav_specs = [
            ("home", "Home", "home_active", "home_inactive"),
            ("downloads", "Downloads", "download_active", "download_inactive"),
            ("me", "Me", "user_active", "user_inactive"),
        ]
        for key, label, active_ico, inactive_ico in nav_specs:
            btn = ctk.CTkButton(
                nav_pill,
                text=label,
                image=get_icon(inactive_ico, 22),
                compound="top",
                width=125,
                height=52,
                corner_radius=20,
                fg_color="transparent",
                hover_color="#1E293B",
                font=("Segoe UI", 11, "bold"),
                command=lambda k=key: self.switch_nav(k),
            )
            btn.pack(side="left", padx=12, pady=4)
            self.nav_buttons[key] = (btn, active_ico, inactive_ico)

        self.switch_nav("home")

    def switch_nav(self, key: str):
        # If clicking Home while already on Home detail view, return to poster grid
        if key == "home" and self.active_nav == "home":
            show_grid_view(self)
        elif key == "downloads" and self.active_nav == "downloads":
            show_downloads_list_view(self)

        self.active_nav = key
        self.page_home.pack_forget()
        self.page_downloads.pack_forget()
        self.page_me.pack_forget()

        if key == "home":
            self.page_home.pack(fill="both", expand=True)
        elif key == "downloads":
            self.page_downloads.pack(fill="both", expand=True)
            if hasattr(self, "dl_detail_view") and self.dl_detail_view.winfo_ismapped():
                pass
            else:
                render_offline_folders(self)
        else:
            self.page_me.pack(fill="both", expand=True)
            if self.me_submode == "history":
                render_watch_history(self)

        for k, (btn, active_ico, inactive_ico) in self.nav_buttons.items():
            if k == key:
                btn.configure(
                    image=get_icon(active_ico, 22),
                    text_color="#10B981",
                    fg_color="#1E293B",
                )
            else:
                btn.configure(
                    image=get_icon(inactive_ico, 22),
                    text_color="#94A3B8",
                    fg_color="transparent",
                )

    def open_offline_folder(self, folder_grp: dict):
        """Opens the dedicated Offline Library detail screen inside the Downloads tab."""
        self.switch_nav("downloads")
        open_offline_detail_view(self, folder_grp)

        meta = folder_grp.get("meta") or {}
        if not meta.get("id"):
            title = folder_grp["folder_title"]
            mtype = folder_grp["media_type"]
            threading.Thread(
                target=self._enrich_offline_metadata_from_tmdb,
                args=(title, mtype, folder_grp),
                daemon=True,
            ).start()

    def _enrich_offline_metadata_from_tmdb(self, title: str, mtype: str, folder_grp: dict):
        try:
            data = self.tmdb_get("search/multi", {"query": title})
            match = next(
                (x for x in data.get("results", []) if x.get("media_type") == mtype), None
            )
            if match:
                updated_grp = dict(folder_grp)
                updated_grp["meta"] = match
                self.after(0, lambda: open_offline_detail_view(self, updated_grp))
        except Exception:
            pass

    def tmdb_get(self, endpoint: str, params: dict | None = None) -> dict:
        return tmdb_get(self.config_data.get("tmdb_api_key", ""), endpoint, params)

    def set_status(self, text: str):
        self.status_label.configure(text=text)

    def create_download_card(self, task_id: str, label: str, quality: str):
        create_download_card(self, task_id, label, quality)

    def update_download_card(self, task_id: str, pct: float, text: str):
        update_download_card(self, task_id, pct, text)

    def remove_download_card(self, task_id: str):
        remove_download_card(self, task_id)

    def sync_active_episode_ui(self, season_num: int, episode_num: int, status_text: str):
        self.season_entry.delete(0, "end")
        self.season_entry.insert(0, str(season_num))
        self.episode_entry.delete(0, "end")
        self.episode_entry.insert(0, str(episode_num))
        highlight_episode_pill(self, episode_num)
        self.set_status(status_text)

    def refresh_offline_list(self):
        render_offline_folders(self)

    def refresh_history_if_visible(self):
        if self.active_nav == "me" and self.me_submode == "history":
            render_watch_history(self)