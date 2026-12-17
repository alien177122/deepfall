"""Tiny event log: readable on the terminal, JSONL on disk, no telemetry."""

from __future__ import annotations

import json
import sys
import time
from dataclasses import dataclass
from pathlib import Path

from .config import app_dir


@dataclass
class Event:
    kind: str
    text: str
    data: dict | None = None

    def as_dict(self) -> dict:
        row = {"ts": round(time.time(), 3), "kind": self.kind, "text": self.text}
        if self.data:
            row["data"] = self.data
        return row


class EventLog:
    def __init__(self, quiet: bool = False, to_file: bool = True) -> None:
        self.quiet = quiet
        self.path: Path | None = None
        self._fh = None
        if to_file:
            folder = app_dir() / "sessions"
            folder.mkdir(parents=True, exist_ok=True)
            self.path = folder / time.strftime("session-%Y%m%d-%H%M%S.jsonl")
            self._fh = self.path.open("a", encoding="utf-8")

    def emit(self, kind: str, text: str, data: dict | None = None) -> None:
        if self._fh:
            self._fh.write(json.dumps(Event(kind, text, data).as_dict(), ensure_ascii=False) + "\n")
            self._fh.flush()
        if self.quiet:
            return
        prefix = {
            "goal": "goal",
            "frame": "screen",
            "plan": "plan",
            "cmd": "run",
            "skip": "skip",
            "risk": "risk",
            "decide": "decide",
            "say": "say",
            "done": "done",
            "error": "error",
            "info": "info",
        }.get(kind, kind)
        print(f"[{prefix}] {text}", file=sys.stderr)

    def close(self) -> None:
        if self._fh:
            self._fh.close()
            self._fh = None
