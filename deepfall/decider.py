"""Decision models: Cloudflare Clef / Jev for fast typed judgments, plus a local fallback.

The planner is expensive and slow; bounded yes/no questions ("may I press this?",
"is the goal met?") go to a decision model that answers with a probability, not prose.
Clef runs directly on Workers AI; Jev runs through AI Gateway. Both use the same
``state`` + ``questions`` schema and the universal ``/ai/run`` endpoint.
"""

from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass, field
from typing import Any

from .config import Config
from .http import HttpError, post_json
from .prompts import ALLOW_QUESTION

CF_API = "https://api.cloudflare.com/client/v4/accounts/{account}/ai/run"

# Friendly name -> Cloudflare model id.
MODELS = {
    "clef": "@cf/cloudflare/clef",
    "clef-2": "@cf/cloudflare/clef-2",
    "clef2": "@cf/cloudflare/clef-2",
    "clef-flash": "@cf/cloudflare/clef-flash",
    "clef-omni": "@cf/cloudflare/clef-omni",
    "jev": "typesafe/jev",
    "jev-1.13": "typesafe/jev",
    "jev-1.14": "typesafe/jev-1.14.0",
}

LOCAL_NAMES = {"local", "rules", "off", "none"}

DESTRUCTIVE = re.compile(
    r"\b(delete|erase|format|uninstall|remove|trash|purchase|buy|pay|checkout|subscribe|"
    r"close|quit|shutdown|restart|reset|log ?out|sign ?out|send|publish|confirm|allow|grant)\b",
    re.I,
)
SECRETS = re.compile(r"(password|passwd|secret|token|api[_ -]?key|seed phrase|private key)", re.I)


class DeciderError(RuntimeError):
    pass


@dataclass
class Answer:
    kind: str
    value: Any
    confidence: float = 0.0
    probabilities: dict = field(default_factory=dict)
    raw: dict = field(default_factory=dict)

    def as_dict(self) -> dict:
        return {
            "type": self.kind,
            "value": self.value,
            "confidence": round(self.confidence, 3),
            "probabilities": self.probabilities,
        }


def _unwrap(body: dict) -> dict:
    """Workers AI wraps results in ``{"result": ...}``; the docs show both shapes."""
    if isinstance(body, dict) and isinstance(body.get("result"), dict):
        result = body["result"]
        if "answers" in result:
            return result
    return body


def parse_answers(body: dict) -> dict[str, Answer]:
    body = _unwrap(body)
    if body.get("success") is False:
        raise DeciderError(f"Cloudflare error: {body.get('errors') or body}")
    answers = body.get("answers")
    if not isinstance(answers, dict):
        raise DeciderError(f"no answers in response: {str(body)[:300]}")
    out: dict[str, Answer] = {}
    for name, raw in answers.items():
        if not isinstance(raw, dict):
            continue
        kind = str(raw.get("type") or "")
        if kind == "noul":
            p = float(raw.get("noul") or 0.0)
            out[name] = Answer(kind, p >= 0.5, max(p, 1.0 - p), {"true": p, "false": 1.0 - p}, raw)
        elif kind == "choice":
            choice = raw.get("choice")
            probs = {str(k): float(v) for k, v in (raw.get("probabilities") or {}).items()}
            conf = float(raw.get("confidence") or probs.get(str(choice), 0.0))
            out[name] = Answer(kind, choice, conf, probs, raw)
        elif kind == "score":
            score = raw.get("score")
            legend = raw.get("legend") or {}
            value: Any = score
            if isinstance(score, (int, float)) and legend:
                keys = sorted(legend, key=lambda k: float(k))
                index = min(max(int(round(float(score))), 0), len(keys) - 1)
                value = legend[keys[index]]
            conf = float(raw.get("confidence") or 0.0)
            out[name] = Answer(kind, value, conf, raw.get("probabilities") or {}, raw)
        else:
            out[name] = Answer(kind or "unknown", raw, float(raw.get("confidence") or 0.0), {}, raw)
    return out


class Decider:
    name = "decider"
    model = ""

    def judge(self, state: Any, questions: dict) -> dict[str, Answer]:
        raise NotImplementedError

    # -- bounded helpers --------------------------------------------------
    def confirm(self, goal: str, command: str, app: str, risk: str = "medium") -> Answer:
        state = {
            "goal": goal,
            "proposed_command": command,
            "app": app or "unknown",
            "rule_based_risk": risk,
        }
        return self.judge(state, {"allow": ALLOW_QUESTION})["allow"]

    def goal_met(self, goal: str, actions: list[str]) -> Answer:
        question = {
            "type": "noul",
            "instructions": (
                "Given `goal` and the `actions` the agent just took on the Mac, does the final "
                "state indicate that the goal is accomplished? Answer false if the goal was not "
                "reached or the outcome is unknown."
            ),
            "criteria": {
                "true": "The actions accomplish the stated goal",
                "false": "Goal not reached, or impossible to tell",
            },
        }
        return self.judge({"goal": goal, "actions": actions[-20:]}, {"goal_met": question})["goal_met"]


class CloudflareDecider(Decider):
    """Clef (Workers AI) or Jev (AI Gateway) through the universal ``/ai/run`` endpoint."""

    def __init__(
        self,
        model: str = "clef-2",
        account_id: str | None = None,
        token: str | None = None,
        gateway_id: str | None = None,
        timeout: float = 30.0,
    ) -> None:
        self.name = model
        self.model = MODELS.get(model, model)
        self.account_id = account_id or os.environ.get("CLOUDFLARE_ACCOUNT_ID") or ""
        self.token = token or os.environ.get("CLOUDFLARE_API_TOKEN") or ""
        self.gateway_id = gateway_id or os.environ.get("CLOUDFLARE_GATEWAY_ID") or ""
        self.timeout = timeout
        if not self.account_id or not self.token:
            raise DeciderError(
                "Cloudflare credentials missing: set CLOUDFLARE_ACCOUNT_ID and CLOUDFLARE_API_TOKEN"
            )

    @property
    def url(self) -> str:
        return CF_API.format(account=self.account_id)

    def headers(self) -> dict[str, str]:
        headers = {
            "Authorization": f"Bearer {self.token}",
            "Content-Type": "application/json",
        }
        if self.gateway_id:
            headers["cf-aig-gateway-id"] = self.gateway_id
        return headers

    def judge(self, state: Any, questions: dict) -> dict[str, Answer]:
        payload = {"model": self.model, "input": {"state": state, "questions": questions}}
        try:
            body = post_json(self.url, payload, self.headers(), timeout=self.timeout)
        except HttpError as exc:
            raise DeciderError(str(exc)) from None
        return parse_answers(body)


class LocalDecider(Decider):
    """Deterministic stand-in used offline; it never sees the screen.

    It answers the same typed questions with keyword rules so the loop, the tests
    and the demo work without a Cloudflare account.
    """

    name = "local"
    model = "rules"

    def judge(self, state: Any, questions: dict) -> dict[str, Answer]:
        out: dict[str, Answer] = {}
        text = json.dumps(state, ensure_ascii=False) if not isinstance(state, str) else state
        for name, q in questions.items():
            kind = q.get("type", "noul")
            if kind == "noul":
                out[name] = self._noul(name, q, text, state)
            elif kind == "choice":
                criteria = list((q.get("criteria") or {}).keys())
                out[name] = Answer(kind, criteria[0] if criteria else None, 0.5, {})
            elif kind == "score":
                criteria = q.get("criteria") or []
                index = min(1, len(criteria) - 1) if criteria else 0
                out[name] = Answer(kind, criteria[index] if criteria else 0, 0.5, {})
            else:
                out[name] = Answer(kind, None, 0.0, {})
        return out

    def _noul(self, name: str, q: dict, text: str, state: Any) -> Answer:
        if name == "allow" or "proposed_command" in text:
            command = ""
            if isinstance(state, dict):
                command = str(state.get("proposed_command") or "")
            risky = bool(DESTRUCTIVE.search(command)) or bool(SECRETS.search(command))
            p = 0.1 if risky else 0.85
            return Answer("noul", not risky, max(p, 1 - p), {"true": p, "false": 1 - p})
        if name == "goal_met":
            return Answer("noul", True, 0.55, {"true": 0.55, "false": 0.45})
        # Generic fallback: treat the question as false only if it smells destructive.
        p = 0.2 if DESTRUCTIVE.search(text) else 0.75
        return Answer("noul", p >= 0.5, max(p, 1 - p), {"true": p, "false": 1 - p})


def make_decider(cfg: Config) -> Decider:
    """Resolve ``--decider`` into a live object.

    ``auto`` uses Clef when Cloudflare credentials are present and the local
    rules otherwise. ``off`` keeps only the static safety gate.
    """
    choice = (cfg.decider or "auto").strip().lower()
    if choice in LOCAL_NAMES:
        return LocalDecider()
    if choice == "auto":
        if os.environ.get("CLOUDFLARE_ACCOUNT_ID") and os.environ.get("CLOUDFLARE_API_TOKEN"):
            choice = os.environ.get("DEEPFALL_DECIDER", "").strip() or "clef-2"
        else:
            return LocalDecider()
    model = os.environ.get("DEEPFALL_DECIDER", "").strip() or choice
    return CloudflareDecider(model=model)
