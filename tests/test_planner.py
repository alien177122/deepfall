import pytest

from deepfall.config import Config
from deepfall.planner import (
    DeepSeekPlanner,
    FakePlanner,
    LineSplitter,
    PlannerError,
    Turn,
    _payload,
    make_planner,
)


def test_line_splitter_streams_partial_chunks():
    s = LineSplitter()
    text = 'say "hi"\nclick 10 20\nnot a command\npress cmd+a'
    got = []
    for i in range(0, len(text), 4):
        got.extend(s.feed(text[i : i + 4]))
    got.extend(s.flush())
    assert [c.kind for c in got] == ["say", "click", "press"]
    assert s.ignored == ["not a command"]
    assert s.lines == ['say "hi"', "click 10 20", "not a command", "press cmd+a"]


def test_line_splitter_handles_trailing_newline():
    s = LineSplitter()
    got = s.feed('done "ok"\n')
    assert len(got) == 1 and got[0].args == ("ok",)
    assert s.flush() == []


def test_payload_multimodal_and_thinking():
    turn = Turn(goal="click it", frame_desc="1280x800px", image_b64="QUJD", app="Safari")
    body = _payload(Config(provider="deepseek:deepseek-flash"), turn)
    assert body["model"] == "deepseek-flash"
    assert body["stream"] is True
    assert body["stream_options"] == {"include_usage": True}
    assert body["thinking"] == {"type": "disabled"}
    user = body["messages"][1]["content"]
    assert user[0]["type"] == "text"
    assert user[1]["image_url"]["url"] == "data:image/jpeg;base64,QUJD"
    assert "Frontmost app: Safari" in user[0]["text"]

    body = _payload(Config(provider="deepseek:deepseek-flash", thinking="high"), turn)
    assert body["thinking"] == {"type": "enabled"}
    assert body["reasoning_effort"] == "high"

    body = _payload(Config(provider="deepseek:deepseek-flash", thinking="off"), turn)
    assert body["thinking"] == {"type": "disabled"}

    body = _payload(Config(provider="openai:gpt-x"), Turn(goal="g", frame_desc="d"))
    assert "thinking" not in body
    assert isinstance(body["messages"][1]["content"], str)


def test_deepseek_planner_streams_and_tracks_usage(monkeypatch):
    cfg = Config(provider="deepseek:deepseek-flash")
    monkeypatch.setenv("DEEPSEEK_API_KEY", "sk-test")
    captured = {}

    def fake_sse(url, payload, headers, timeout=90.0):
        captured.update(url=url, payload=payload, headers=headers)
        yield {"choices": [{"delta": {"reasoning_content": "hmm"}}]}
        yield {"choices": [{"delta": {"content": 'click 10 20\nsay "hel'}}]}
        yield {"choices": [{"delta": {"content": 'lo"\ndone "ok"'}}]}
        yield {"choices": [], "usage": {"prompt_tokens": 12, "completion_tokens": 5}}

    monkeypatch.setattr("deepfall.planner.post_sse", fake_sse)
    planner = DeepSeekPlanner(cfg)
    turn = Turn(goal="do it", frame_desc="100x100px", image_b64="QUJD")
    cmds = list(planner.plan(turn))
    assert [c.kind for c in cmds] == ["click", "say", "done"]
    assert cmds[1].args == ("hello",)
    assert planner.usage["completion_tokens"] == 5
    assert captured["url"] == "https://api.deepseek.com/chat/completions"
    assert captured["headers"]["Authorization"] == "Bearer sk-test"


def test_deepseek_planner_requires_key(monkeypatch):
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    with pytest.raises(PlannerError):
        DeepSeekPlanner(Config(provider="deepseek:deepseek-flash"))


def test_deepseek_planner_reports_stream_error(monkeypatch):
    monkeypatch.setenv("DEEPSEEK_API_KEY", "sk-test")
    monkeypatch.setattr(
        "deepfall.planner.post_sse",
        lambda *a, **k: iter([{"error": {"message": "rate limited"}}]),
    )
    planner = DeepSeekPlanner(Config())
    with pytest.raises(PlannerError, match="rate limited"):
        list(planner.plan(Turn(goal="x", frame_desc="y")))


def test_fake_planner_scripts():
    cfg = Config(provider="fake:once")
    turn = Turn(goal='click "it"', frame_desc="1x1px")
    cmds = list(FakePlanner(cfg).plan(turn))
    assert [c.kind for c in cmds] == ["say", "done"]
    assert cmds[0].args == ('click "it"',)

    cmds = list(FakePlanner(Config(provider="fake:demo")).plan(turn))
    assert cmds[0].kind == "note"
    assert cmds[-1].kind == "done"
    assert len(cmds) > 10

    cmds = list(FakePlanner(Config(provider="fake:custom"), script="move 1 2\nclick 3 4").plan(turn))
    assert [c.kind for c in cmds] == ["move", "click"]

    assert isinstance(make_planner(Config(provider="fake:once")), FakePlanner)
