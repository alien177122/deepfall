"""Safety gate: rules first, the decision model second, the human last.

Every command passes through here before the executor. The gate never trusts the
planner: it classifies risk from the command itself plus the frontmost app, and
it refuses the cases that no confirmation can make safe (secure fields, system
kill switches).
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from .grammar import Command

DESTRUCTIVE = re.compile(
    r"\b(delete|erase|format|uninstall|remove|trash|empty trash|purchase|buy|pay|checkout|"
    r"subscribe|upgrade|close|quit|shut ?down|restart|reset|log ?out|sign ?out|"
    r"send|share|publish|post|confirm|allow|grant)\b",
    re.I,
)
TERMINAL_APPS = {"terminal", "iterm", "iterm2", "warp", "kitty", "alacritty", "wezterm", "hyper", "code"}
SHELLISH = re.compile(
    r"(^|\s)("
    r"sudo|rm\s+-|rm\s+/|dd\s+if=|chmod\s+777|:\(\)\{|"
    r"curl\s+[^|]*\|\s*(?:ba)?sh|wget\s+[^|]*\|\s*(?:ba)?sh|"
    r"kill\s+-9\b|pkill\b|shutdown\b|reboot\b|"
    r"(?:docker|podman)\s+(?:run\s+--privileged|exec\b)|kubectl\s+(?:exec|delete)\b|"
    r"ssh\s+\S+|scp\s+|nc\s+-|ncat\s|"
    r"printenv\b|env\s*\||"
    r"--yolo\b|--dangerously-skip-permissions\b"
    r")"
    r"|\.ssh/|id_rsa|id_ed25519|\.env\b|\.netrc|\.aws/|"
    r"security\s+find-(?:generic|internet)-password|cat\s+/etc/(?:passwd|shadow)",
    re.I,
)
SYSTEM_KILL = {"cmd+q", "cmd+opt+esc", "cmd+ctrl+q", "cmd+shift+q", "cmd+alt+esc"}

LOW = {
    "move", "inspect", "say", "done", "note", "task_add", "task_activate", "task_done",
    "wait", "point", "circle", "arrow", "highlight", "clear", "focus_ref", "scroll",
}
HIGH_KINDS = {"open"}


@dataclass
class Verdict:
    risk: str = "low"          # low | medium | high
    reasons: list[str] = field(default_factory=list)
    allowed: bool = True
    needs_confirm: bool = False
    note: str = ""

    @property
    def blocked(self) -> bool:
        return not self.allowed


@dataclass
class Context:
    """What the gate knows about the moment."""
    app: str = ""
    element_secure: bool = False
    typed_into_secure: bool = False


def classify(cmd: Command, ctx: Context) -> Verdict:
    kind = cmd.kind
    verdict = Verdict()

    if kind in LOW:
        return verdict

    if kind == "open":
        target = str(cmd.args[0]) if cmd.args else ""
        if target.lower().startswith("mailto:"):
            verdict.risk = "high"
            verdict.reasons.append("starts a mail draft")
        elif target.lower().startswith(("http://", "https://")):
            verdict.risk = "medium"
            verdict.reasons.append("opens a web page")
        else:
            verdict.risk = "medium"
            verdict.reasons.append("launches an app or folder")
        return verdict

    if kind in ("type", "type_ref"):
        text = str(cmd.args[-1]) if cmd.args else ""
        if kind == "type_ref" and ctx.element_secure:
            verdict.allowed = False
            verdict.risk = "high"
            verdict.reasons.append("secure field")
            return verdict
        if ctx.app.lower() in TERMINAL_APPS and SHELLISH.search(text):
            verdict.risk = "high"
            verdict.reasons.append("shell command in a terminal")
            return verdict
        verdict.risk = "medium"
        verdict.reasons.append("types text")
        return verdict

    if kind == "press":
        combo = str(cmd.args[0]).lower().replace(" ", "")
        if combo in SYSTEM_KILL:
            verdict.risk = "high"
            verdict.reasons.append("quits or locks the session")
            return verdict
        verdict.risk = "medium"
        verdict.reasons.append("keyboard shortcut")
        return verdict

    if kind == "press_ref":
        if ctx.element_secure:
            verdict.allowed = False
            verdict.risk = "high"
            verdict.reasons.append("secure field")
        return verdict

    if kind in ("click", "double", "hold_mouse", "release_mouse", "drag", "hold", "release"):
        label = cmd.target_label
        if label and DESTRUCTIVE.search(label):
            verdict.risk = "high"
            verdict.reasons.append(f"target reads destructive: {label!r}")
        else:
            verdict.risk = "medium"
            verdict.reasons.append("pointer action")
        return verdict

    verdict.risk = "medium"
    verdict.reasons.append("unclassified action")
    return verdict


def gate(cmd: Command, ctx: Context, mode: str, *, paranoid: bool = False, yes: bool = False) -> Verdict:
    """Decide whether the command may run, and whether a human must confirm."""
    verdict = classify(cmd, ctx)
    if verdict.blocked:
        return verdict
    if mode in ("dry-run", "guide"):
        verdict.needs_confirm = False
        return verdict
    if verdict.risk == "high":
        verdict.needs_confirm = not yes
    elif verdict.risk == "medium" and paranoid:
        verdict.needs_confirm = not yes
    return verdict
