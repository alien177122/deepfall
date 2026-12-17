"""Display geometry: screenshot pixels <-> macOS screen points.

Freefall's grammar is in screenshot pixels; CoreGraphics events are in points.
On a Retina display the two differ by the backing scale factor, so every action
goes through :meth:`Geometry.to_points`.
"""

from __future__ import annotations

import subprocess
from dataclasses import dataclass


def _quartz():
    try:
        import Quartz  # type: ignore

        return Quartz
    except Exception:  # pragma: no cover - depends on the machine
        return None


@dataclass(frozen=True)
class Geometry:
    pixel_width: int
    pixel_height: int
    point_width: float
    point_height: float
    origin_x: float = 0.0
    origin_y: float = 0.0

    @property
    def scale(self) -> float:
        if self.point_width <= 0:
            return 1.0
        return max(1.0, self.pixel_width / self.point_width)

    def to_points(self, x: float, y: float) -> tuple[float, float]:
        return (self.origin_x + x / self.scale, self.origin_y + y / self.scale)

    def to_pixels(self, x: float, y: float) -> tuple[float, float]:
        return ((x - self.origin_x) * self.scale, (y - self.origin_y) * self.scale)

    def clamp_pixels(self, x: float, y: float) -> tuple[float, float]:
        x = min(max(float(x), 0.0), float(self.pixel_width - 1))
        y = min(max(float(y), 0.0), float(self.pixel_height - 1))
        return x, y

    def describe(self) -> str:
        return (
            f"{self.pixel_width}x{self.pixel_height}px "
            f"({self.point_width:.0f}x{self.point_height:.0f}pt, scale {self.scale:.1f})"
        )


def _main_display_points() -> tuple[float, float, float, float] | None:
    q = _quartz()
    if q is None:
        return None
    try:
        bounds = q.CGDisplayBounds(q.CGMainDisplayID())
        return (
            float(bounds.origin.x),
            float(bounds.origin.y),
            float(bounds.size.width),
            float(bounds.size.height),
        )
    except Exception:  # pragma: no cover
        return None


def _desktop_bounds_osascript() -> tuple[float, float, float, float] | None:
    """Fallback without pyobjc: Finder reports the desktop in points."""
    script = 'tell application "Finder" to get bounds of window of desktop'
    try:
        out = subprocess.run(
            ["osascript", "-e", script], capture_output=True, text=True, timeout=4
        ).stdout.strip()
        parts = [float(p) for p in out.replace(" ", "").split(",")]
        if len(parts) == 4:
            left, top, right, bottom = parts
            return left, top, right - left, bottom - top
    except Exception:
        return None
    return None


def detect_geometry(pixel_width: int, pixel_height: int) -> Geometry:
    points = _main_display_points() or _desktop_bounds_osascript()
    if not points:
        return Geometry(pixel_width, pixel_height, float(pixel_width), float(pixel_height))
    ox, oy, w, h = points
    # A capture of the whole screen is wider than one display only in
    # multi-display setups; in that case keep the scale honest and use origin 0.
    if w <= 0 or h <= 0:
        return Geometry(pixel_width, pixel_height, float(pixel_width), float(pixel_height))
    return Geometry(pixel_width, pixel_height, w, h, ox, oy)


def cursor_position() -> tuple[float, float] | None:
    """Pointer position in screen points."""
    q = _quartz()
    if q is None:
        return None
    try:
        loc = q.CGEventGetLocation(q.CGEventCreate(None))
        return float(loc.x), float(loc.y)
    except Exception:  # pragma: no cover
        return None
