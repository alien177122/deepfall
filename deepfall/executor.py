"""Command executor: turns parsed grammar lines into macOS actions (or simulations)."""

from __future__ import annotations

import shutil
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path

from PIL import Image

from .ax import Accessibility
from .config import Config, app_dir
from .events import EventLog
from .frame import Frame
from .grammar import Command
from .ink import Ink
from .macinput import MacInput


@dataclass
class Outcome:
    ok: bool
    message: str
    done: bool = False
    skipped: bool = False

    def __str__(self) -> str:
        return self.message


class Executor:
    def __init__(
        self,
        cfg: Config,
        log: EventLog,
        *,
        mac: MacInput | None = None,
        ax: Accessibility | None = None,
        ink: Ink | None = None,
    ) -> None:
        self.cfg = cfg
        self.log = log
        self.mac = mac
        self.ax = ax
        self.ink = ink
        self.scratch: list[str] = []
        self.tasks: dict[str, str] = {}
        self.frame: Frame | None = None
        self.speaker: bool = shutil.which("say") is not None
        self._say_proc: subprocess.Popen | None = None
        self.crops = app_dir() / "crops"
        self.crops.mkdir(parents=True, exist_ok=True)

    def set_frame(self, frame: Frame | None) -> None:
        self.frame = frame

    @property
    def geometry(self):
        return self.frame.geometry if self.frame else None

    def center(self) -> tuple[float, float]:
        g = self.geometry
        if g:
            return g.pixel_width / 2, g.pixel_height / 2
        return 720.0, 450.0

    # -- main entry -----------------------------------------------------------
    def execute(self, cmd: Command) -> Outcome:
        handler = getattr(self, f"_do_{cmd.kind}", None)
        if handler is None:
            return Outcome(False, f"no handler for {cmd.kind}")
        try:
            return handler(cmd)
        except Exception as exc:  # keep the loop alive; tell the planner what happened
            return Outcome(False, f"{cmd.kind} failed: {exc}")

    # -- pointer ---------------------------------------------------------------
    def _do_move(self, cmd: Command) -> Outcome:
        x, y = cmd.args
        return Outcome(True, self.mac.move(x, y) if self.mac else f"would move to {int(x)},{int(y)}")

    def _do_click(self, cmd: Command) -> Outcome:
        x, y, button, count = cmd.args
        if not self.mac:
            return Outcome(True, f"would {button} click x{count} at {int(x)},{int(y)}")
        return Outcome(True, self.mac.click(x, y, button, count))

    def _do_double(self, cmd: Command) -> Outcome:
        x, y = cmd.args
        if not self.mac:
            return Outcome(True, f"would double click at {int(x)},{int(y)}")
        return Outcome(True, self.mac.click(x, y, "left", 2))

    def _do_drag(self, cmd: Command) -> Outcome:
        x1, y1, x2, y2 = cmd.args
        if not self.mac:
            return Outcome(True, f"would drag {int(x1)},{int(y1)} -> {int(x2)},{int(y2)}")
        return Outcome(True, self.mac.drag(x1, y1, x2, y2))

    def _do_scroll(self, cmd: Command) -> Outcome:
        x, y, dx, dy = cmd.args
        if not self.mac:
            return Outcome(True, f"would scroll dx={int(dx)} dy={int(dy)} at {int(x)},{int(y)}")
        return Outcome(True, self.mac.scroll(x, y, dx, dy))

    def _do_hold_mouse(self, cmd: Command) -> Outcome:
        button = cmd.args[0] if cmd.args else "left"
        if not self.mac:
            return Outcome(True, f"would hold {button} button")
        return Outcome(True, self.mac.hold_mouse(button))

    def _do_release_mouse(self, cmd: Command) -> Outcome:
        button = cmd.args[0] if cmd.args else "left"
        if not self.mac:
            return Outcome(True, f"would release {button} button")
        return Outcome(True, self.mac.release_mouse(button))

    # -- keyboard ---------------------------------------------------------------
    def _do_type(self, cmd: Command) -> Outcome:
        text = cmd.args[0]
        if not self.mac:
            return Outcome(True, f"would type {text!r}")
        return Outcome(True, self.mac.type_text(text))

    def _do_press(self, cmd: Command) -> Outcome:
        combo = cmd.args[0]
        if not self.mac:
            return Outcome(True, f"would press {combo}")
        return Outcome(True, self.mac.press(combo))

    def _do_hold(self, cmd: Command) -> Outcome:
        key = cmd.args[0]
        if not self.mac:
            return Outcome(True, f"would hold {key}")
        return Outcome(True, self.mac.key_down(key))

    def _do_release(self, cmd: Command) -> Outcome:
        key = cmd.args[0]
        if not self.mac:
            return Outcome(True, f"would release {key}")
        return Outcome(True, self.mac.key_up(key))

    # -- elements ---------------------------------------------------------------
    def _ax_ready(self) -> Accessibility:
        if self.ax is None or not self.ax.available:
            raise RuntimeError("accessibility is unavailable (install deepfall[macos]); use pixels")
        return self.ax

    def _do_press_ref(self, cmd: Command) -> Outcome:
        index = cmd.args[0]
        ax = self._ax_ready()
        if self.cfg.mode not in ("drive", "background"):
            el = ax.element(index)
            if el is None:
                return Outcome(False, f"no element #{index}")
            return Outcome(True, f"would press #{index} {el.label()}")
        return Outcome(True, ax.press(index))

    def _do_focus_ref(self, cmd: Command) -> Outcome:
        index = cmd.args[0]
        ax = self._ax_ready()
        if self.cfg.mode not in ("drive", "background"):
            el = ax.element(index)
            if el is None:
                return Outcome(False, f"no element #{index}")
            return Outcome(True, f"would focus #{index} {el.label()}")
        return Outcome(True, ax.focus(index))

    def _do_type_ref(self, cmd: Command) -> Outcome:
        index, text = cmd.args
        ax = self._ax_ready()
        if self.cfg.mode not in ("drive", "background"):
            el = ax.element(index)
            if el is None:
                return Outcome(False, f"no element #{index}")
            return Outcome(True, f"would type into #{index}: {text!r}")
        if not ax.set_text(index, text):
            ax.focus(index)
            return self._do_type(Command("type", (text,), raw=cmd.raw))
        return Outcome(True, f"typed into #{index}")

    def _ax_pixel(self, index: int) -> tuple[float, float] | None:
        ax = self.ax
        g = self.geometry
        if ax is None or g is None:
            return None
        pts = ax.frame_points(index)
        if pts is None:
            return None
        return g.to_pixels(*pts)

    # -- apps and timing ----------------------------------------------------------
    def _do_wait(self, cmd: Command) -> Outcome:
        ms = min(int(cmd.args[0]), 10_000)
        if self.cfg.mode in ("drive", "background"):
            time.sleep(ms / 1000.0)
        return Outcome(True, f"waited {ms}ms")

    def _do_open(self, cmd: Command) -> Outcome:
        target = str(cmd.args[0])
        if self.cfg.mode not in ("drive", "background"):
            return Outcome(True, f"would open {target!r}")
        proc = subprocess.run(["open", target], capture_output=True, text=True, timeout=15)
        if proc.returncode != 0:
            return Outcome(False, f"open failed: {proc.stderr.strip()[:160]}")
        return Outcome(True, f"opened {target!r}")

    def _do_inspect(self, cmd: Command) -> Outcome:
        x, y, w, h = (int(v) for v in cmd.args)
        if self.frame is None:
            return Outcome(False, "no frame to inspect")
        with Image.open(self.frame.path) as img:
            box = (max(0, x), max(0, y), max(0, x + w), max(0, y + h))
            crop = img.crop(box)
            out = self.crops / f"crop-{int(time.time() * 1000)}.png"
            crop.save(out)
        return Outcome(True, f"crop saved to {out} ({crop.width}x{crop.height})")

    # -- talk and state ------------------------------------------------------------
    def _do_say(self, cmd: Command) -> Outcome:
        text = cmd.args[0]
        self.log.emit("say", text)
        if self.cfg.speak and self.cfg.mode in ("drive", "background", "guide") and self.speaker:
            self._say_proc = subprocess.Popen(["say", text], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return Outcome(True, f"said {text!r}")

    def _do_note(self, cmd: Command) -> Outcome:
        text = cmd.args[0]
        self.scratch.append(text)
        return Outcome(True, f"note saved: {text}")

    def _do_task_add(self, cmd: Command) -> Outcome:
        title = cmd.args[0]
        task_id = f"t{len(self.tasks) + 1}"
        self.tasks[task_id] = title
        return Outcome(True, f"task {task_id}: {title}")

    def _do_task_activate(self, cmd: Command) -> Outcome:
        task_id = cmd.args[0]
        if task_id not in self.tasks:
            return Outcome(False, f"no task {task_id}")
        self.tasks["active"] = task_id
        return Outcome(True, f"active task {task_id}: {self.tasks.get(task_id, '')}")

    def _do_task_done(self, cmd: Command) -> Outcome:
        task_id = cmd.args[0]
        title = self.tasks.pop(task_id, None)
        if title is None:
            return Outcome(False, f"no task {task_id}")
        return Outcome(True, f"task {task_id} done: {title}")

    def _do_done(self, cmd: Command) -> Outcome:
        summary = cmd.args[0] if cmd.args else ""
        return Outcome(True, summary or "done", done=True)

    # -- ink ------------------------------------------------------------------------
    def _do_point(self, cmd: Command) -> Outcome:
        label = cmd.target_label
        if "ref" in cmd.meta:
            pts = self._ax_pixel(cmd.meta["ref"])
            if pts is None:
                return Outcome(False, f"no element #{cmd.meta['ref']}")
            x, y = pts
        elif len(cmd.args) >= 2:
            x, y = cmd.args[0], cmd.args[1]
        else:
            return Outcome(False, "point needs coordinates or #N")
        if self.ink is None:
            return Outcome(True, f"point {int(x)},{int(y)} {label}".strip())
        self.ink.add("point", x, y, label)
        return Outcome(True, f"pointed at {int(x)},{int(y)}" + (f" ({label})" if label else ""))

    def _do_circle(self, cmd: Command) -> Outcome:
        x, y, r = cmd.args
        if self.ink is None:
            return Outcome(True, f"would circle {int(x)},{int(y)} r={int(r)}")
        self.ink.add("circle", x, y, r)
        return Outcome(True, f"circled {int(x)},{int(y)} r={int(r)}")

    def _do_arrow(self, cmd: Command) -> Outcome:
        x1, y1, x2, y2 = cmd.args
        if self.ink is None:
            return Outcome(True, f"would draw arrow {int(x1)},{int(y1)} -> {int(x2)},{int(y2)}")
        self.ink.add("arrow", x1, y1, x2, y2)
        return Outcome(True, f"arrow {int(x1)},{int(y1)} -> {int(x2)},{int(y2)}")

    def _do_highlight(self, cmd: Command) -> Outcome:
        x, y, w, h = cmd.args
        if self.ink is None:
            return Outcome(True, f"would highlight {int(x)},{int(y)} {int(w)}x{int(h)}")
        self.ink.add("highlight", x, y, w, h)
        return Outcome(True, f"highlighted {int(x)},{int(y)} {int(w)}x{int(h)}")

    def _do_clear(self, cmd: Command) -> Outcome:
        if self.ink is None:
            return Outcome(True, "ink cleared")
        return Outcome(True, self.ink.clear())
