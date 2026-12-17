import io

import pytest

from deepfall.agent import Agent, run_goal
from deepfall.cli import DemoScreen, main
from deepfall.config import Config
from deepfall.decider import LocalDecider
from deepfall.events import EventLog
from deepfall.executor import Executor
from deepfall.frame import Frame
from deepfall.grammar import parse
from deepfall.ink import Ink
from deepfall.planner import FakePlanner
from deepfall.screen import Geometry


@pytest.fixture
def data_dir(tmp_path, monkeypatch):
    monkeypatch.setenv("DEEPFALL_DATA", str(tmp_path))
    return tmp_path


def _log():
    return EventLog(quiet=True)


def test_dry_run_executor_covers_all_commands(data_dir):
    cfg = Config(mode="dry-run", no_ax=True)
    exc = Executor(cfg, _log())
    script = """\
move 10 20
click 10 20 left
click 10 20 right x2
double 5 6
drag 1 2 3 4
scroll 10 20 0 -400
hold mouse right
release mouse
type "hello"
press cmd+a
hold shift
release shift
wait 50
open "Safari"
note "remember this"
task add "first"
task activate t1
task done t1
say "spoken"
point 10 20 "here"
circle 10 20 30
arrow 1 2 3 4
highlight 1 2 3 4
point #1
point #2
point "no coords"
press #1
focus #1
type #1 "into field"
done "all done"
"""
    kinds = []
    for line in script.splitlines():
        cmd = parse(line)
        outcome = exc.execute(cmd)
        kinds.append((cmd.kind, outcome.ok, outcome.message))
        if cmd.kind not in ("point", "press_ref", "focus_ref", "type_ref"):
            assert outcome.ok, (cmd.kind, outcome.message)
    # Accessibility refs fail cleanly without pyobjc instead of crashing.
    assert all(not ok and "accessibility" in msg for kind, ok, msg in kinds if kind.endswith("_ref"))
    assert exc.scratch == ["remember this"]
    assert "t1" not in exc.tasks and exc.tasks.get("active") == "t1"
    # done came last
    assert kinds[-1][0] == "done" and kinds[-1][2] == "all done"


def test_ink_renders_png_and_clears(data_dir, tmp_path):
    cfg = Config(mode="dry-run")
    screen = DemoScreen(cfg)
    frame = screen.capture()
    ink = Ink(cfg)
    ink.add("point", 100, 100, "label")
    ink.add("circle", 200, 180, 40)
    ink.add("arrow", 10, 10, 120, 90)
    ink.add("highlight", 50, 50, 100, 60)
    path = ink.render(frame)
    assert path is not None and path.exists()
    from PIL import Image

    with Image.open(path) as img:
        assert img.size == (frame.width, frame.height)
    assert ink.dirty
    ink.clear()
    assert not ink.dirty


def test_agent_demo_script_dry_run(data_dir):
    cfg = Config(provider="fake:demo", mode="dry-run", no_ax=True, max_steps=1)
    log = _log()
    agent = Agent(
        cfg,
        log,
        planner=FakePlanner(cfg),
        decider=LocalDecider(),
        screen=DemoScreen(cfg),
    )
    result = agent.run("Show the deepfall demo.")
    assert result.done is True and result.exit_code == 0
    assert agent.ink.last_path is not None and agent.ink.last_path.exists()
    assert any("dry-run" in h or "would" in h for h in result.history)
    assert log.path is not None and log.path.exists()
    log.close()


def test_agent_instant_scroll_skips_planner(data_dir):
    cfg = Config(provider="deepseek:deepseek-flash", mode="dry-run", no_ax=True)
    log = _log()
    agent = Agent(cfg, log, planner=FakePlanner(cfg, script="move 1 2"), decider=LocalDecider(), screen=DemoScreen(cfg))
    result = agent.run("scroll down 300")
    assert result.done is True
    assert any("scroll 720 450 0 300" in h for h in result.history)
    assert not any("move 1 2" in h for h in result.history)
    log.close()


def test_agent_refuses_secure_ref_and_feeds_back(data_dir):
    cfg = Config(provider="fake:custom", mode="drive", no_ax=True, max_steps=1)
    log = _log()

    class FakeElement:
        secure = True

        def label(self):
            return "Password field"

    class FakeAX:
        available = True

        def snapshot(self):
            return []

        def element(self, index):
            return FakeElement()

    script = 'type #1 "hunter2"\ndone "stopped"\n'
    planner = FakePlanner(cfg, script=script)
    agent = Agent(cfg, log, planner=planner, decider=LocalDecider(), screen=DemoScreen(cfg), ax=FakeAX())
    result = agent.run("fill the form")
    assert any("REFUSED" in h and "secure field" in h for h in result.history)
    assert result.done is True
    log.close()


def test_agent_high_risk_not_confirmed_without_tty(data_dir, monkeypatch):
    cfg = Config(provider="fake:custom", mode="drive", no_ax=True, max_steps=1)
    log = _log()

    class FakeAX:
        available = False

        def snapshot(self):
            return []

    # type in a terminal is high risk; without a tty and without --yes it is skipped.
    planner = FakePlanner(cfg, script='type "rm -rf /"\ndone "ok"\n')

    class FakeApp:
        pass

    monkeypatch.setattr("deepfall.agent.frontmost_app", lambda: ("Terminal", 1))
    agent = Agent(cfg, log, planner=planner, decider=None, screen=DemoScreen(cfg), ax=FakeAX())
    agent.executor.mac = None
    # Force the high-risk classification through the app context.
    orig = agent._context
    agent._context = lambda cmd: (lambda c: setattr(c, "app", "Terminal") or c)(orig(cmd))
    result = agent.run("do something risky")
    assert any("NOT CONFIRMED" in h for h in result.history)
    log.close()


def test_run_goal_fake_demo(data_dir, monkeypatch):
    monkeypatch.setenv("DEEPFALL_DATA", str(data_dir))
    cfg = Config(provider="fake:demo", mode="dry-run", no_ax=True, max_steps=1, decider="off")
    result = run_goal(cfg, "hello", quiet=True)
    # Either the live screen capture works (done) or Screen Recording is missing (clean exit 2).
    assert result.exit_code in (0, 2)
    if result.exit_code == 0:
        assert result.done is True
    cfg = Config(provider="fake:once", mode="dry-run", no_ax=True, max_steps=1, decider="off")
    log = _log()
    agent = Agent(cfg, log, planner=FakePlanner(cfg), screen=DemoScreen(cfg))
    res = agent.run("hello world")
    assert res.done is True and res.exit_code == 0
    log.close()


def test_cli_demo_end_to_end(data_dir, capsys):
    code = main(["demo", "--delay", "0", "--paranoid"])
    out = capsys.readouterr().err
    assert code == 0
    assert "[goal]" in out and "[done]" in out and "demo complete" in out
    # After `done`, the decision layer checks whether the goal was met.
    assert "[decide] local: goal" in out


def test_cli_commands(capsys):
    assert main(["commands"]) == 0
    out = capsys.readouterr().out
    assert "click X Y" in out and "done" in out


def test_cli_decide_local(capsys):
    code = main([
        "decide", "--decider", "local", "--type", "noul",
        "--instructions", "Is the text polite?",
        "--state", "The user said: please and thank you.",
    ])
    assert code == 0
    out = capsys.readouterr().out
    assert '"decider": "local"' in out and '"value": true' in out


def test_cli_run_requires_goal_and_rejects_bad_mode(capsys):
    with pytest.raises(SystemExit) as exc:
        main(["run", "hello", "--mode", "bogus"])
    assert exc.value.code == 2
    assert "invalid choice" in capsys.readouterr().err


def test_cli_doctor_smoke(capsys):
    code = main(["doctor"])
    out = capsys.readouterr().out
    assert "deepfall" in out and "Planner" in out and "Decider" in out
    assert code in (0, 1)


class _TwoTurnPlanner(FakePlanner):
    """Streams a different script on each planner turn and records turn feedback."""

    def __init__(self, cfg, scripts):
        super().__init__(cfg)
        self.scripts = list(scripts)
        self.feedbacks = []
        self.seen_steps = []

    def plan(self, turn):
        from deepfall.planner import LineSplitter

        self.feedbacks.append(turn.feedback)
        self.seen_steps.append(turn.step)
        self.turns += 1
        text = self.scripts[min(self.turns - 1, len(self.scripts) - 1)]
        splitter = LineSplitter()
        yield from splitter.feed(text)
        yield from splitter.flush()


class _ScriptedDecider(LocalDecider):
    name = "scripted"
    model = "scripted"

    def __init__(self, verdicts):
        self.verdicts = list(verdicts)
        self.calls = []

    def goal_met(self, goal, actions):
        from deepfall.decider import Answer

        self.calls.append({"goal": goal, "actions": list(actions)})
        value = self.verdicts.pop(0) if self.verdicts else True
        p = 0.9 if value else 0.1
        return Answer("noul", value, p, {"true": p, "false": 1 - p})


def test_verify_rejection_feeds_back_and_continues(data_dir):
    cfg = Config(provider="fake:custom", mode="dry-run", no_ax=True, max_steps=3, no_instant=True)
    log = _log()
    planner = _TwoTurnPlanner(
        cfg,
        ['say "attempt one"\ndone "first try"\n', 'say "attempt two"\ndone "really done"\n'],
    )
    decider = _ScriptedDecider([False, True])
    agent = Agent(cfg, log, planner=planner, decider=decider, screen=DemoScreen(cfg))
    result = agent.run("open Safari")
    assert result.done is True
    assert result.verified is True
    assert result.steps == 2
    assert len(decider.calls) == 2
    assert any("VERIFY scripted says goal not met" in h for h in result.history)
    assert planner.feedbacks[0] == ""
    assert "verification says the goal is not met" in planner.feedbacks[1]
    assert planner.seen_steps == [0, 1]
    assert any("VERIFY" in action for action in decider.calls[1]["actions"])
    log.close()


def test_verify_rejection_on_last_step_fails(data_dir):
    cfg = Config(provider="fake:custom", mode="dry-run", no_ax=True, max_steps=1, no_instant=True)
    log = _log()
    planner = _TwoTurnPlanner(cfg, ['done "premature"\n'])
    decider = _ScriptedDecider([False])
    agent = Agent(cfg, log, planner=planner, decider=decider, screen=DemoScreen(cfg))
    result = agent.run("open Safari")
    assert result.done is False
    assert result.verified is False
    assert result.exit_code == 1
    assert result.steps == 1
    assert len(decider.calls) == 1
    log.close()


def test_verify_disabled_skips_decider(data_dir):
    cfg = Config(provider="fake:once", mode="dry-run", no_ax=True, max_steps=1, verify=False, no_instant=True)
    log = _log()
    decider = _ScriptedDecider([False])
    agent = Agent(cfg, log, planner=FakePlanner(cfg), decider=decider, screen=DemoScreen(cfg))
    result = agent.run("hello")
    assert result.done is True
    assert result.verified is None
    assert decider.calls == []
    log.close()


def test_verify_error_is_treated_as_no_opinion(data_dir):
    class BrokenDecider(LocalDecider):
        name = "broken"

        def goal_met(self, goal, actions):
            raise RuntimeError("API down")

    cfg = Config(provider="fake:once", mode="dry-run", no_ax=True, max_steps=1, no_instant=True)
    log = _log()
    agent = Agent(cfg, log, planner=FakePlanner(cfg), decider=BrokenDecider(), screen=DemoScreen(cfg))
    result = agent.run("hello")
    assert result.done is True
    assert result.verified is None
    log.close()
    # without a decider there is nothing to verify either
    agent2 = Agent(cfg, _log(), planner=FakePlanner(cfg), decider=None, screen=DemoScreen(cfg))
    res = agent2.run("hello")
    assert res.done is True and res.verified is None
