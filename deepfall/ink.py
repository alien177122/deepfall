"""Ink: annotations drawn over the latest frame (guide mode, ``point``/``circle``/...)."""

from __future__ import annotations

import io
import subprocess
from pathlib import Path

from PIL import Image, ImageDraw

from .config import Config, app_dir
from .frame import Frame

YELLOW = (255, 196, 0, 255)
RED = (255, 59, 48, 255)
BLUE = (10, 132, 255, 255)
INK_FILL = (10, 132, 255, 60)


class Ink:
    def __init__(self, cfg: Config, max_marks: int = 40) -> None:
        self.cfg = cfg
        self.marks: list[tuple] = []
        self.max_marks = max_marks
        self.dir = app_dir() / "ink"
        self.dir.mkdir(parents=True, exist_ok=True)
        self.last_path: Path | None = None
        self._shown_sha: str | None = None

    @property
    def dirty(self) -> bool:
        return bool(self.marks)

    def add(self, kind: str, *args) -> str:
        self.marks.append((kind, *args))
        self.marks = self.marks[-self.max_marks :]
        return f"{kind} {' '.join(str(a) for a in args)}".strip()

    def clear(self) -> str:
        self.marks.clear()
        return "ink cleared"

    def render(self, frame: Frame | None) -> Path | None:
        """Composite the current marks over the frame and save a PNG."""
        if frame is None or not frame.path.exists():
            return None
        with Image.open(frame.path) as base:
            img = base.convert("RGBA")
        overlay = Image.new("RGBA", img.size, (0, 0, 0, 0))
        draw = ImageDraw.Draw(overlay)
        w, h = img.size
        for mark in self.marks:
            kind, *a = mark
            try:
                if kind == "point":
                    x, y = a[0], a[1]
                    label = a[2] if len(a) > 2 else ""
                    r = 14
                    draw.ellipse((x - r, y - r, x + r, y + r), outline=RED, width=4)
                    draw.line((x - r * 2, y, x + r * 2, y), fill=RED, width=3)
                    draw.line((x, y - r * 2, x, y + r * 2), fill=RED, width=3)
                    if label:
                        draw_label(draw, x + r + 8, y - r - 8, label, RED)
                elif kind == "circle":
                    x, y, radius = a[0], a[1], a[2]
                    draw.ellipse((x - radius, y - radius, x + radius, y + radius), outline=YELLOW, width=6)
                elif kind == "arrow":
                    x1, y1, x2, y2 = a[:4]
                    draw.line((x1, y1, x2, y2), fill=YELLOW, width=6)
                    draw_arrowhead(draw, x1, y1, x2, y2, YELLOW)
                elif kind == "highlight":
                    x, y, rw, rh = a[:4]
                    draw.rounded_rectangle((x, y, x + rw, y + rh), radius=10, fill=INK_FILL, outline=BLUE, width=4)
            except Exception:
                continue
        img = Image.alpha_composite(img, overlay).convert("RGB")
        sha = hash(tuple(self.marks)) & 0xFFFFFFFF
        path = self.dir / f"ink-{sha:08x}.png"
        buf = io.BytesIO()
        img.save(buf, format="PNG")
        path.write_bytes(buf.getvalue())
        self.last_path = path
        return path

    def show(self) -> None:
        """In guide mode open the render; skipped when nothing changed."""
        path = self.last_path
        if not path or self.cfg.mode != "guide":
            return
        key = path.name
        if key == self._shown_sha:
            return
        self._shown_sha = key
        try:
            subprocess.Popen(["open", "-g", str(path)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except Exception:
            pass


def draw_arrowhead(draw: ImageDraw.ImageDraw, x1: float, y1: float, x2: float, y2: float, color) -> None:
    import math

    angle = math.atan2(y2 - y1, x2 - x1)
    size = 22
    for spread in (2.6, -2.6):
        draw.line(
            (x2, y2, x2 + size * math.cos(angle + spread), y2 + size * math.sin(angle + spread)),
            fill=color,
            width=6,
        )


def draw_label(draw: ImageDraw.ImageDraw, x: float, y: float, text: str, color) -> None:
    text = text[:60]
    try:
        bbox = draw.textbbox((x, y), text)
        pad = 6
        draw.rounded_rectangle(
            (bbox[0] - pad, bbox[1] - pad, bbox[2] + pad, bbox[3] + pad), radius=6, fill=(0, 0, 0, 200)
        )
    except Exception:
        pass
    draw.text((x, y), text, fill=color)
