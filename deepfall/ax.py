"""Accessibility tree: the model can act on element ``#N`` instead of guessing pixels.

Freefall lists the target app's accessibility elements each turn and refuses to
act on an element that changed since the frame was taken. This module is the
same idea with pyobjc's ApplicationServices bindings; without them it returns an
empty list and the agent falls back to pixels only.
"""

from __future__ import annotations

from dataclasses import dataclass, field

SECURE_ROLES = {"AXSecureTextField"}
TEXT_ROLES = {"AXTextField", "AXTextArea", "AXComboBox", "AXSearchField", "AXStaticText"}
SKIP_ROLES = {"AXScrollBar", "AXSplitter", "AXGrowArea", "AXMenuBar", "AXMenuBarItem", "AXMenuItem"}
INTERESTING_ROLES = {
    "AXButton", "AXCheckBox", "AXRadioButton", "AXPopUpButton", "AXMenuButton",
    "AXTextField", "AXTextArea", "AXSearchField", "AXComboBox", "AXLink",
    "AXTabGroup", "AXTab", "AXRow", "AXCell", "AXSlider", "AXSwitch",
    "AXToolbar", "AXWindow", "AXSheet", "AXList", "AXOutline", "AXTable",
    "AXImage", "AXGroup", "AXStaticText", "AXWebArea",
}


def _ax():
    try:
        import ApplicationServices  # type: ignore

        return ApplicationServices
    except Exception:  # pragma: no cover - depends on the machine
        return None


@dataclass
class Element:
    index: int
    role: str
    title: str = ""
    value: str = ""
    description: str = ""
    frame: tuple[float, float, float, float] | None = None
    actions: list[str] = field(default_factory=list)
    secure: bool = False
    _ref: object | None = None

    @property
    def signature(self) -> str:
        return f"{self.role}|{self.title}|{self.value}|{self.frame}"

    def label(self) -> str:
        bits = [self.role.replace("AX", "")]
        if self.title:
            bits.append(self.title)
        elif self.value and not self.secure:
            bits.append(self.value)
        if self.frame:
            x, y, w, h = self.frame
            bits.append(f"{int(x)},{int(y)} {int(w)}x{int(h)}")
        return " ".join(bits)

    def to_line(self) -> str:
        actions = f" [{','.join(self.actions)}]" if self.actions else ""
        return f"#{self.index} {self.label()}{actions}"


class Accessibility:
    def __init__(self) -> None:
        self.ax = _ax()
        self.elements: list[Element] = []

    @property
    def available(self) -> bool:
        return self.ax is not None

    # -- reading ----------------------------------------------------------
    def snapshot(self, max_nodes: int = 320, depth: int = 12) -> list[Element]:
        self.elements = []
        if self.ax is None:
            return []
        try:
            system = self.ax.AXUIElementCreateSystemWide()
            app = self._attr(system, "AXFocusedApplication")
            if app is None:
                return []
            self._walk(app, depth, max_nodes)
        except Exception:
            return []
        return self.elements

    def _walk(self, node, depth: int, budget: int) -> None:
        if depth <= 0 or len(self.elements) >= budget:
            return
        role = self._str(self._attr(node, "AXRole"))
        if role in SKIP_ROLES:
            return
        secure = role in SECURE_ROLES or self._bool(self._attr(node, "AXIsProtected"))
        frame = self._frame(self._attr(node, "AXFrame"))
        title = self._str(self._attr(node, "AXTitle"))
        value = "" if secure else self._str(self._attr(node, "AXValue"))
        desc = self._str(self._attr(node, "AXDescription"))
        actions = self._actions(node)

        visible = frame is None or (frame[2] >= 2 and frame[3] >= 2)
        if visible and (role in INTERESTING_ROLES or title or value) and (title or value or actions):
            self.elements.append(
                Element(
                    index=len(self.elements),
                    role=role or "AXUnknown",
                    title=title,
                    value=value[:80],
                    description=desc[:80],
                    frame=frame,
                    actions=actions,
                    secure=secure,
                    _ref=node,
                )
            )

        children = self._attr(node, "AXChildren")
        if children:
            for child in list(children)[: budget]:
                self._walk(child, depth - 1, budget)

    # -- acting -----------------------------------------------------------
    def element(self, index: int) -> Element | None:
        if 0 <= index < len(self.elements):
            return self.elements[index]
        return None

    def unchanged(self, element: Element) -> bool:
        if element._ref is None:
            return False
        try:
            role = self._str(self._attr(element._ref, "AXRole"))
            title = self._str(self._attr(element._ref, "AXTitle"))
            frame = self._frame(self._attr(element._ref, "AXFrame"))
            return (role, title, frame) == (element.role, element.title, element.frame)
        except Exception:
            return False

    def press(self, index: int) -> str:
        el = self.element(index)
        if el is None or el._ref is None:
            raise KeyError(f"no element #{index}")
        if not self.unchanged(el):
            raise RuntimeError(f"element #{index} changed since the frame")
        if "AXPress" in el.actions:
            self.ax.AXUIElementPerformAction(el._ref, "AXPress")
            return f"pressed #{index} {el.title or el.value}"
        self.ax.AXUIElementSetAttributeValue(el._ref, "AXFocused", True)
        return f"focused #{index} (no AXPress)"

    def focus(self, index: int) -> str:
        el = self.element(index)
        if el is None or el._ref is None:
            raise KeyError(f"no element #{index}")
        self.ax.AXUIElementSetAttributeValue(el._ref, "AXFocused", True)
        return f"focused #{index}"

    def set_text(self, index: int, text: str) -> bool:
        el = self.element(index)
        if el is None or el._ref is None:
            raise KeyError(f"no element #{index}")
        if el.secure:
            raise PermissionError(f"#{index} is a secure field")
        try:
            self.ax.AXUIElementSetAttributeValue(el._ref, "AXValue", text)
            return True
        except Exception:
            return False

    def frame_points(self, index: int) -> tuple[float, float] | None:
        el = self.element(index)
        if el is None or not el.frame:
            return None
        x, y, w, h = el.frame
        return x + w / 2, y + h / 2

    # -- pyobjc helpers ---------------------------------------------------
    @staticmethod
    def _attr(node, name):
        try:
            out = _ax().AXUIElementCopyAttributeValue(node, name, None)
        except Exception:
            return None
        if isinstance(out, tuple):
            for part in out:
                if part is not None and not isinstance(part, int):
                    return part
            return None
        return out

    @staticmethod
    def _str(value) -> str:
        if value is None:
            return ""
        if isinstance(value, str):
            return value.strip()
        try:
            return str(value).strip()
        except Exception:
            return ""

    @staticmethod
    def _bool(value) -> bool:
        return bool(value) if value is not None else False

    def _actions(self, node) -> list[str]:
        try:
            out = _ax().AXUIElementCopyActionNames(node, None)
        except Exception:
            return []
        if isinstance(out, tuple):
            out = out[0]
        return [str(a) for a in out] if out else []

    def _frame(self, value) -> tuple[float, float, float, float] | None:
        if value is None:
            return None
        try:
            ok, rect = _ax().AXValueGetValue(value, _ax().kAXValueCGRectType, None)
            if not ok:
                return None
            return (
                float(rect.origin.x),
                float(rect.origin.y),
                float(rect.size.width),
                float(rect.size.height),
            )
        except Exception:
            return None


def trust_status() -> bool | None:
    """Whether this process may use Accessibility (None when pyobjc is missing)."""
    ax = _ax()
    if ax is None:
        return None
    try:
        return bool(ax.AXIsProcessTrusted())
    except Exception:  # pragma: no cover
        return None


def frontmost_app() -> tuple[str, int] | None:
    """Name and pid of the frontmost app, for risk checks and the state text."""
    ax = _ax()
    if ax is None:
        return None
    try:
        system = ax.AXUIElementCreateSystemWide()
        app = Accessibility._attr(system, "AXFocusedApplication")
        if app is None:
            return None
        name = Accessibility._str(Accessibility._attr(app, "AXTitle"))
        pid_out = ax.AXUIElementGetPid(app, None)
        pid = pid_out[0] if isinstance(pid_out, tuple) else int(pid_out or 0)
        return name, pid
    except Exception:
        return None
