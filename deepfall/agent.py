"""The agent loop: capture -> plan (streaming) -> gate -> decide -> execute."""

from __future__ import annotations

import sys
import time
from dataclasses import dataclass

from .ax import Accessibility, frontmost_app
from .config import Config
from .decider import CloudflareDecider, Decider
from .events import EventLog
from .executor import Executor, Outcome
from .frame import Frame, Screen
from .grammar import Command, GrammarError, fill_placeholders, instant, parse
from .ink import Ink
from .macinput import MacInput
from .planner import Planner, PlannerError, Turn, make_planner
from .safety import Context, Verdict, gate

CONFIDENT_ALLOW = 0.80


@dataclass
class Result:
    done: bool
    steps: int
    history: list[str]
    exit_code: int = 0
    verified: bool | None = None  # None = no decider / verification disabled


class Agent:
    def __init__(
        self,
        cfg: Config,
        log: EventLog | None = None,
        *,
        planner: Planner | None = None,
        decider: Decider | None = None,
        screen: Screen | None = None,
        ax: Accessibility | None = None,
        executor: Executor | None = None,
        ask=input,
    ) -> None:
        self.cfg = cfg
        self.log = log or EventLog()
        self.planner = planner or make_planner(cfg, self.log)
        self.decider = decider
        self.screen = screen or Screen(cfg)
        self.ax = ax or Accessibility()
        self.ink = Ink(cfg)
        self.executor = executor or Executor(cfg, self.log, ax=self.ax, ink=self.ink)
        self.ask = ask
        self.history: list[str] = []
        self.goal = ""
        self.feedback = ""
        self.current_app = ""
        self.current_frame: Frame | None = None

    # -- setup helpers ------------------------------------------------------
    def _prepare_frame(self, force: bool = True) -> Frame | None:
        try:
            frame = self.screen.capture(force=force)
        except Exception as exc:
            self.log.emit("error", f"screen capture failed: {exc}")
            return None
        self.current_frame = frame
        self.executor.set_frame(frame)
        mac = self.executor.mac or MacInput(self.cfg, frame.geometry)
        mac.geometry = frame.geometry
        self.executor.mac = mac
        self.log.emit("frame", frame.describe(), {"sha": frame.sha[:12], "blank": frame.blank})
        if frame.blank:
            self.log.emit("info", "frame is black/empty - grant Screen Recording to your terminal")
        return frame

    def _snapshot_elements(self):
        if self.cfg.no_ax:
            return []
        return self.ax.snapshot()

    def _frontmost(self) -> str:
        info = frontmost_app()
        if info and info[0]:
            return info[0]
        return ""

    # -- confirmation -------------------------------------------------------
    def _context(self, cmd: Command) -> Context:
        ctx = Context(app=self.current_app)
        if cmd.kind in ("press_ref", "type_ref", "focus_ref") and cmd.args:
            el = self.ax.element(int(cmd.args[0])) if self.ax.available else None
            ctx.element_secure = bool(el and el.secure)
        return ctx

    def _decider_opinion(self, cmd: Command, risk: str):
        if self.decider is None:
            return None
        try:
            answer = self.decider.confirm(self.goal, cmd.raw, self.current_app, risk)
        except Exception as exc:
            self.log.emit("info", f"decider {self.decider.name} failed: {exc}")
            return None
        self.log.emit(
            "decide",
            f"{self.decider.name}: {'allow' if answer.value else 'deny'} "
            f"({answer.confidence:.0%}) for {cmd.raw}",
            {"model": self.decider.model, "probability": answer.probabilities.get("true")},
        )
        return answer

    def _human(self, cmd: Command, verdict: Verdict) -> bool:
        if self.cfg.yes:
            return True
        if not sys.stdin.isatty():
            self.log.emit("skip", f"needs confirmation but no terminal (use --yes): {cmd.raw}")
            return False
        why = "; ".join(verdict.reasons) or "risky"
        try:
            reply = self.ask(f"Run `{cmd.raw}`? [{why}] [y/N] ")
        except (EOFError, KeyboardInterrupt):
            return False
        return reply.strip().lower() in ("y", "yes", "д", "да")

    def _confirm(self, cmd: Command, verdict: Verdict, ctx: Context) -> bool:
        """High risk goes to the human; paranoid medium goes to the decider."""
        if verdict.risk == "high":
            self._decider_opinion(cmd, verdict.risk)
            if self.cfg.yes:
                return True
            return self._human(cmd, verdict)

        opinion = self._decider_opinion(cmd, verdict.risk)
        if opinion is not None and opinion.confidence >= CONFIDENT_ALLOW:
            return bool(opinion.value)
        return self._human(cmd, verdict)

    # -- one command ----------------------------------------------------------
    def _run_command(self, cmd: Command) -> Outcome:
        ctx = self._context(cmd)
        verdict = gate(cmd, ctx, self.cfg.mode, paranoid=self.cfg.paranoid, yes=self.cfg.yes)
        if verdict.reasons and verdict.risk != "low" and self.cfg.verbose:
            self.log.emit("risk", f"{verdict.risk}: {cmd.raw} ({'; '.join(verdict.reasons)})")
        if verdict.blocked:
            reason = "; ".join(verdict.reasons) or "blocked"
            self.log.emit("skip", f"{cmd.raw} - {reason}")
            self.history.append(f"REFUSED `{cmd.raw}` ({reason})")
            self.feedback = f"refused: {reason}. Do not repeat it; choose another action."
            return Outcome(False, f"refused: {reason}", skipped=True)
        if verdict.needs_confirm and not self._confirm(cmd, verdict, ctx):
            self.log.emit("skip", f"{cmd.raw} - not confirmed")
            self.history.append(f"NOT CONFIRMED `{cmd.raw}`")
            self.feedback = "the user did not confirm that command; adapt instead of repeating it."
            return Outcome(False, "not confirmed", skipped=True)

        outcome = self.executor.execute(cmd)
        if cmd.kind != "say" and cmd.kind != "done":
            self.log.emit("cmd", f"{cmd.raw} -> {outcome.message}")
        elif cmd.kind == "done":
            self.log.emit("done", outcome.message)
        self.history.append(f"`{cmd.raw}` -> {outcome.message}")
        self.feedback = outcome.message if outcome.ok else f"failed: {outcome.message}"

        if self.ink.dirty and cmd.draws:
            self.ink.render(self.current_frame)
            self.ink.show()
        return outcome

    # -- instant commands ------------------------------------------------------
    def _instant(self, goal: str) -> list[Command] | None:
        lines = instant(goal)
        if not lines:
            return None
        frame = self.current_frame
        center = (frame.width / 2, frame.height / 2) if frame else (720.0, 450.0)
        pointer = None
        geom = frame.geometry if frame else None
        if geom is not None:
            from .screen import cursor_position

            raw = cursor_position()
            if raw is not None:
                pointer = geom.to_pixels(*raw)
        commands: list[Command] = []
        for line in lines:
            resolved = fill_placeholders(line, center, pointer)
            try:
                commands.append(parse(resolved))
            except GrammarError:
                return None
        return commands

    # -- main loop ---------------------------------------------------------------
    def run(self, goal: str) -> Result:
        started = time.time()
        self.goal = goal
        self.log.emit("goal", goal)
        self.log.emit(
            "info",
            f"mode={self.cfg.mode} planner={self.planner.name} decider={self.decider.name if self.decider else 'off'}",
        )

        # Instant utterances skip the planner entirely.
        if not self.cfg.no_instant:
            quick = self._instant(goal)
            if quick:
                self.log.emit("plan", "instant command (no model call)")
                for cmd in quick:
                    outcome = self._run_command(cmd)
                    if outcome.done:
                        break
                return Result(True, 1, self.history)

        done = False
        verified: bool | None = None
        steps = 0
        for step in range(max(1, self.cfg.max_steps)):
            if time.time() - started > self.cfg.max_seconds:
                self.log.emit("info", f"time limit reached ({self.cfg.max_seconds:.0f}s)")
                break
            steps = step + 1
            frame = self._prepare_frame(force=True)
            if frame is None:
                return Result(False, steps, self.history, exit_code=2, verified=verified)
            elements = self._snapshot_elements()
            self.current_app = self._frontmost()
            turn = Turn(
                goal=goal,
                frame_desc=frame.describe(),
                image_b64=frame.jpeg_b64(),
                app=self.current_app,
                elements=elements,
                history=self.history,
                scratch=self.executor.scratch,
                feedback=self.feedback,
                step=step,
            )
            self.feedback = ""
            produced = 0
            try:
                for cmd in self.planner.plan(turn):
                    if cmd.kind not in ("say", "note", "task_add", "task_activate", "task_done"):
                        produced += 1
                    if self.cfg.verbose and cmd.kind not in ("say", "done"):
                        self.log.emit("plan", cmd.raw)
                    outcome = self._run_command(cmd)
                    if outcome.done:
                        verdict = self._verify(goal)
                        if verdict is False:
                            # The decider disagrees with the planner: keep working with feedback.
                            verified = False
                            name = self.decider.name if self.decider else "decider"
                            self.history.append(f"VERIFY {name} says goal not met; continue")
                            self.feedback = (
                                "verification says the goal is not met yet. Look at the screen and history, "
                                "fix what is missing, and emit done only when the goal is really reached."
                            )
                            break
                        done = True
                        verified = verdict
                        break
            except PlannerError as exc:
                self.log.emit("error", f"planner failed: {exc}")
                return Result(False, steps, self.history, exit_code=2, verified=verified)
            except KeyboardInterrupt:
                self.log.emit("info", "interrupted")
                return Result(False, steps, self.history, exit_code=130, verified=verified)

            if done:
                break
            if produced == 0 and not self.feedback:
                self.feedback = "no valid command was produced; reply with exactly one command per line."
            if self.cfg.verbose:
                self.log.emit("info", f"step {steps} finished")

        if not done:
            self.log.emit("info", f"stopped after {steps} step(s) without done")
        return Result(done, steps, self.history, exit_code=0 if done else 1, verified=verified)

    def _verify(self, goal: str) -> bool | None:
        """Ask the decider whether the goal is really met.

        Returns True (met), False (not met: the planner gets feedback and keeps
        working), or None when verification is off or the decider has no opinion.
        """
        if self.decider is None or not self.cfg.verify:
            return None
        try:
            answer = self.decider.goal_met(goal, self.history)
        except Exception as exc:
            self.log.emit("info", f"goal check skipped: {exc}")
            return None
        self.log.emit(
            "decide",
            f"{self.decider.name}: goal {'looks met' if answer.value else 'may not be met'} "
            f"({answer.confidence:.0%})",
        )
        return bool(answer.value)

    def close(self) -> None:
        try:
            self.planner.close()
        finally:
            self.log.close()


def run_goal(cfg: Config, goal: str, *, quiet: bool = False) -> Result:
    """Convenience wrapper used by the CLI."""
    log = EventLog(quiet=quiet)
    planner = None
    try:
        decider = None
        if (cfg.decider or "auto").lower() not in ("off", "none"):
            from .decider import make_decider

            try:
                decider = make_decider(cfg)
            except Exception as exc:
                log.emit("error", f"decider unavailable: {exc}")
                return Result(False, 0, [], exit_code=2)
        planner = make_planner(cfg, log)
        agent = Agent(cfg, log, planner=planner, decider=decider)
        return agent.run(goal)
    except PlannerError as exc:
        log.emit("error", str(exc))
        return Result(False, 0, [], exit_code=2)
    finally:
        if planner is not None:
            try:
                planner.close()
            except Exception:
                pass
        log.close()
