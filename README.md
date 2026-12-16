# 🎬 MediaHub

**MediaHub** is a modern dark-mode desktop media streaming and offline vault application built with **CustomTkinter**, **Playwright**, **mpv**, and **FFmpeg**. It integrates with the **TMDB API** for catalog discovery, sniffs direct HLS/MP4 streams from configurable embed servers and Stremio addons, supports seamless multi-episode playlist playback, and features a resumable multi-threaded offline downloader.

---

## ✨ Key Features

* **TMDB Catalog & Personalized Discovery (`ui_browse.py`):**
  * Browse **Trends**, **Movies**, and **TV** shows with poster grids, ratings, and synopsis views.
  * Filter by **Genre** or curated **Vibes** (*Bittersweet & Melancholic*, *Dark & Rule-Bound*, *Mind-Bending Sci-Fi*, *Cozy & Slice of Life*, *High-Stakes Survival*).
  * **Taste Profile Engine:** Learns from your watch and download history (`user_profile.json`) to generate a personalized *"Picked For You"* row.
* **Headless Stream Sniffing & `mpv` IPC Playback (`stream_engine.py`):**
  * Uses **Playwright** (with Brave/Edge/Chromium fallback and custom `Referer`/`Origin` headers) to capture direct `.m3u8` and `.mp4` streams.
  * Launches **mpv** with an IPC pipe to track exact playback timestamps (`watch_history.json`) for one-click **Resume** support.
  * **Auto-Play Season Playlist Server:** Spins up a local `ThreadingHTTPServer` serving a dynamic `.m3u` playlist that resolves subsequent TV episodes on the fly as you watch.
  * **Stremio Addon Support (`stremio_client.py`):** Queries configured Stremio manifest URLs concurrently for direct HTTP/HLS streams.
* **Resumable Multi-Threaded Offline Vault (`download_manager.py`):**
  * Downloads movies or batch TV episode selections (single, comma-separated, or ranges like `1-5`) into `offline_vault/`.
  * Splits HLS `.m3u8` playlists into individual `.ts` chunks with automatic retry/buffering recovery, then remuxes or transcodes via **FFmpeg** (`Best (Original)`, `720p`, `480p`).
  * Groups downloaded episodes into show folders with cached TMDB metadata and live-appends newly finished episodes to active `mpv` playlists.

---

## 🗂️ Project Structure

```text
media_hub/
├── media_hub.py          # Application entry point
├── app.py                # Main CustomTkinter window, navigation bar, and state orchestration
├── ui_browse.py          # TMDB catalog grid, search, vibe filters, and title detail views
├── ui_downloads_me.py    # Downloads queue UI, Offline Vault library, Watch History, and Settings
├── stream_engine.py      # Playwright stream sniffer, mpv IPC tracker, and local .m3u playlist server
├── download_manager.py   # Concurrent HLS/MP4 downloader with chunk recovery and FFmpeg encoding
├── stremio_client.py     # Concurrent Stremio addon manifest and stream resolver
├── config_manager.py     # Configuration, TMDB client, watch history, and taste profile persistence
├── icon_factory.py       # Procedural high-DPI PNG icon generator using Pillow
├── media_hub first.py    # Initial single-file prototype build
└── servers.json          # Configurable TMDB key, mpv/ffmpeg paths, and embed server templates
