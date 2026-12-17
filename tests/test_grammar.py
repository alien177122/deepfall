import pytest

from deepfall.grammar import GrammarError, fill_placeholders, instant, parse, parse_all


def test_pointer_commands():
    assert parse("click 100 200").args == (100.0, 200.0, "left", 1)
    assert parse("click 10 20 right x2").args == (10.0, 20.0, "right", 2)
    assert parse("double 5 6").kind == "double"
    assert parse("drag 1 2 3 4").args == (1.0, 2.0, 3.0, 4.0)
    assert parse("scroll 10 20 0 -400").args == (10.0, 20.0, 0.0, -400.0)
    assert parse("move 1 2").kind == "move"
    assert parse("inspect 0 0 100 100").args == (0.0, 0.0, 100.0, 100.0)


def test_keyboard_and_text():
    assert parse('type "hello \\"world\\"\\n"').args == ('hello "world"\n',)
    assert parse('type #3 "new text"').args == (3, "new text")
    assert parse("press cmd+shift+t").args == ("cmd+shift+t",)
    assert parse("hold alt").args == ("alt",)
    assert parse("release space").args == ("space",)
    assert parse("wait 250").args == (250,)


def test_refs_and_state():
    assert parse("press #2").kind == "press_ref"
    assert parse("focus #4").args == (4,)
    assert parse('say "hi"').args == ("hi",)
    assert parse('done "all good"').args == ("all good",)
    assert parse("done").kind == "done"
    assert parse('note "remember"').kind == "note"
    assert parse('task add "do it"').kind == "task_add"
    assert parse("task done t1").kind == "task_done"


def test_ink_and_open():
    assert parse('point 10 20 "here"').kind == "point"
    assert parse("point #3").meta["ref"] == 3
    assert parse('open "Safari"').args == ("Safari",)
    assert parse("circle 1 2 30").args == (1.0, 2.0, 30.0)
    assert parse("arrow 1 2 3 4").kind == "arrow"
    assert parse("highlight 1 2 3 4").kind == "highlight"
    assert parse("clear").kind == "clear"


def test_prose_is_not_a_command():
    with pytest.raises(GrammarError):
        parse("I will click the button")
    with pytest.raises(GrammarError):
        parse("")
    cmds = parse_all('say "ok"\nthis is prose\nclick 1 2\nmore prose\n')
    assert [c.kind for c in cmds] == ["say", "click"]


def test_instant_utterances():
    assert instant("scroll down") == ["scroll CENTER 0 600"]
    assert instant("scroll up 200") == ["scroll CENTER 0 -200"]
    assert instant("next tab") == ["press control+tab"]
    assert instant("zoom in") == ["press cmd+="]
    assert instant("right click") == ["click POINTER right"]
    assert instant('type hello world') == ['type "hello world"']
    assert instant('open Safari') == ['open "Safari"']
    assert instant("make me a sandwich and book a flight") is None


def test_placeholders():
    out = fill_placeholders("click POINTER left", (640, 360), (10, 20))
    assert out == "click 10 20 left"
    out = fill_placeholders("scroll CENTER 0 600", (640, 360), None)
    assert out == "scroll 640 360 0 600"
