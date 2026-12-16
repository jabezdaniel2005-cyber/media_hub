import concurrent.futures
import os
import re
import shutil
import subprocess
import threading
import time
import urllib.parse
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from tkinter import messagebox

import requests

from config_manager import (
    CACHE_DIR,
    DEFAULT_FFMPEG,
    OFFLINE_DIR,
    record_taste_signal,
    sanitize_filename,
    save_title_metadata,
)
from stream_engine import USER_AGENT, sniff_stream_url

_BUILTIN_FALLBACK_SERVERS = [
    {
        "name": "VidLink",
        "movie_url": "https://vidlink.pro/movie/{id}",
        "tv_url": "https://vidlink.pro/tv/{id}/{season}/{episode}",
        "referer": "https://vidlink.pro/",
    },
    {
        "name": "VidSrc CC",
        "movie_url": "https://vidsrc.cc/v2/embed/movie/{id}",
        "tv_url": "https://vidsrc.cc/v2/embed/tv/{id}/{season}/{episode}",
        "referer": "https://vidsrc.cc/",
    },
    {
        "name": "VidSrc ICU",
        "movie_url": "https://vidsrc.icu/embed/movie/{id}",
        "tv_url": "https://vidsrc.icu/embed/tv/{id}/{season}/{episode}",
        "referer": "https://vidsrc.icu/",
    },
    {
        "name": "Embed.su",
        "movie_url": "https://embed.su/embed/movie/{id}",
        "tv_url": "https://embed.su/embed/tv/{id}/{season}/{episode}",
        "referer": "https://embed.su/",
    },
]


def parse_episode_selection(raw_text: str, fallback_ep: int = 1, max_ep: int = 50) -> list[int]:
    cleaned = (raw_text or "").strip()
    if not cleaned:
        return [fallback_ep]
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
        return [fallback_ep]
    return sorted(n for n in picked if n <= max(max_ep, max(picked)))


def _find_ffmpeg(configured_path: str) -> str:
    cfg_ff = Path(configured_path or DEFAULT_FFMPEG)
    if cfg_ff.exists():
        return str(cfg_ff)

    on_path = shutil.which("ffmpeg")
    if on_path:
        return on_path

    local_app = Path(os.environ.get("LOCALAPPDATA", ""))
    winget_link = local_app / "Microsoft" / "WinGet" / "Links" / "ffmpeg.exe"
    if winget_link.exists():
        return str(winget_link)

    winget_pkgs = local_app / "Microsoft" / "WinGet" / "Packages"
    if winget_pkgs.exists():
        for exe in winget_pkgs.glob("Gyan.FFmpeg*/**/bin/ffmpeg.exe"):
            return str(exe)

    return ""


def _build_server_candidates(
    primary_url: str, primary_referer: str, configured_servers: list[dict]
) -> list[tuple[str, str, str]]:
    candidates: list[tuple[str, str, str]] = [("Selected Server", primary_url, primary_referer)]
    seen_urls = {primary_url}

    m_tv = re.search(r"/tv/(\d+)/(\d+)/(\d+)", primary_url)
    m_mv = re.search(r"/movie/(\d+)", primary_url)

    for srv in list(configured_servers) + _BUILTIN_FALLBACK_SERVERS:
        name = srv.get("name", "Backup Server")
        ref = srv.get("referer", "")
        alt_url = ""
        if m_tv and srv.get("tv_url"):
            alt_url = srv["tv_url"].format(
                id=m_tv.group(1), season=m_tv.group(2), episode=m_tv.group(3)
            )
        elif m_mv and srv.get("movie_url"):
            alt_url = srv["movie_url"].format(id=m_mv.group(1))

        if alt_url and alt_url not in seen_urls:
            seen_urls.add(alt_url)
            candidates.append((name, alt_url, ref))

    return candidates


def _fetch_hls_segments(
    direct_url: str, headers: dict, quality_choice: str
) -> tuple[list[str], bool, bool]:
    if ".m3u8" not in direct_url.lower():
        return [], False, False

    r = requests.get(direct_url, headers=headers, timeout=15)
    r.raise_for_status()
    text = r.text
    base_url = r.url
    native_variant = False

    if "#EXT-X-STREAM-INF" in text:
        variants = []
        lines = text.splitlines()
        for i, raw in enumerate(lines):
            line = raw.strip()
            if line.startswith("#EXT-X-STREAM-INF"):
                bw_m = re.search(r"BANDWIDTH=(\d+)", line)
                res_m = re.search(r"RESOLUTION=\d+x(\d+)", line)
                bw = int(bw_m.group(1)) if bw_m else 0
                height = int(res_m.group(1)) if res_m else 0
                for j in range(i + 1, len(lines)):
                    nxt = lines[j].strip()
                    if nxt and not nxt.startswith("#"):
                        variants.append((height, bw, urllib.parse.urljoin(base_url, nxt)))
                        break

        if variants:
            variants.sort(key=lambda v: (v[0], v[1]))
            chosen_url = variants[-1][2]
            if quality_choice == "720p":
                under = [v for v in variants if 0 < v[0] <= 720]
                if under:
                    chosen_url = under[-1][2]
                    native_variant = True
            elif quality_choice == "480p":
                under = [v for v in variants if 0 < v[0] <= 480]
                if under:
                    chosen_url = under[-1][2]
                    native_variant = True

            r2 = requests.get(chosen_url, headers=headers, timeout=15)
            r2.raise_for_status()
            text = r2.text
            base_url = r2.url

    segment_urls: list[str] = []
    has_encryption = False

    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        if line.startswith("#"):
            if line.startswith("#EXT-X-KEY") and "METHOD=NONE" not in line:
                has_encryption = True
        else:
            segment_urls.append(urllib.parse.urljoin(base_url, line))

    return segment_urls, has_encryption, native_variant


def _kill_process_tree(proc: subprocess.Popen | None):
    if not proc or proc.poll() is not None:
        return
    try:
        if os.name == "nt":
            subprocess.run(
                ["taskkill", "/F", "/T", "/PID", str(proc.pid)],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=5,
            )
        else:
            proc.kill()
    except Exception:
        try:
            proc.kill()
        except Exception:
            pass


@dataclass
class DownloadTask:
    task_id: str
    page_url: str
    referer: str
    label: str
    quality: str
    cancel_event: threading.Event = field(default_factory=threading.Event)
    proc: subprocess.Popen | None = None


class DownloadManager:
    def __init__(self, app_ref, max_concurrent: int = 2):
        self.app = app_ref
        self.semaphore = threading.Semaphore(max_concurrent)
        self.tasks: dict[str, DownloadTask] = {}
        self.failed_tasks: dict[str, DownloadTask] = {}
        self.lock = threading.Lock()

    def _chunk_dir(self, label: str) -> Path:
        return CACHE_DIR / "chunks" / sanitize_filename(label)

    def _part_file(self, label: str) -> Path:
        return CACHE_DIR / f"{sanitize_filename(label)}.mp4.part"

    def enqueue(
        self,
        jobs: list[tuple[str, str, str, str]],
        source_item: dict | None = None,
        base_title: str = "",
    ):
        if not jobs:
            return
        if source_item:
            record_taste_signal(source_item, weight=2.0)
            if base_title:
                save_title_metadata(base_title, source_item)

        self.app.switch_nav("downloads")
        skipped = []
        for page_url, referer, label, qual in jobs:
            with self.lock:
                already_active = any(
                    t.label == label and not t.cancel_event.is_set() for t in self.tasks.values()
                )
                if already_active:
                    skipped.append(label)
                    continue
                old_failed_ids = [
                    fid for fid, ft in self.failed_tasks.items() if ft.label == label
                ]
                for fid in old_failed_ids:
                    self.failed_tasks.pop(fid, None)
                    self.app.after(0, lambda x=fid: self.app.remove_download_card(x))

                tid = uuid.uuid4().hex[:8]
                task = DownloadTask(
                    task_id=tid,
                    page_url=page_url,
                    referer=referer,
                    label=label,
                    quality=qual,
                )
                self.tasks[tid] = task

            self.app.create_download_card(tid, label, qual)
            threading.Thread(target=self._worker_entry, args=(task,), daemon=True).start()

        if skipped:
            messagebox.showinfo(
                "Already Downloading",
                f"Skipped duplicate active download(s):\n{', '.join(skipped)}",
            )

    def retry_task(self, task_id: str):
        with self.lock:
            task = self.failed_tasks.pop(task_id, None)
        self.app.after(0, lambda tid=task_id: self.app.remove_download_card(tid))
        if task:
            self.enqueue([(task.page_url, task.referer, task.label, task.quality)])

    def cancel_task(self, task_id: str):
        with self.lock:
            task = self.tasks.pop(task_id, None)
            failed = self.failed_tasks.pop(task_id, None)
        target = task or failed
        if target:
            target.cancel_event.set()
            proc = target.proc
            target.proc = None
            threading.Thread(target=_kill_process_tree, args=(proc,), daemon=True).start()
            shutil.rmtree(self._chunk_dir(target.label), ignore_errors=True)
            self._part_file(target.label).unlink(missing_ok=True)
        self.app.after(0, lambda tid=task_id: self.app.remove_download_card(tid))

    def _ui_progress(self, task: DownloadTask, pct: float, text: str):
        if not task.cancel_event.is_set():
            tid = task.task_id
            self.app.after(0, lambda t=tid, p=pct, m=text: self.app.update_download_card(t, p, m))

    def _worker_entry(self, task: DownloadTask):
        try:
            if task.cancel_event.is_set():
                self.app.after(0, lambda tid=task.task_id: self.app.remove_download_card(tid))
                return

            self._ui_progress(task, 0.0, f"Queued: {task.label} ({task.quality})...")
            with self.semaphore:
                if task.cancel_event.is_set():
                    self.app.after(0, lambda tid=task.task_id: self.app.remove_download_card(tid))
                    return
                self._download_one(task)
        finally:
            with self.lock:
                self.tasks.pop(task.task_id, None)

    def _download_segments_resumable(
        self,
        ffmpeg_bin: str,
        segment_urls: list[str],
        req_headers: dict,
        out_mp4: Path,
        task: DownloadTask,
        native_variant: bool,
    ) -> bool:
        chunk_dir = self._chunk_dir(task.label)
        chunk_dir.mkdir(parents=True, exist_ok=True)
        temp_ts = CACHE_DIR / f"concat_{task.task_id}.ts"
        temp_ts.unlink(missing_ok=True)
        out_mp4.unlink(missing_ok=True)

        total = len(segment_urls)
        existing_files = sorted(chunk_dir.glob("*.ts"))
        if existing_files and len(existing_files) > total:
            shutil.rmtree(chunk_dir, ignore_errors=True)
            chunk_dir.mkdir(parents=True, exist_ok=True)

        completed = 0
        written_bytes = 0
        pending: list[tuple[int, str, Path]] = []

        for idx, seg_url in enumerate(segment_urls):
            part_path = chunk_dir / f"{idx:05d}.ts"
            if part_path.exists() and part_path.stat().st_size > 256:
                completed += 1
                written_bytes += part_path.stat().st_size
            else:
                part_path.unlink(missing_ok=True)
                pending.append((idx, seg_url, part_path))

        progress_lock = threading.Lock()
        buffering_flag = threading.Event()

        def update_bar():
            pct = min((completed / total) * 0.95, 0.95)
            mb = written_bytes / (1024 * 1024)
            if buffering_flag.is_set():
                msg = (
                    f"Signal buffering — waiting to resume {task.label}: "
                    f"{pct*100:.1f}% ({mb:.1f} MB • {completed}/{total} parts)"
                )
            else:
                msg = (
                    f"Downloading {task.label}: "
                    f"{pct*100:.1f}% ({mb:.1f} MB • {completed}/{total} parts)"
                )
            self._ui_progress(task, pct, msg)

        update_bar()

        def fetch_chunk(item: tuple[int, str, Path]):
            nonlocal completed, written_bytes
            _, url, dst = item
            tmp_part = dst.with_suffix(".tmp")
            last_err = None

            for attempt in range(1, 26):
                if task.cancel_event.is_set():
                    tmp_part.unlink(missing_ok=True)
                    return
                try:
                    resp = requests.get(url, headers=req_headers, timeout=(10, 25))
                    resp.raise_for_status()
                    data = resp.content
                    if not data:
                        raise RuntimeError("Empty chunk")
                    tmp_part.write_bytes(data)
                    tmp_part.replace(dst)
                    with progress_lock:
                        buffering_flag.clear()
                        completed += 1
                        written_bytes += len(data)
                        update_bar()
                    return
                except Exception as exc:
                    last_err = exc
                    tmp_part.unlink(missing_ok=True)
                    if attempt >= 2:
                        with progress_lock:
                            buffering_flag.set()
                            update_bar()
                    time.sleep(min(1.5 * attempt, 10.0))

            raise RuntimeError(f"Chunk timed out after extended signal loss: {last_err}")

        try:
            if pending:
                with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
                    futures = [pool.submit(fetch_chunk, item) for item in pending]
                    for fut in concurrent.futures.as_completed(futures):
                        if task.cancel_event.is_set():
                            return False
                        fut.result()

            if task.cancel_event.is_set():
                return False

            self._ui_progress(task, 0.96, f"Combining {total} parts for {task.label}...")
            with open(temp_ts, "wb") as f_out:
                for idx in range(total):
                    part_path = chunk_dir / f"{idx:05d}.ts"
                    if not part_path.exists():
                        raise RuntimeError(f"Missing segment {idx + 1}/{total}")
                    with open(part_path, "rb") as f_in:
                        shutil.copyfileobj(f_in, f_out, length=1024 * 1024)

            self._ui_progress(task, 0.98, f"Finalizing {task.label}.mp4...")
            cmd = [
                ffmpeg_bin,
                "-nostdin",
                "-y",
                "-i",
                str(temp_ts),
                "-map",
                "0:v:0?",
                "-map",
                "0:a:0?",
            ]
            if task.quality == "720p" and not native_variant:
                cmd += [
                    "-vf",
                    "scale=-2:720",
                    "-c:v",
                    "libx264",
                    "-preset",
                    "veryfast",
                    "-crf",
                    "23",
                    "-c:a",
                    "aac",
                    "-b:a",
                    "128k",
                ]
            elif task.quality == "480p" and not native_variant:
                cmd += [
                    "-vf",
                    "scale=-2:480",
                    "-c:v",
                    "libx264",
                    "-preset",
                    "veryfast",
                    "-crf",
                    "25",
                    "-c:a",
                    "aac",
                    "-b:a",
                    "96k",
                ]
            else:
                cmd += ["-c", "copy", "-bsf:a", "aac_adtstoasc"]
            cmd.append(str(out_mp4))

            create_flags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
            proc = subprocess.Popen(
                cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, creationflags=create_flags
            )
            task.proc = proc
            proc.wait()
            task.proc = None

            ok = (
                not task.cancel_event.is_set()
                and proc.returncode == 0
                and out_mp4.exists()
                and out_mp4.stat().st_size > 10240
            )
            if ok:
                shutil.rmtree(chunk_dir, ignore_errors=True)
            return ok
        finally:
            temp_ts.unlink(missing_ok=True)

    def _download_direct_mp4_resumable(
        self,
        ffmpeg_bin: str,
        stream_url: str,
        req_headers: dict,
        out_mp4: Path,
        task: DownloadTask,
    ) -> bool:
        part_file = self._part_file(task.label)
        out_mp4.unlink(missing_ok=True)

        for attempt in range(1, 20):
            if task.cancel_event.is_set():
                return False
            existing = part_file.stat().st_size if part_file.exists() else 0
            hdrs = dict(req_headers)
            if existing > 0:
                hdrs["Range"] = f"bytes={existing}-"

            try:
                with requests.get(stream_url, headers=hdrs, stream=True, timeout=(10, 25)) as resp:
                    if resp.status_code == 416:
                        break
                    resp.raise_for_status()
                    if resp.status_code == 200 and existing > 0:
                        existing = 0
                        part_file.unlink(missing_ok=True)

                    rem_len = int(resp.headers.get("Content-Length", "0") or "0")
                    total_bytes = existing + rem_len if rem_len > 0 else 0
                    downloaded = existing
                    mode = "ab" if existing > 0 else "wb"
                    last_ui = 0.0

                    with open(part_file, mode) as f_out:
                        for chunk in resp.iter_content(chunk_size=256 * 1024):
                            if task.cancel_event.is_set():
                                return False
                            if not chunk:
                                continue
                            f_out.write(chunk)
                            downloaded += len(chunk)
                            now = time.monotonic()
                            if now - last_ui >= 0.4:
                                last_ui = now
                                mb = downloaded / (1024 * 1024)
                                if total_bytes > 0:
                                    pct = min((downloaded / total_bytes) * 0.95, 0.95)
                                    self._ui_progress(
                                        task,
                                        pct,
                                        f"Downloading {task.label}: {pct*100:.1f}% ({mb:.1f} MB)",
                                    )
                                else:
                                    self._ui_progress(
                                        task, 0.3, f"Downloading {task.label}: {mb:.1f} MB..."
                                    )
                break
            except Exception:
                if attempt >= 19:
                    raise
                mb = (part_file.stat().st_size / (1024 * 1024)) if part_file.exists() else 0.0
                self._ui_progress(
                    task,
                    0.2,
                    f"Signal buffering — waiting to resume {task.label} ({mb:.1f} MB saved)...",
                )
                time.sleep(min(2.0 * attempt, 10.0))

        if task.cancel_event.is_set() or not part_file.exists() or part_file.stat().st_size < 10240:
            return False

        if task.quality in ("720p", "480p"):
            self._ui_progress(task, 0.97, f"Converting {task.label} to {task.quality}...")
            scale = "scale=-2:720" if task.quality == "720p" else "scale=-2:480"
            crf = "23" if task.quality == "720p" else "25"
            cmd = [
                ffmpeg_bin,
                "-nostdin",
                "-y",
                "-i",
                str(part_file),
                "-vf",
                scale,
                "-c:v",
                "libx264",
                "-preset",
                "veryfast",
                "-crf",
                crf,
                "-c:a",
                "aac",
                "-b:a",
                "128k",
                str(out_mp4),
            ]
            create_flags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
            res = subprocess.run(
                cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, creationflags=create_flags
            )
            ok = res.returncode == 0 and out_mp4.exists() and out_mp4.stat().st_size > 10240
            if ok:
                part_file.unlink(missing_ok=True)
            return ok

        part_file.replace(out_mp4)
        return True

    def _download_one(self, task: DownloadTask):
        out_mp4 = OFFLINE_DIR / f"{task.label}.mp4"
        ffmpeg_bin = _find_ffmpeg(self.app.config_data.get("ffmpeg_path", DEFAULT_FFMPEG))

        if not ffmpeg_bin:
            with self.lock:
                self.failed_tasks[task.task_id] = task
            self._ui_progress(task, -1.0, f"Failed: {task.label} (FFmpeg not found)")
            return

        candidates = _build_server_candidates(
            task.page_url, task.referer, self.app.config_data.get("servers", [])
        )
        last_error = "No working server found."

        for srv_name, candidate_url, candidate_ref in candidates:
            if task.cancel_event.is_set():
                out_mp4.unlink(missing_ok=True)
                return

            try:
                self._ui_progress(task, 0.0, f"Sniffing {task.label} ({srv_name})...")
                direct_url, headers = sniff_stream_url(candidate_url, candidate_ref)
                if task.cancel_event.is_set():
                    out_mp4.unlink(missing_ok=True)
                    return

                ref = (
                    headers.get("Referer")
                    or candidate_ref
                    or "https://ww25.soap2day.day/series/friends-gh93b/"
                )
                origin = headers.get("Origin") or "/".join(ref.split("/")[:3])
                req_headers = {"User-Agent": USER_AGENT, "Referer": ref, "Origin": origin}

                segment_urls, has_encryption, native_variant = _fetch_hls_segments(
                    direct_url, req_headers, task.quality
                )

                if segment_urls and not has_encryption:
                    ok = self._download_segments_resumable(
                        ffmpeg_bin, segment_urls, req_headers, out_mp4, task, native_variant
                    )
                else:
                    ok = self._download_direct_mp4_resumable(
                        ffmpeg_bin, direct_url, req_headers, out_mp4, task
                    )

                if task.cancel_event.is_set():
                    out_mp4.unlink(missing_ok=True)
                    return

                if ok:
                    final_mb = out_mp4.stat().st_size / (1024 * 1024)
                    self._ui_progress(
                        task, 1.0, f"Saved: {task.label}.mp4 ({final_mb:.1f} MB)"
                    )
                    self.app.after(0, self.app.refresh_offline_list)
                    self.app.after(
                        3000, lambda tid=task.task_id: self.app.remove_download_card(tid)
                    )
                    return
            except Exception as exc:
                last_error = re.sub(r"\x1b\[[0-9;]*m", "", str(exc))
                continue

        out_mp4.unlink(missing_ok=True)
        if not task.cancel_event.is_set():
            with self.lock:
                self.failed_tasks[task.task_id] = task
            self._ui_progress(task, -1.0, f"Failed: {task.label} (progress saved — click Retry)")
            self.app.after(
                0,
                lambda e=last_error: messagebox.showerror(
                    "Download Paused / Failed",
                    f"Download interrupted for {task.label}.\nYour downloaded parts are saved—click Retry on the card once your signal stabilizes.\n\nDetails: {e}",
                ),
            )