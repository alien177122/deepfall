"""Decision models: Cloudflare Clef / Jev, Hugging Face, and a local fallback.

The planner is expensive and slow; bounded yes/no questions ("may I press this?",
"is the goal met?") go to a decision model that answers with a probability, not prose.
Clef runs directly on Workers AI; Jev runs through AI Gateway. Both use the same
``state`` + ``questions`` schema and the universal ``/ai/run`` endpoint.
Hugging Face Inference Providers speak the OpenAI chat-completions API and are
asked for the same typed answers as strict JSON.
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

HF_ROUTER = "https://router.huggingface.co/v1"
HF_DEFAULT_MODEL = "Qwen/Qwen3-8B"
HF_TOKEN_VARS = ("HF_TOKEN", "HUGGINGFACE_HUB_TOKEN", "HUGGINGFACE_API_KEY", "HF_API_KEY")
HF_SYSTEM = (
    "You are a strict decision model. Evaluate STATE against each typed question in QUESTIONS "
    "and reply with ONLY a JSON object mapping question id to answer.\n"
    "Question types:\n"
    '- "noul": probability 0..1 that the proposition is true -> {"p": <0..1>}\n'
    '- "choice": pick one key from criteria -> {"choice": "<key>", "p": <0..1>}\n'
    '- "score": pick the level index (0-based) from the ordered criteria list -> {"score": <number>}\n'
    "No prose, no markdown. Use only criteria keys. If unsure, stay close to 0.5."
)


def hf_token(env: dict | None = None) -> str:
    """First non-empty Hugging Face token from the usual environment variables."""
    source = os.environ if env is None else env
    for name in HF_TOKEN_VARS:
        value = str(source.get(name) or "").strip()
        if value:
            return value
    return ""


def hf_default_model() -> str:
    return (
        os.environ.get("DEEPFALL_HF_MODEL", "").strip()
        or os.environ.get("HF_MODEL", "").strip()
        or HF_DEFAULT_MODEL
    )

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


def _extract_json_object(text: str) -> dict:
    """Pull the first JSON object out of a model reply (tolerates code fences/prose)."""
    if not text or not text.strip():
        raise DeciderError("Hugging Face returned an empty reply")
    cleaned = text.strip()
    if cleaned.startswith("```"):
        cleaned = re.sub(r"^```[a-zA-Z0-9_-]*\s*", "", cleaned)
        cleaned = re.sub(r"\s*```$", "", cleaned)
    decoder = json.JSONDecoder()
    for index, char in enumerate(cleaned):
        if char != "{":
            continue
        try:
            obj, _ = decoder.raw_decode(cleaned, index)
        except json.JSONDecodeError:
            continue
        if isinstance(obj, dict):
            return obj
    raise DeciderError(f"Hugging Face reply is not JSON: {text[:160]}")


def _clamp01(value: Any, default: float = 0.5) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return default
    if number != number:  # NaN
        return default
    if 1.0 < number <= 100.0:
        number = number / 100.0
    return min(1.0, max(0.0, number))


def parse_hf_answers(obj: dict, questions: dict) -> dict[str, Answer]:
    """Turn the JSON a chat model returned into the same ``Answer`` objects Clef gives."""
    if not isinstance(obj, dict):
        raise DeciderError("Hugging Face reply must be a JSON object")
    out: dict[str, Answer] = {}
    for name, spec in questions.items():
        kind = str((spec or {}).get("type") or "noul")
        raw = obj.get(name)
        if raw is None:
            raise DeciderError(f"Hugging Face answer missing for question '{name}'")
        if kind == "noul":
            if isinstance(raw, dict):
                raw_p = raw.get("p", raw.get("probability", raw.get("noul", raw.get("value", 0.5))))
            elif isinstance(raw, bool):
                raw_p = 1.0 if raw else 0.0
            else:
                raw_p = raw
            p = _clamp01(raw_p)
            out[name] = Answer("noul", p >= 0.5, max(p, 1.0 - p), {"true": p, "false": 1.0 - p}, {"p": p})
        elif kind == "choice":
            criteria = (spec or {}).get("criteria") or {}
            probs: dict[str, float] = {}
            chosen: Any = None
            conf: Any = None
            if isinstance(raw, str):
                chosen = raw
            elif isinstance(raw, dict):
                chosen = raw.get("choice", raw.get("answer", raw.get("value")))
                if isinstance(raw.get("probabilities"), dict):
                    probs = {str(k): _clamp01(v) for k, v in raw["probabilities"].items()}
                conf = raw.get("p", raw.get("confidence", raw.get("probability")))
            if not chosen and probs:
                chosen = max(probs, key=lambda k: probs[k])
            if chosen is None:
                raise DeciderError(f"Hugging Face gave no choice for question '{name}'")
            chosen = str(chosen)
            if criteria:
                keys = list(criteria.keys())
                match = next((k for k in keys if k == chosen), None) or next(
                    (k for k in keys if k.lower() == chosen.lower()), None
                )
                if match is None:
                    raise DeciderError(f"Hugging Face chose '{chosen}' which is not in criteria {keys}")
                chosen = match
            if probs and chosen in probs:
                conf = max(float(conf or 0.0), probs[chosen])
            confidence = _clamp01(conf) if conf is not None else 0.5
            out[name] = Answer(
                "choice", chosen, confidence, probs or {chosen: confidence}, raw if isinstance(raw, dict) else {"raw": raw}
            )
        elif kind == "score":
            criteria = (spec or {}).get("criteria") or []
            conf = None
            if isinstance(raw, dict):
                value = raw.get("score", raw.get("value"))
                conf = raw.get("p", raw.get("confidence"))
            else:
                value = raw
            if value is None:
                raise DeciderError(f"Hugging Face gave no score for question '{name}'")
            if isinstance(value, str) and value in criteria:
                index = list(criteria).index(value)
            else:
                try:
                    index = int(round(float(value)))
                except (TypeError, ValueError):
                    raise DeciderError(f"Hugging Face score '{value}' is not a number") from None
            index = min(max(index, 0), max(0, len(criteria) - 1))
            scored: Any = criteria[index] if criteria else index
            out[name] = Answer(
                "score", scored, _clamp01(conf) if conf is not None else 0.5, {"index": index}, {"score": value}
            )
        else:
            out[name] = Answer(kind, raw, 0.0, {}, {"raw": raw})
    return out


class HuggingFaceDecider(Decider):
    """Typed judgments from chat models on Hugging Face Inference Providers (OpenAI-compatible router)."""

    name = "hf"

    def __init__(
        self,
        model: str | None = None,
        token: str | None = None,
        base_url: str | None = None,
        timeout: float = 60.0,
    ) -> None:
        self.model = (model or hf_default_model()).strip()
        self.token = (token if token is not None else hf_token()).strip()
        base = (base_url or os.environ.get("DEEPFALL_HF_BASE_URL", "").strip() or HF_ROUTER).rstrip("/")
        self.endpoint = base if base.endswith("/chat/completions") else f"{base}/chat/completions"
        self.timeout = timeout
        if not self.token:
            raise DeciderError(
                "Hugging Face token missing: set HF_TOKEN (or HUGGINGFACE_HUB_TOKEN / HUGGINGFACE_API_KEY)"
            )

    def headers(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self.token}", "Content-Type": "application/json"}

    def payload(self, state: Any, questions: dict) -> dict:
        state_text = state if isinstance(state, str) else json.dumps(state, ensure_ascii=False)
        questions_text = json.dumps(questions, ensure_ascii=False)
        return {
            "model": self.model,
            "messages": [
                {"role": "system", "content": HF_SYSTEM},
                {"role": "user", "content": f"STATE:\n{state_text}\n\nQUESTIONS:\n{questions_text}"},
            ],
            "temperature": 0,
            "max_tokens": 600,
        }

    def judge(self, state: Any, questions: dict) -> dict[str, Answer]:
        try:
            body = post_json(self.endpoint, self.payload(state, questions), self.headers(), timeout=self.timeout)
        except HttpError as exc:
            raise DeciderError(str(exc)) from None
        if isinstance(body, dict) and body.get("error") and not body.get("choices"):
            raise DeciderError(f"Hugging Face error: {str(body.get('error'))[:240]}")
        try:
            content = body["choices"][0]["message"]["content"]
        except (KeyError, IndexError, TypeError):
            raise DeciderError(f"unexpected Hugging Face response: {str(body)[:240]}") from None
        if isinstance(content, list):
            content = "".join(str(part.get("text", "")) for part in content if isinstance(part, dict))
        obj = _extract_json_object(str(content or ""))
        return parse_hf_answers(obj, questions)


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


HF_NAMES = ("hf", "huggingface")


def hf_model_from_spec(spec: str) -> str | None:
    """``hf`` -> default model, ``hf:<model>`` -> that model, anything else -> None."""
    low = (spec or "").strip().lower()
    if low in HF_NAMES:
        return hf_default_model()
    for prefix in ("hf:", "huggingface:"):
        if low.startswith(prefix):
            return (spec.split(":", 1)[1] or "").strip() or hf_default_model()
    return None


def make_decider(cfg: Config) -> Decider:
    """Resolve ``--decider`` into a live object.

    ``auto`` uses Clef when Cloudflare credentials are present, then Hugging Face
    when an HF token is present, then the local rules. ``off`` keeps only the
    static safety gate. ``DEEPFALL_DECIDER`` overrides ``auto``.
    """
    choice = (cfg.decider or "auto").strip()
    low = choice.lower()
    if low in LOCAL_NAMES:
        return LocalDecider()
    if low == "auto":
        override = os.environ.get("DEEPFALL_DECIDER", "").strip()
        if override and override.lower() != "auto":
            choice, low = override, override.lower()
            if low in LOCAL_NAMES:
                return LocalDecider()
        elif os.environ.get("CLOUDFLARE_ACCOUNT_ID") and os.environ.get("CLOUDFLARE_API_TOKEN"):
            choice, low = "clef-2", "clef-2"
        elif hf_token():
            choice, low = "hf", "hf"
        else:
            return LocalDecider()
    model = hf_model_from_spec(choice)
    if model is not None:
        return HuggingFaceDecider(model=model)
    return CloudflareDecider(model=choice)
