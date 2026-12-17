"""Mouse and keyboard on macOS through CoreGraphics, with an AppleScript fallback.

Coordinates arriving here are screenshot pixels; :class:`MacInput` converts them
to screen points. Nothing is posted in ``dry-run`` or ``guide`` mode - the caller
decides that, but the guard is repeated here so a bug cannot click by accident.
"""

from __future__ import annotations

import subprocess
import time

from .config import Config
from .screen import Geometry


def _quartz():
    try:
        import Quartz  # type: ignore

        return Quartz
    except Exception:  # pragma: no cover - depends on the machine
        return None


KEYCODES: dict[str, int] = {
    "a": 0, "s": 1, "d": 2, "f": 3, "h": 4, "g": 5, "z": 6, "x": 7, "c": 8, "v": 9,
    "b": 11, "q": 12, "w": 13, "e": 14, "r": 15, "y": 16, "t": 17,
    "1": 18, "2": 19, "3": 20, "4": 21, "6": 22, "5": 23, "=": 24, "9": 25, "7": 26,
    "-": 27, "8": 28, "0": 29, "]": 30, "o": 31, "u": 32, "[": 33, "i": 34, "p": 35,
    "return": 36, "enter": 36, "l": 37, "j": 38, "'": 39, "k": 40, ";": 41, "\\": 42,
    ",": 43, "/": 44, "n": 45, "m": 46, ".": 47, "tab": 48, "space": 49, "`": 50,
    "delete": 51, "backspace": 51, "escape": 53, "esc": 53,
    "f1": 122, "f2": 120, "f3": 99, "f4": 118, "f5": 96, "f6": 97, "f7": 98,
    "f8": 100, "f9": 101, "f10": 109, "f11": 103, "f12": 111,
    "left": 123, "right": 124, "down": 125, "up": 126,
    "home": 115, "end": 119, "pageup": 116, "pagedown": 121, "forwarddelete": 117,
}

MODIFIERS = {
    "cmd": "cmd", "command": "cmd", "⌘": "cmd",
    "shift": "shift", "⇧": "shift",
    "alt": "alt", "option": "alt", "opt": "alt", "⌥": "alt",
    "ctrl": "ctrl", "control": "ctrl", "⌃": "ctrl",
}


class InputError(RuntimeError):
    pass


class MacInput:
    def __init__(self, cfg: Config, geometry: Geometry) -> None:
        self.cfg = cfg
        self.geometry = geometry
        self.q = _quartz()
        self._posted = 0

    # -- capability -------------------------------------------------------
    @property
    def active(self) -> bool:
        """True when events may actually be posted."""
        return self.cfg.mode in ("drive", "background")

    @property
    def available(self) -> bool:
        return self.q is not None

    def require(self) -> None:
        if self.q is None:
            raise InputError(
                "pyobjc is missing: pip install 'deepfall[macos]' (pointer control needs it)"
            )

    # -- helpers ----------------------------------------------------------
    def _point(self, x: float, y: float):
        q = self.q
        px, py = self.geometry.clamp_pixels(x, y)
        sx, sy = self.geometry.to_points(px, py)
        return q.CGPointMake(sx, sy)

    def _post(self, event) -> None:
        self.q.CGEventPost(self.q.kCGHIDEventTap, event)
        self._posted += 1

    def _mouse(self, etype: str, point, button: str = "left", clicks: int = 1):
        q = self.q
        btn = {
            "left": q.kCGMouseButtonLeft,
            "right": q.kCGMouseButtonRight,
            "middle": q.kCGMouseButtonCenter,
        }[button]
        event = q.CGEventCreateMouseEvent(None, getattr(q, etype), point, btn)
        if clicks > 1:
            q.CGEventSetIntegerValueField(event, q.kCGMouseEventClickState, clicks)
        return event

    def _flags(self, mods: list[str]) -> int:
        q = self.q
        flags = 0
        for mod in mods:
            flags |= {
                "cmd": q.kCGEventFlagMaskCommand,
                "shift": q.kCGEventFlagMaskShift,
                "alt": q.kCGEventFlagMaskAlternate,
                "ctrl": q.kCGEventFlagMaskControl,
            }[mod]
        return flags

    # -- pointer ----------------------------------------------------------
    def move(self, x: float, y: float) -> str:
        if not self.active:
            return f"would move to {int(x)},{int(y)}"
        self.require()
        self._post(self._mouse("kCGEventMouseMoved", self._point(x, y)))
        return f"moved to {int(x)},{int(y)}"

    def click(self, x: float, y: float, button: str = "left", count: int = 1) -> str:
        if not self.active:
            return f"would {button} click x{count} at {int(x)},{int(y)}"
        self.require()
        point = self._point(x, y)
        down = {"left": "kCGEventLeftMouseDown", "right": "kCGEventRightMouseDown", "middle": "kCGEventOtherMouseDown"}[button]
        up = {"left": "kCGEventLeftMouseUp", "right": "kCGEventRightMouseUp", "middle": "kCGEventOtherMouseUp"}[button]
        self._post(self._mouse("kCGEventMouseMoved", point))
        for n in range(1, count + 1):
            self._post(self._mouse(down, point, button, n))
            self._post(self._mouse(up, point, button, n))
            time.sleep(0.02)
        return f"{button} click x{count} at {int(x)},{int(y)}"

    def drag(self, x1: float, y1: float, x2: float, y2: float, duration: float = 0.35) -> str:
        if not self.active:
            return f"would drag {int(x1)},{int(y1)} -> {int(x2)},{int(y2)}"
        self.require()
        start, end = self._point(x1, y1), self._point(x2, y2)
        self._post(self._mouse("kCGEventLeftMouseDown", start))
        steps = max(6, int(duration / 0.02))
        for i in range(1, steps + 1):
            t = i / steps
            mid = self.q.CGPointMake(start.x + (end.x - start.x) * t, start.y + (end.y - start.y) * t)
            self._post(self._mouse("kCGEventLeftMouseDragged", mid))
            time.sleep(0.02)
        self._post(self._mouse("kCGEventLeftMouseUp", end))
        return f"dragged {int(x1)},{int(y1)} -> {int(x2)},{int(y2)}"

    def scroll(self, x: float, y: float, dx: float, dy: float) -> str:
        if not self.active:
            return f"would scroll dx={dx} dy={dy} at {int(x)},{int(y)}"
        self.require()
        q = self.q
        event = q.CGEventCreateScrollWheelEvent(None, q.kCGScrollEventUnitPixel, 2, int(dy), int(dx))
        q.CGEventSetLocation(event, self._point(x, y))
        self._post(event)
        return f"scrolled dx={int(dx)} dy={int(dy)}"

    def hold_mouse(self, button: str = "left") -> str:
        if not self.active:
            return f"would hold {button} button"
        self.require()
        pos = self._point(*self._cursor_pixels())
        name = {"left": "kCGEventLeftMouseDown", "right": "kCGEventRightMouseDown", "middle": "kCGEventOtherMouseDown"}[button]
        self._post(self._mouse(name, pos, button))
        return f"holding {button}"

    def release_mouse(self, button: str = "left") -> str:
        if not self.active:
            return f"would release {button} button"
        self.require()
        pos = self._point(*self._cursor_pixels())
        name = {"left": "kCGEventLeftMouseUp", "right": "kCGEventRightMouseUp", "middle": "kCGEventOtherMouseUp"}[button]
        self._post(self._mouse(name, pos, button))
        return f"released {button}"

    def _cursor_pixels(self) -> tuple[float, float]:
        if self.q is None:
            return self.geometry.pixel_width / 2, self.geometry.pixel_height / 2
        loc = self.q.CGEventGetLocation(self.q.CGEventCreate(None))
        scale = self.geometry.scale
        return (loc.x - self.geometry.origin_x) * scale, (loc.y - self.geometry.origin_y) * scale

    # -- keyboard ---------------------------------------------------------
    def type_text(self, text: str) -> str:
        if not self.active:
            return f"would type {text!r}"
        self.require()
        q = self.q
        chunk = 20
        for start in range(0, len(text), chunk):
            piece = text[start : start + chunk]
            for down in (True, False):
                event = q.CGEventCreateKeyboardEvent(None, 0, down)
                q.CGEventKeyboardSetUnicodeString(event, len(piece), piece)
                self._post(event)
            time.sleep(0.01)
        return f"typed {len(text)} chars"

    def press(self, combo: str) -> str:
        if not self.active:
            return f"would press {combo}"
        parts = [p.strip().lower() for p in combo.replace("+", " ").split() if p.strip()]
        if not parts:
            raise InputError("empty key combo")
        mods = [MODIFIERS[p] for p in parts[:-1] if p in MODIFIERS]
        key = parts[-1]
        if key in MODIFIERS:
            mods.append(MODIFIERS[key])
            key = ""
        if self.q is None:
            return self._press_applescript(combo)
        code = KEYCODES.get(key)
        if code is None:
            if len(key) == 1:
                return self.type_text(key)
            raise InputError(f"unknown key: {key}")
        q = self.q
        flags = self._flags(mods)
        for down in (True, False):
            event = q.CGEventCreateKeyboardEvent(None, code, down)
            if flags:
                q.CGEventSetFlags(event, flags)
            self._post(event)
            time.sleep(0.01)
        return f"pressed {combo}"

    def key_down(self, key: str) -> str:
        return self._key_state(key, True)

    def key_up(self, key: str) -> str:
        return self._key_state(key, False)

    def _key_state(self, key: str, down: bool) -> str:
        if not self.active:
            return f"would {'hold' if down else 'release'} {key}"
        self.require()
        code = KEYCODES.get(key.lower())
        if code is None:
            raise InputError(f"unknown key: {key}")
        self._post(self.q.CGEventCreateKeyboardEvent(None, code, down))
        return f"{'held' if down else 'released'} {key}"

    def _press_applescript(self, combo: str) -> str:
        parts = [p.strip().lower() for p in combo.replace("+", " ").split() if p.strip()]
        mods = [p for p in parts[:-1] if p in MODIFIERS]
        key = parts[-1]
        using = ""
        if mods:
            names = {"cmd": "command down", "shift": "shift down", "alt": "option down", "ctrl": "control down"}
            using = " using {" + ", ".join(names[m] for m in mods) + "}"
        script = f'tell application "System Events" to keystroke "{key}"{using}'
        subprocess.run(["osascript", "-e", script], capture_output=True, timeout=10)
        return f"pressed {combo} (AppleScript)"
