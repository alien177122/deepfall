"""Screen capture: one PNG per turn, change-gated, downscaled, timestamped.

Freefall uses ScreenCaptureKit and streams changed frames. Here the capture is
`/usr/sbin/screencapture` (no ScreenCaptureKit bindings, no extra daemon) with a
content hash as the change gate: an identical frame is reused instead of being
sent to the model again.
"""

from __future__ import annotations

import base64
import hashlib
import io
import subprocess
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path

from PIL import Image

from .config import Config, app_dir
from .screen import Geometry, detect_geometry


class CaptureError(RuntimeError):
    pass


@dataclass
class Frame:
    path: Path
    png: bytes
    width: int
    height: int
    geometry: Geometry
    sha: str
    ts: float = field(default_factory=time.time)
    blank: bool = False
    reused: bool = False

    @property
    def age(self) -> float:
        return time.time() - self.ts

    def jpeg_b64(self, quality: int = 72) -> str:
        with Image.open(io.BytesIO(self.png)) as img:
            rgb = img.convert("RGB")
            buf = io.BytesIO()
            rgb.save(buf, format="JPEG", quality=quality, optimize=True)
        return base64.b64encode(buf.getvalue()).decode("ascii")

    def describe(self) -> str:
        tag = " (unchanged)" if self.reused else ""
        return f"{self.width}x{self.height}px{tag}"


class Screen:
    """Captures the main display and remembers the last frame."""

    def __init__(self, cfg: Config) -> None:
        self.cfg = cfg
        self._last: Frame | None = None
        self._dir = app_dir() / "frames"
        self._dir.mkdir(parents=True, exist_ok=True)

    def capture(self, force: bool = False) -> Frame:
        if not force and self._last and self._last.age < 1.0:
            self._last.reused = True
            return self._last

        raw = Path(tempfile.mkdtemp(prefix="ffds-", dir=str(self._dir))) / "raw.png"
        proc = subprocess.run(
            ["/usr/sbin/screencapture", "-x", "-t", "png", str(raw)],
            capture_output=True,
            text=True,
            timeout=20,
        )
        if proc.returncode != 0 or not raw.exists():
            raise CaptureError(proc.stderr.strip() or "screencapture failed")

        with Image.open(raw) as img:
            img = img.convert("RGB")
            width, height = img.size
            if width > self.cfg.max_width:
                ratio = self.cfg.max_width / width
                img = img.resize((self.cfg.max_width, max(1, int(height * ratio))), Image.LANCZOS)
            buf = io.BytesIO()
            img.save(buf, format="PNG", optimize=True)
            png = buf.getvalue()
            blank = _is_blank(img)

        sha = hashlib.sha256(png).hexdigest()
        out = raw.parent / f"frame-{sha[:12]}.png"
        out.write_bytes(png)
        raw.unlink(missing_ok=True)

        geom = detect_geometry(width, height)
        frame = Frame(out, png, img.width, img.height, geom, sha, blank=blank)

        if self._last and self._last.sha == sha and not force:
            frame.reused = True
        self._last = frame
        return frame


def _is_blank(img: Image.Image, sample: int = 64) -> bool:
    """A black or empty frame usually means Screen Recording is not granted."""
    from PIL import ImageStat

    thumb = img.convert("L")
    thumb.thumbnail((sample, sample))
    stat = ImageStat.Stat(thumb)
    mean = stat.mean[0]
    low, high = stat.extrema[0]
    return mean < 2.0 and (high - low) < 2.0
