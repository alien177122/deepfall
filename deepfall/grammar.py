"""The command grammar: one command per line, in screenshot pixels.

Identical in spirit to Freefall's grammar so a model trained on either reads the
same text. Parsing is strict on purpose: anything that is not a command is
prose and gets skipped, never executed.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

_NUM = r"-?\d+(?:\.\d+)?"
_QUOTED = r'"((?:[^"\\]|\\.)*)"'

ACTING = {
    "move", "click", "double", "drag", "scroll", "type", "press", "hold", "release",
    "hold_mouse", "release_mouse", "open", "press_ref", "type_ref", "focus_ref",
}
INK = {"point", "circle", "arrow", "highlight", "clear"}


class GrammarError(ValueError):
    pass


@dataclass
class Command:
    kind: str
    args: tuple = ()
    raw: str = ""
    meta: dict = field(default_factory=dict)

    @property
    def acts(self) -> bool:
        return self.kind in ACTING

    @property
    def draws(self) -> bool:
        return self.kind in INK

    @property
    def target_label(self) -> str:
        return str(self.meta.get("label", ""))

    def __str__(self) -> str:
        return self.raw or self.kind


def _unescape(text: str) -> str:
    out, i = [], 0
    while i < len(text):
        ch = text[i]
        if ch == "\\" and i + 1 < len(text):
            nxt = text[i + 1]
            out.append({"n": "\n", "t": "\t", '"': '"', "\\": "\\"}.get(nxt, nxt))
            i += 2
            continue
        out.append(ch)
        i += 1
    return "".join(out)


def _num(value: str) -> float:
    return float(value)


def _int(value: str) -> int:
    return int(round(float(value)))


def _m(pattern: str, line: str) -> re.Match | None:
    return re.fullmatch(pattern, line, flags=re.IGNORECASE)


def parse(line: str) -> Command:
    """Parse one line. Raises :class:`GrammarError` for prose or bad syntax."""
    raw = line.strip()
    if not raw or raw.startswith("#") and not re.match(r"#\d", raw):
        raise GrammarError("empty")
    low = raw.lower()

    # done / say / note / task -------------------------------------------------
    if m := _m(rf"done(?:\s+{_QUOTED})?", raw):
        return Command("done", (_unescape(m.group(1) or ""),), raw)
    if m := _m(rf"say\s+{_QUOTED}", raw):
        return Command("say", (_unescape(m.group(1)),), raw)
    if m := _m(rf"note\s+{_QUOTED}", raw):
        return Command("note", (_unescape(m.group(1)),), raw)
    if m := _m(rf"task\s+add\s+{_QUOTED}", raw):
        return Command("task_add", (_unescape(m.group(1)),), raw)
    if m := _m(r"task\s+(?:activate|done)\s+(\S+)", raw):
        return Command("task_activate" if "activate" in low else "task_done", (m.group(1),), raw)

    # element actions ----------------------------------------------------------
    if m := _m(rf"type\s+#(\d+)\s+{_QUOTED}", raw):
        return Command("type_ref", (_int(m.group(1)), _unescape(m.group(2))), raw)
    if m := _m(r"press\s+#(\d+)", raw):
        return Command("press_ref", (_int(m.group(1)),), raw)
    if m := _m(r"focus\s+#(\d+)", raw):
        return Command("focus_ref", (_int(m.group(1)),), raw)
    if m := _m(rf"type\s+{_QUOTED}", raw):
        return Command("type", (_unescape(m.group(1)),), raw)

    # pointer ------------------------------------------------------------------
    if m := _m(rf"double\s+({_NUM})\s+({_NUM})", raw):
        return Command("double", (_num(m.group(1)), _num(m.group(2))), raw)
    if m := _m(rf"click\s+({_NUM})\s+({_NUM})(?:\s+(left|right|middle))?(?:\s+x(\d+))?", raw):
        button = (m.group(3) or "left").lower()
        count = int(m.group(4) or 1)
        return Command("click", (_num(m.group(1)), _num(m.group(2)), button, count), raw)
    if m := _m(rf"move\s+({_NUM})\s+({_NUM})", raw):
        return Command("move", (_num(m.group(1)), _num(m.group(2))), raw)
    if m := _m(rf"drag\s+({_NUM})\s+({_NUM})\s+({_NUM})\s+({_NUM})", raw):
        return Command("drag", tuple(_num(m.group(i)) for i in range(1, 5)), raw)
    if m := _m(rf"scroll\s+({_NUM})\s+({_NUM})\s+({_NUM})\s+({_NUM})", raw):
        return Command("scroll", tuple(_num(m.group(i)) for i in range(1, 5)), raw)
    if m := _m(rf"inspect\s+({_NUM})\s+({_NUM})\s+({_NUM})\s+({_NUM})", raw):
        return Command("inspect", tuple(_num(m.group(i)) for i in range(1, 5)), raw)

    # mouse buttons ------------------------------------------------------------
    if m := _m(r"hold\s+mouse(?:\s+(left|right|middle))?", raw):
        return Command("hold_mouse", ((m.group(1) or "left").lower(),), raw)
    if m := _m(r"release\s+mouse(?:\s+(left|right|middle))?", raw):
        return Command("release_mouse", ((m.group(1) or "left").lower(),), raw)

    # keyboard -----------------------------------------------------------------
    if m := _m(r"hold\s+(\S+)", raw):
        return Command("hold", (m.group(1).lower(),), raw)
    if m := _m(r"release\s+(\S+)", raw):
        return Command("release", (m.group(1).lower(),), raw)
    if m := _m(r"press\s+(\S+)", raw):
        return Command("press", (m.group(1),), raw)

    # timing / open ------------------------------------------------------------
    if m := _m(r"wait\s+(\d+)", raw):
        return Command("wait", (int(m.group(1)),), raw)
    if m := _m(rf"open\s+{_QUOTED}", raw):
        return Command("open", (_unescape(m.group(1)),), raw)

    # ink / guide --------------------------------------------------------------
    if m := _m(rf"point\s+({_NUM})\s+({_NUM})(?:\s+{_QUOTED})?", raw):
        return Command("point", (_num(m.group(1)), _num(m.group(2))), raw, {"label": _unescape(m.group(3) or "")})
    if m := _m(rf"point\s+#(\d+)(?:\s+{_QUOTED})?", raw):
        return Command("point", (), raw, {"ref": _int(m.group(1)), "label": _unescape(m.group(2) or "")})
    if m := _m(rf"point\s+{_QUOTED}", raw):
        return Command("point", (), raw, {"label": _unescape(m.group(1))})
    if m := _m(rf"circle\s+({_NUM})\s+({_NUM})\s+({_NUM})", raw):
        return Command("circle", tuple(_num(m.group(i)) for i in range(1, 4)), raw)
    if m := _m(rf"arrow\s+({_NUM})\s+({_NUM})\s+({_NUM})\s+({_NUM})", raw):
        return Command("arrow", tuple(_num(m.group(i)) for i in range(1, 5)), raw)
    if m := _m(rf"highlight\s+({_NUM})\s+({_NUM})\s+({_NUM})\s+({_NUM})", raw):
        return Command("highlight", tuple(_num(m.group(i)) for i in range(1, 5)), raw)
    if _m(r"clear", raw):
        return Command("clear", (), raw)

    raise GrammarError(f"not a command: {raw[:60]}")


def parse_all(text: str) -> list[Command]:
    """Parse every line that is a command; prose is dropped."""
    out: list[Command] = []
    for line in text.splitlines():
        try:
            out.append(parse(line))
        except GrammarError:
            continue
    return out


# -- instant commands (no model call) -----------------------------------------
_SCROLL = re.compile(r"^scroll\s+(up|down)(?:\s+(\d+))?(?:\s+a\s+bit)?[.!]?$", re.I)
_OPEN = re.compile(r"^open\s+(?:the\s+)?(.+?)[.!]?$", re.I)
_TYPE = re.compile(r"^type\s+(.+)$", re.I)
_PRESS = re.compile(r"^press\s+([a-z0-9+\-\s]+?)[.!]?$", re.I)

_SCROLL_STEP = 600


def instant(text: str) -> list[str] | None:
    """Map an utterance to grammar lines without a model, or None.

    ``POINTER`` and ``CENTER`` are placeholders the agent resolves against the
    live pointer or the screen centre.
    """
    text = text.strip()
    low = text.lower().strip(" .!")
    if not low:
        return None

    if m := _SCROLL.match(text.strip()):
        direction = m.group(1).lower()
        amount = int(m.group(2) or _SCROLL_STEP)
        dy = amount if direction == "down" else -amount
        return [f"scroll CENTER 0 {dy}"]
    if low in ("next tab", "previous tab", "prev tab"):
        return ["press control+tab"] if low.startswith("next") else ["press control+shift+tab"]
    if low == "zoom in":
        return ["press cmd+="]
    if low == "zoom out":
        return ["press cmd+-"]
    if low in ("click", "left click"):
        return ["click POINTER left"]
    if low in ("double click", "double-click"):
        return ["double POINTER"]
    if low in ("right click", "right-click", "secondary click"):
        return ["click POINTER right"]
    if low in ("clear", "clear the ink"):
        return ["clear"]
    if m := _PRESS.match(text):
        combo = m.group(1).strip().replace(" ", "+")
        return [f"press {combo}"]
    if m := _TYPE.match(text):
        payload = m.group(1).strip()
        if payload.lower().startswith("hello") and len(payload) > 40:
            return None
        return [f'type "{_escape(payload)}"']
    if m := _OPEN.match(text):
        target = m.group(1).strip()
        if target.lower().startswith(("it ", "the app")):
            return None
        return [f'open "{_escape(target)}"']
    return None


def _escape(text: str) -> str:
    return text.replace("\\", "\\\\").replace('"', '\\"')


def fill_placeholders(line: str, center: tuple[float, float], pointer: tuple[float, float] | None) -> str:
    """Resolve ``CENTER`` / ``POINTER`` into pixels before parsing."""
    out = line
    if "CENTER" in out:
        out = out.replace("CENTER", f"{center[0]:.0f} {center[1]:.0f}")
    if "POINTER" in out:
        px, py = pointer or center
        out = out.replace("POINTER", f"{px:.0f} {py:.0f}")
    return out
