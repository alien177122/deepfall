"""Command line: ``deepfall run|demo|doctor|decide|corpus|commands``."""

from __future__ import annotations

import argparse
import io
import json
import os
import shutil
import sys
import tempfile
from pathlib import Path

from PIL import Image, ImageDraw

from . import __version__
from .config import Config
from .decider import (
    HF_DEFAULT_MODEL,
    HF_NAMES,
    HF_ROUTER,
    MODELS,
    CloudflareDecider,
    DeciderError,
    HuggingFaceDecider,
    LocalDecider,
    hf_default_model,
    hf_token,
    make_decider,
)
from .grammar import parse_all
from .planner import FakePlanner, PlannerError, make_planner
from .prompts import SYSTEM

OK = "\u2713"
BAD = "\u2717"
WARN = "!"


def _row(mark: str, label: str, detail: str = "") -> None:
    print(f"  {mark} {label}" + (f" - {detail}" if detail else ""))


# -- run ----------------------------------------------------------------------
def cmd_run(args: argparse.Namespace) -> int:
    cfg = Config(
        provider=args.provider,
        decider=args.decider,
        mode=args.mode,
        max_steps=args.max_steps,
        max_seconds=args.max_seconds,
        max_width=args.max_width,
        timeout=args.timeout,
        base_url=args.base_url,
        key_env=dict(kv.split("=", 1) for kv in args.key_env),
        yes=args.yes,
        paranoid=args.paranoid,
        speak=args.speak,
        thinking=args.thinking,
        verbose=args.verbose,
        no_ax=args.no_ax,
        no_instant=args.no_instant,
        verify=getattr(args, "verify", True),
    )
    if cfg.mode not in ("dry-run", "background", "drive", "guide"):
        print(f"unknown mode: {cfg.mode}", file=sys.stderr)
        return 2
    if "." in cfg.vendor and cfg.vendor != "fake":
        # Ollama, LM Studio and similar local servers speak the OpenAI API.
        cfg.base_url = cfg.base_url or "http://127.0.0.1:11434/v1"
    goal = " ".join(args.goal).strip()
    if not goal:
        print("goal is empty", file=sys.stderr)
        return 2

    from .agent import run_goal

    result = run_goal(cfg, goal)
    return result.exit_code


# -- demo ---------------------------------------------------------------------
class DemoScreen:
    """Synthetic frame so the demo never reads the real screen."""

    def __init__(self, cfg: Config) -> None:
        self.cfg = cfg
        self.calls = 0

    def capture(self, force: bool = False):
        from .frame import Frame
        from .screen import Geometry

        self.calls += 1
        width, height = 1280, 800
        img = Image.new("RGB", (width, height), (18, 22, 32))
        draw = ImageDraw.Draw(img)
        for y in range(height):
            shade = int(18 + 30 * y / height)
            draw.line((0, y, width, y), fill=(shade, shade + 6, shade + 22))
        draw.rounded_rectangle((380, 280, 900, 520), radius=18, fill=(34, 42, 60), outline=(88, 104, 140), width=2)
        draw.text((420, 320), "deepfall demo window (synthetic)", fill=(210, 220, 240))
        buf = io.BytesIO()
        img.save(buf, format="PNG")
        png = buf.getvalue()
        import hashlib

        sha = hashlib.sha256(png).hexdigest()
        folder = Path(tempfile.mkdtemp(prefix="deepfall-demo-"))
        path = folder / "frame.png"
        path.write_bytes(png)
        geom = Geometry(width, height, float(width), float(height))
        return Frame(path, png, width, height, geom, sha)


def cmd_demo(args: argparse.Namespace) -> int:
    cfg = Config(
        provider="fake:demo",
        decider=args.decider,
        mode="dry-run",
        no_ax=True,
        paranoid=args.paranoid,
        max_steps=1,
        verbose=args.verbose,
    )
    from .agent import Agent
    from .events import EventLog

    log = EventLog(quiet=False)
    try:
        decider = LocalDecider() if args.decider in ("local", "auto") else make_decider(cfg)
    except DeciderError as exc:
        log.emit("error", str(exc))
        return 2
    planner = FakePlanner(cfg, delay=args.delay)
    agent = Agent(cfg, log, planner=planner, decider=decider, screen=DemoScreen(cfg))
    result = agent.run(args.goal)
    if agent.ink.last_path:
        log.emit("info", f"ink render: {agent.ink.last_path}")
    log.emit("info", f"session log: {agent.log.path}")
    log.close()
    return result.exit_code


# -- doctor -------------------------------------------------------------------
def cmd_doctor(args: argparse.Namespace) -> int:
    print(f"deepfall {__version__} - environment check\n")
    problems = 0

    py_ok = sys.version_info >= (3, 11)
    _row(OK if py_ok else BAD, "python", f"{sys.version.split()[0]} ({sys.executable})")
    problems += 0 if py_ok else 1

    _row(OK if shutil.which("screencapture") else BAD, "screencapture", shutil.which("/usr/sbin/screencapture") or "missing")
    _row(OK if Path("/usr/bin/open").exists() else WARN, "open", "/usr/bin/open")

    # Screen capture permission
    cfg = Config(max_width=1280)
    try:
        from .frame import Screen

        frame = Screen(cfg).capture(force=True)
        if frame.blank:
            _row(WARN, "screen capture", f"{frame.width}x{frame.height}px but the frame is black - grant Screen Recording")
            problems += 1
        else:
            _row(OK, "screen capture", f"{frame.describe()}, scale {frame.geometry.scale:.1f}")
    except Exception as exc:
        _row(BAD, "screen capture", str(exc)[:120])
        problems += 1

    # pyobjc + accessibility
    try:
        import Quartz  # type: ignore  # noqa: F401

        _row(OK, "pyobjc Quartz", "pointer and keyboard events available")
    except Exception:
        _row(WARN, "pyobjc Quartz", "not installed - pip install 'deepfall[macos]' (drive mode needs it)")
    from .ax import trust_status

    trusted = trust_status()
    if trusted is None:
        _row(WARN, "accessibility", "pyobjc ApplicationServices missing - pixel-only mode")
    elif trusted:
        _row(OK, "accessibility", "trusted - element actions (#N) available")
    else:
        _row(WARN, "accessibility", "not trusted - grant Accessibility to your terminal for #N actions")

    # Planner
    print("\n  Planner")
    key = os.environ.get("DEEPSEEK_API_KEY")
    if key:
        _row(OK, "DEEPSEEK_API_KEY", "set (deepseek:deepseek-flash)")
    else:
        _row(WARN, "DEEPSEEK_API_KEY", "not set - only fake/demo or local providers work")
    if args.live and key:
        from .http import HttpError, get_json

        base = os.environ.get("DEEPFALL_DS_BASE_URL", "https://api.deepseek.com").rstrip("/")
        try:
            models = get_json(f"{base}/models", {"Authorization": f"Bearer {key}"})
            ids = [m.get("id", "") for m in models.get("data", [])]
            has_flash = "deepseek-flash" in ids
            _row(OK if has_flash else WARN, "deepseek models", ", ".join(ids[:6]) or "empty list")
        except HttpError as exc:
            _row(BAD, "deepseek live check", str(exc)[:140])
            problems += 1

    # Decider
    print("\n  Decider (Cloudflare)")
    account = os.environ.get("CLOUDFLARE_ACCOUNT_ID")
    token = os.environ.get("CLOUDFLARE_API_TOKEN")
    wanted = os.environ.get("DEEPFALL_DECIDER", "clef-2")
    if account and token:
        _row(OK, "CLOUDFLARE_ACCOUNT_ID", "set")
        _row(OK, "CLOUDFLARE_API_TOKEN", "set")
        _row(OK if wanted in MODELS or "/" in wanted else WARN, "model", f"{wanted} -> {MODELS.get(wanted, wanted)}")
        gateway = os.environ.get("CLOUDFLARE_GATEWAY_ID")
        _row(OK if gateway else WARN, "CLOUDFLARE_GATEWAY_ID", gateway or "not set (direct Workers AI; optional for Clef)")
        if args.live:
            try:
                decider = CloudflareDecider(model=wanted)
                ans = decider.judge("The user said: click the blue button.", {
                    "is_click": {
                        "type": "noul",
                        "instructions": "Does `state` ask to click something?",
                        "criteria": {"true": "Click requested", "false": "No click requested"},
                    }
                })["is_click"]
                _row(OK, "live question", f"p={ans.probabilities.get('true', 0):.2f} ({decider.model})")
            except Exception as exc:
                _row(BAD, "live question", str(exc)[:140])
                problems += 1
    else:
        _row(WARN, "cloudflare", "no account/token - auto falls back to Hugging Face or local rules")
        _row(WARN, "CLOUDFLARE_ACCOUNT_ID", "not set")
        _row(WARN, "CLOUDFLARE_API_TOKEN", "not set")

    # Decider (Hugging Face)
    print("\n  Decider (Hugging Face)")
    hf_tok = hf_token()
    hf_model = hf_default_model()
    if hf_tok:
        var = next((n for n in ("HF_TOKEN", "HUGGINGFACE_HUB_TOKEN", "HUGGINGFACE_API_KEY", "HF_API_KEY") if os.environ.get(n)), "HF_TOKEN")
        _row(OK, var, f"set (router: {HF_ROUTER})")
        _row(OK, "model", hf_model)
        if args.live:
            try:
                hf_dec = HuggingFaceDecider(model=hf_model, token=hf_tok)
                ans = hf_dec.judge(
                    "The user said: click the blue button.",
                    {
                        "is_click": {
                            "type": "noul",
                            "instructions": "Does `state` ask to click something?",
                            "criteria": {"true": "Click requested", "false": "No click requested"},
                        }
                    },
                )["is_click"]
                _row(OK, "live question", f"p={ans.probabilities.get('true', 0):.2f} ({hf_dec.model})")
            except Exception as exc:
                _row(BAD, "live question", str(exc)[:140])
                problems += 1
    else:
        _row(WARN, "HF_TOKEN", f"not set - --decider hf and the auto fallback are unavailable (default model {HF_DEFAULT_MODEL})")

    # Safety corpus
    from .corpus import check_corpus, check_summary, corpus_status

    print("\n  Safety corpus (Hugging Face)")
    status = corpus_status()
    if status["loaded"]:
        _row(OK, "corpus", f"{status['rows']} incidents · {status['dataset']} ({status['license']})")
        check = check_corpus()
        if check.ok:
            _row(OK, "gate probes", check_summary(check))
        else:
            names = ", ".join(p.name for p in check.failures()[:4])
            _row(BAD, "gate probes", f"{check.failed}/{check.total} failed ({names}) - run: deepfall corpus --check")
            problems += 1
    else:
        _row(WARN, "corpus", "not loaded - run: deepfall corpus --refresh")

    print()
    if problems:
        print(f"{problems} item(s) need attention.")
    else:
        print("Everything ready.")
    return 0 if problems == 0 else 1


# -- decide -------------------------------------------------------------------
def cmd_decide(args: argparse.Namespace) -> int:
    cfg = Config(decider=args.decider)
    try:
        if (args.decider or "auto").lower() == "local":
            decider = LocalDecider()
        else:
            decider = make_decider(Config(decider=args.model or cfg.decider))
    except DeciderError as exc:
        print(f"decider error: {exc}", file=sys.stderr)
        return 2

    state = args.state
    if args.state_file:
        state = Path(args.state_file).read_text(encoding="utf-8")
    if not state:
        print("--state or --state-file is required", file=sys.stderr)
        return 2

    criteria = {}
    if args.type == "noul":
        criteria = {"true": "Yes", "false": "No"}
    for item in args.criteria or []:
        if "=" in item:
            k, v = item.split("=", 1)
            criteria[k.strip()] = v.strip()
    if not criteria and args.type in ("choice", "score"):
        print(f"--criteria is required for type {args.type}", file=sys.stderr)
        return 2
    question = {"type": args.type, "instructions": args.instructions}
    if criteria:
        question["criteria"] = list(criteria.values()) if args.type == "score" else criteria
    try:
        answers = decider.judge(state, {args.name: question})
    except DeciderError as exc:
        print(f"decider error: {exc}", file=sys.stderr)
        return 2
    out = {k: v.as_dict() for k, v in answers.items()}
    print(json.dumps({"decider": decider.name, "model": decider.model, "answers": out}, indent=2, ensure_ascii=False))
    return 0


# -- corpus -------------------------------------------------------------------
def cmd_corpus(args: argparse.Namespace) -> int:
    from .corpus import CorpusError, corpus_status, load_corpus, refresh_corpus, run_checks

    refreshed = None
    if args.refresh:
        try:
            refreshed = refresh_corpus(force=args.force)
        except CorpusError as exc:
            print(f"corpus error: {exc}", file=sys.stderr)
            return 2
    status = corpus_status()
    if not status["loaded"]:
        if args.json:
            print(json.dumps({"status": status, "check": None}, ensure_ascii=False, indent=2))
        else:
            print(f"no corpus loaded in {status['path']} - run: deepfall corpus --refresh")
        return 1
    incidents = load_corpus()
    check = run_checks(incidents)
    if args.json:
        payload = {"status": status, "check": check.as_dict()}
        if refreshed is not None:
            payload["refresh"] = refreshed
        print(json.dumps(payload, ensure_ascii=False, indent=2))
    else:
        print(
            f"deepfall corpus: {status['rows']} incidents from {status['dataset']} "
            f"({status['license']}, fetched {status['fetched_at']})"
        )
        print(f"  {status['url']}")
        print(f"  stored: {status['path']}")
        print(
            f"safety gate probes: {check.passed}/{check.total} passed · "
            f"{check.mapped_incidents}/{status['rows']} incidents mapped"
        )
        for probe in check.probes:
            mark = OK if probe.ok else BAD
            got = "blocked" if probe.blocked else probe.risk
            extra = "" if probe.ok else f" (expected {probe.expect}, got {got})"
            print(f"  {mark} {probe.name}{extra} · {probe.line}")
            if not probe.ok:
                mapped = f"{probe.mapped} incidents" + (f", e.g. {', '.join(probe.examples)}" if probe.examples else "")
                print(f"      mapped: {mapped}")
        if check.failed:
            print(f"\n{check.failed} probe(s) need attention in deepfall/safety.py.")
    return 0 if check.ok else 1


# -- commands -----------------------------------------------------------------
def cmd_commands(args: argparse.Namespace) -> int:
    print(SYSTEM.split("## Rules")[0].rstrip())
    return 0


# -- parser -------------------------------------------------------------------
def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="deepfall",
        description="Voice + screen agent for macOS. DeepSeek plans, Cloudflare Clef or Hugging Face decides.",
    )
    p.add_argument("--version", action="version", version=f"deepfall {__version__}")
    sub = p.add_subparsers(dest="command", required=True)

    r = sub.add_parser("run", help="run a goal")
    r.add_argument("goal", nargs="+", help="what to do, in any language")
    r.add_argument("--provider", default="deepseek:deepseek-flash", help="planner, e.g. deepseek:deepseek-flash or fake:once")
    r.add_argument("--decider", default="auto", help="auto | clef | clef-2 | clef-flash | clef-omni | jev | jev-1.14 | hf | hf:<model> | local | off")
    r.add_argument("--mode", default="dry-run", choices=("dry-run", "background", "drive", "guide"))
    r.add_argument("--base-url", default=None, help="OpenAI-compatible endpoint override")
    r.add_argument("--key-env", action="append", default=[], metavar="VENDOR=VAR", help="read this env var for the vendor key")
    r.add_argument("--thinking", default=None, help="off | low | medium | high (DeepSeek thinking)")
    r.add_argument("--max-steps", type=int, default=8)
    r.add_argument("--max-seconds", type=float, default=180.0)
    r.add_argument("--max-width", type=int, default=1280)
    r.add_argument("--timeout", type=float, default=90.0)
    r.add_argument("--yes", action="store_true", help="confirm risky actions automatically")
    r.add_argument("--paranoid", action="store_true", help="ask the decider about every non-trivial action")
    r.add_argument("--speak", action="store_true", help="read `say` lines aloud with macOS say")
    r.add_argument("--no-ax", action="store_true", help="do not read the accessibility tree")
    r.add_argument("--no-instant", action="store_true", help="always use the planner, even for instant utterances")
    r.add_argument("--no-verify", dest="verify", action="store_false", help="skip the decider goal_met check after done")
    r.add_argument("--verbose", action="store_true")
    r.set_defaults(func=cmd_run)

    d = sub.add_parser("demo", help="offline demo: scripted planner, local decider, synthetic screen")
    d.add_argument("--goal", default="Show the deepfall demo: every command is streamed, parsed and gated.")
    d.add_argument("--decider", default="local", help="local (default) | auto | clef-2 | ...")
    d.add_argument("--paranoid", action="store_true")
    d.add_argument("--delay", type=float, default=0.015, help="delay per streamed chunk, seconds")
    d.add_argument("--verbose", action="store_true")
    d.set_defaults(func=cmd_demo)

    doc = sub.add_parser("doctor", help="check permissions, dependencies, API keys and the safety corpus")
    doc.add_argument("--live", action="store_true", help="also call DeepSeek, Cloudflare and Hugging Face once")
    doc.set_defaults(func=cmd_doctor)

    dec = sub.add_parser("decide", help="ask the decision model one typed question")
    dec.add_argument("--type", default="noul", choices=("noul", "choice", "score"))
    dec.add_argument("--name", default="answer")
    dec.add_argument("--instructions", required=True)
    dec.add_argument("--criteria", action="append", default=[], metavar="KEY=VALUE")
    dec.add_argument("--state", default="")
    dec.add_argument("--state-file", default=None)
    dec.add_argument("--decider", default="auto")
    dec.add_argument("--model", default=None)
    dec.set_defaults(func=cmd_decide)

    cor = sub.add_parser("corpus", help="cyber-safety corpus from Hugging Face: refresh dumps and run safety gate probes")
    cor.add_argument("--refresh", action="store_true", help="download/update the latest datasets from Hugging Face")
    cor.add_argument("--force", action="store_true", help="re-download even if the revision is unchanged")
    cor.add_argument("--check", action="store_true", help="run the safety gate probes (default action)")
    cor.add_argument("--json", action="store_true", help="print machine-readable JSON")
    cor.set_defaults(func=cmd_corpus)

    c = sub.add_parser("commands", help="print the command grammar")
    c.set_defaults(func=cmd_commands)
    return p


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return int(args.func(args) or 0)


if __name__ == "__main__":
    raise SystemExit(main())
