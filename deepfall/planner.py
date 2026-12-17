"""Planners: DeepSeek (streaming, vision) and a scripted offline fake."""

from __future__ import annotations

import json
import time
from dataclasses import dataclass
from typing import Iterator

from .config import Config
from .events import EventLog
from .grammar import Command, GrammarError, parse
from .http import HttpError, post_sse
from .prompts import SYSTEM, state_text


class PlannerError(RuntimeError):
    pass


@dataclass
class Turn:
    """What the planner sees at the start of one turn."""

    goal: str
    frame_desc: str
    image_b64: str = ""
    app: str = ""
    elements: list | None = None
    history: list[str] | None = None
    scratch: list[str] | None = None
    feedback: str = ""
    step: int = 0

    def text(self) -> str:
        return state_text(
            self.goal,
            frame_desc=self.frame_desc,
            app=self.app,
            elements=self.elements,
            history=self.history,
            scratch=self.scratch,
            feedback=self.feedback,
            step=self.step,
        )


def _messages(cfg: Config, turn: Turn) -> list[dict]:
    user_content: list[dict] | str
    if turn.image_b64:
        user_content = [
            {"type": "text", "text": turn.text()},
            {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{turn.image_b64}"}},
        ]
    else:
        user_content = turn.text()
    return [
        {"role": "system", "content": SYSTEM},
        {"role": "user", "content": user_content},
    ]


def _payload(cfg: Config, turn: Turn, stream: bool = True) -> dict:
    body: dict = {
        "model": cfg.model,
        "messages": _messages(cfg, turn),
        "stream": stream,
        "temperature": 0.0,
        "max_tokens": 1024,
    }
    if stream:
        body["stream_options"] = {"include_usage": True}
    thinking = (cfg.thinking or "").strip().lower()
    if thinking in ("low", "medium", "high"):
        body["thinking"] = {"type": "enabled"}
        body["reasoning_effort"] = thinking
    elif thinking in ("enabled", "on", "true"):
        body["thinking"] = {"type": "enabled"}
    elif thinking in ("disabled", "off", "false"):
        body["thinking"] = {"type": "disabled"}
    elif cfg.vendor == "deepseek":
        # deepseek-flash is fast with thinking off; this is also what Freefall uses.
        body["thinking"] = {"type": "disabled"}
    return body


class LineSplitter:
    """Turns streamed text deltas into complete lines and parsed commands."""

    def __init__(self) -> None:
        self.buffer = ""
        self.lines: list[str] = []
        self.commands: list[Command] = []
        self.ignored: list[str] = []

    def feed(self, delta: str) -> list[Command]:
        self.buffer += delta
        out: list[Command] = []
        while "\n" in self.buffer:
            line, self.buffer = self.buffer.split("\n", 1)
            out.extend(self._line(line))
        return out

    def flush(self) -> list[Command]:
        out = self._line(self.buffer)
        self.buffer = ""
        return out

    def _line(self, line: str) -> list[Command]:
        text = line.strip()
        if not text:
            return []
        self.lines.append(text)
        try:
            cmd = parse(text)
        except GrammarError:
            self.ignored.append(text)
            return []
        self.commands.append(cmd)
        return [cmd]


class Planner:
    name = "planner"

    def plan(self, turn: Turn) -> Iterator[Command]:
        raise NotImplementedError

    def close(self) -> None:
        pass


class DeepSeekPlanner(Planner):
    """Streams chat completions from DeepSeek (or any OpenAI-compatible endpoint)."""

    def __init__(self, cfg: Config, log: EventLog | None = None) -> None:
        self.cfg = cfg
        self.log = log
        self.name = cfg.provider
        self._key = cfg.key_for()
        if not self._key and cfg.vendor != "ollama":
            raise PlannerError(
                f"no API key for {cfg.vendor!r}: set {cfg.key_env.get(cfg.vendor) or 'DEEPSEEK_API_KEY'}"
            )
        self.usage: dict = {}

    def headers(self) -> dict[str, str]:
        headers = {"Content-Type": "application/json"}
        if self._key:
            headers["Authorization"] = f"Bearer {self._key}"
        return headers

    def plan(self, turn: Turn) -> Iterator[Command]:
        url = self.cfg.endpoint()
        body = _payload(self.cfg, turn)
        splitter = LineSplitter()
        try:
            for chunk in post_sse(url, body, self.headers(), timeout=self.cfg.timeout):
                if usage := chunk.get("usage"):
                    self.usage = usage
                if chunk.get("error"):
                    raise PlannerError(str(chunk["error"])[:300])
                for choice in chunk.get("choices") or []:
                    delta = choice.get("delta") or {}
                    reasoning = delta.get("reasoning_content")
                    if reasoning and self.cfg.verbose and self.log:
                        self.log.emit("info", f"thinking: {reasoning[:160]}")
                    content = delta.get("content")
                    if content:
                        for cmd in splitter.feed(content):
                            yield cmd
        except HttpError as exc:
            raise PlannerError(str(exc)) from None
        for cmd in splitter.flush():
            yield cmd
        self.last_lines = splitter.lines
        self.last_ignored = splitter.ignored


DEMO_SCRIPT = """\
# Offline scripted planner: no model call, no screen input used.
note "demo turn: streaming commands as if from DeepSeek"
point 640 360 "start here"
say "This is the deepfall demo. Commands are streamed, gated and simulated."
move 640 360
click 640 360 left
type "hello from deepfall"
press cmd+a
click 200 200
scroll 640 360 0 400
inspect 100 100 400 300
circle 640 360 80
highlight 560 320 160 80
clear
done "demo complete: commands parsed, gated and dry-run without touching the Mac"
"""


class FakePlanner(Planner):
    """Scripted planner for tests and the offline demo.

    ``fake:demo`` streams :data:`DEMO_SCRIPT`; ``fake:once`` streams the goal as a
    ``say`` + ``done``; any other model name is treated as literal script text
    with ``\\n`` separating lines.
    """

    def __init__(self, cfg: Config, script: str | None = None, delay: float = 0.0) -> None:
        self.cfg = cfg
        self.name = "fake"
        self.script = script
        self.delay = delay
        self.turns = 0

    def plan(self, turn: Turn) -> Iterator[Command]:
        self.turns += 1
        if self.script is not None:
            text = self.script
        elif self.cfg.model == "demo":
            text = DEMO_SCRIPT
        elif self.cfg.model == "once":
            say = turn.goal.replace("\\", "\\\\").replace('"', '\\"').replace("\n", " ")
            text = f'say "{say}"\ndone "echoed"\n'
        else:
            text = self.cfg.model.replace("\\n", "\n")

        splitter = LineSplitter()
        # Feed a few characters at a time to exercise the streaming parser.
        chunk_size = 7
        for start in range(0, len(text), chunk_size):
            if self.delay:
                time.sleep(self.delay)
            for cmd in splitter.feed(text[start : start + chunk_size]):
                yield cmd
        for cmd in splitter.flush():
            yield cmd


def make_planner(cfg: Config, log: EventLog | None = None) -> Planner:
    if cfg.vendor == "fake":
        return FakePlanner(cfg)
    return DeepSeekPlanner(cfg, log)
