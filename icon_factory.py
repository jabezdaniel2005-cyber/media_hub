import math
from pathlib import Path
import customtkinter as ctk
from PIL import Image, ImageDraw

from config_manager import BASE_DIR

ICONS_DIR = BASE_DIR / "assets" / "icons"
_CTK_ICON_CACHE: dict[tuple[str, int], ctk.CTkImage] = {}


def _new_canvas(scale: int = 4, base: int = 24) -> tuple[Image.Image, ImageDraw.ImageDraw, int]:
    sz = base * scale
    img = Image.new("RGBA", (sz, sz), (0, 0, 0, 0))
    return img, ImageDraw.Draw(img), sz


def _finish(img: Image.Image, out_path: Path, size: int = 24):
    small = img.resize((size, size), Image.Resampling.LANCZOS)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    small.save(out_path, "PNG")


def _draw_home(path: Path, color: str, filled: bool):
    img, d, s = _new_canvas()
    roof = [(s * 0.5, s * 0.14), (s * 0.14, s * 0.46), (s * 0.86, s * 0.46)]
    body = [s * 0.22, s * 0.42, s * 0.78, s * 0.86]
    if filled:
        d.polygon(roof, fill=color)
        d.rounded_rectangle(body, radius=s * 0.1, fill=color)
        # Inner dark play triangle like Loklok Home icon
        tri = [(s * 0.44, s * 0.53), (s * 0.44, s * 0.75), (s * 0.63, s * 0.64)]
        d.polygon(tri, fill=(15, 23, 42, 255))
    else:
        w = int(s * 0.08)
        d.line([roof[1], roof[0], roof[2]], fill=color, width=w, joint="curve")
        d.rounded_rectangle(body, radius=s * 0.1, outline=color, width=w)
    _finish(img, path)


def _draw_download(path: Path, color: str, filled: bool):
    img, d, s = _new_canvas()
    w = int(s * (0.10 if filled else 0.08))
    # Shaft + Arrowhead
    d.line([(s * 0.5, s * 0.16), (s * 0.5, s * 0.64)], fill=color, width=w)
    d.line(
        [(s * 0.30, s * 0.46), (s * 0.5, s * 0.66), (s * 0.70, s * 0.46)],
        fill=color,
        width=w,
        joint="curve",
    )
    # Bottom tray
    d.line(
        [(s * 0.18, s * 0.66), (s * 0.18, s * 0.84), (s * 0.82, s * 0.84), (s * 0.82, s * 0.66)],
        fill=color,
        width=w,
        joint="curve",
    )
    _finish(img, path)


def _draw_user(path: Path, color: str, filled: bool):
    img, d, s = _new_canvas()
    w = int(s * 0.08)
    head = [s * 0.34, s * 0.18, s * 0.66, s * 0.50]
    shoulders = [s * 0.18, s * 0.56, s * 0.82, s * 0.96]
    if filled:
        d.ellipse(head, fill=color)
        d.pieslice(shoulders, start=180, end=360, fill=color)
    else:
        d.ellipse(head, outline=color, width=w)
        d.arc(shoulders, start=185, end=355, fill=color, width=w)
    _finish(img, path)


def _draw_search(path: Path, color: str):
    img, d, s = _new_canvas()
    w = int(s * 0.085)
    d.ellipse([s * 0.16, s * 0.16, s * 0.68, s * 0.68], outline=color, width=w)
    d.line([(s * 0.61, s * 0.61), (s * 0.85, s * 0.85)], fill=color, width=w)
    _finish(img, path)


def _draw_categories(path: Path, color: str):
    img, d, s = _new_canvas()
    w = int(s * 0.075)
    rows = [(0.26, 0.36), (0.50, 0.68), (0.74, 0.44)]
    for y_r, knob_x in rows:
        y = s * y_r
        d.line([(s * 0.16, y), (s * 0.84, y)], fill=color, width=w)
        r = s * 0.08
        kx = s * knob_x
        d.ellipse([kx - r, y - r, kx + r, y + r], fill=color)
    _finish(img, path)


def _draw_refresh(path: Path, color: str):
    img, d, s = _new_canvas()
    w = int(s * 0.085)
    box = [s * 0.18, s * 0.18, s * 0.82, s * 0.82]
    d.arc(box, start=35, end=325, fill=color, width=w)
    # Arrowhead at top-right
    d.polygon(
        [(s * 0.84, s * 0.22), (s * 0.84, s * 0.42), (s * 0.65, s * 0.34)],
        fill=color,
    )
    _finish(img, path)


def _draw_folder(path: Path, color: str):
    img, d, s = _new_canvas()
    tab = [s * 0.14, s * 0.22, s * 0.48, s * 0.42]
    body = [s * 0.14, s * 0.32, s * 0.86, s * 0.80]
    d.rounded_rectangle(tab, radius=s * 0.06, fill=color)
    d.rounded_rectangle(body, radius=s * 0.08, fill=color)
    _finish(img, path)


def _draw_history(path: Path, color: str):
    img, d, s = _new_canvas()
    w = int(s * 0.08)
    d.arc([s * 0.16, s * 0.16, s * 0.84, s * 0.84], start=35, end=330, fill=color, width=w)
    d.line([(s * 0.50, s * 0.30), (s * 0.50, s * 0.52), (s * 0.66, s * 0.60)], fill=color, width=w)
    _finish(img, path)


def _draw_settings(path: Path, color: str):
    img, d, s = _new_canvas()
    cx, cy = s * 0.5, s * 0.5
    for i in range(8):
        ang = math.radians(i * 45)
        x1 = cx + math.cos(ang) * s * 0.24
        y1 = cy + math.sin(ang) * s * 0.24
        x2 = cx + math.cos(ang) * s * 0.37
        y2 = cy + math.sin(ang) * s * 0.37
        d.line([(x1, y1), (x2, y2)], fill=color, width=int(s * 0.11))
    d.ellipse([s * 0.24, s * 0.24, s * 0.76, s * 0.76], fill=color)
    d.ellipse([s * 0.38, s * 0.38, s * 0.62, s * 0.62], fill=(15, 23, 42, 255))
    _finish(img, path)


def _draw_play(path: Path, color: str):
    img, d, s = _new_canvas()
    d.polygon([(s * 0.28, s * 0.20), (s * 0.28, s * 0.80), (s * 0.80, s * 0.50)], fill=color)
    _finish(img, path)


def _draw_back(path: Path, color: str):
    img, d, s = _new_canvas()
    w = int(s * 0.09)
    d.line(
        [(s * 0.64, s * 0.20), (s * 0.34, s * 0.50), (s * 0.64, s * 0.80)],
        fill=color,
        width=w,
        joint="curve",
    )
    _finish(img, path)


def ensure_default_icons():
    ICONS_DIR.mkdir(parents=True, exist_ok=True)
    mint = "#10B981"
    slate = "#94A3B8"
    white = "#F8FAFC"
    amber = "#F59E0B"

    generators = {
        "home_active.png": lambda p: _draw_home(p, mint, True),
        "home_inactive.png": lambda p: _draw_home(p, slate, False),
        "download_active.png": lambda p: _draw_download(p, mint, True),
        "download_inactive.png": lambda p: _draw_download(p, slate, False),
        "user_active.png": lambda p: _draw_user(p, mint, True),
        "user_inactive.png": lambda p: _draw_user(p, slate, False),
        "search.png": lambda p: _draw_search(p, white),
        "categories.png": lambda p: _draw_categories(p, white),
        "refresh.png": lambda p: _draw_refresh(p, white),
        "folder.png": lambda p: _draw_folder(p, amber),
        "history.png": lambda p: _draw_history(p, mint),
        "settings.png": lambda p: _draw_settings(p, white),
        "play.png": lambda p: _draw_play(p, white),
        "back.png": lambda p: _draw_back(p, white),
    }

    for fname, fn in generators.items():
        fpath = ICONS_DIR / fname
        if not fpath.exists():
            fn(fpath)


def get_icon(name: str, size: int = 22) -> ctk.CTkImage:
    ensure_default_icons()
    key = (name, size)
    if key not in _CTK_ICON_CACHE:
        fpath = ICONS_DIR / f"{name}.png"
        pil_img = Image.open(fpath).convert("RGBA")
        _CTK_ICON_CACHE[key] = ctk.CTkImage(light_image=pil_img, dark_image=pil_img, size=(size, size))
    return _CTK_ICON_CACHE[key]