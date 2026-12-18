import json

import pytest
from PIL import Image

from drift.actions import ActionParseError, parse_decision
from drift.agent import Agent
from drift.screen import frame_from_image


def _decision(*actions, thought="t"):
    return json.dumps({"thought": thought, "actions": list(actions)})


# ---- parsing ----------------------------------------------------------------

def test_parse_plain_and_fenced():
    d = parse_decision(_decision({"type": "click", "x": 10.4, "y": 20}))
    assert d.actions[0].x == 10 and d.actions[0].y == 20
    fenced = "Sure!\n```json\n" + _decision({"type": "key", "keys": "ctrl+l"}) + "\n```"
    assert parse_decision(fenced).actions[0].keys == ["ctrl", "l"]


def test_parse_bare_action_and_truncates_after_done():
    assert parse_decision('{"type":"wait","seconds":99}').actions[0].seconds == 10.0
    d = parse_decision(_decision({"type": "done", "message": "ok"}, {"type": "click", "x": 1, "y": 1}))
    assert [a.type for a in d.actions] == ["done"]


@pytest.mark.parametrize("raw", [
    "no json here",
    _decision({"type": "teleport"}),
    _decision({"type": "click", "x": "abc", "y": 1}),
    _decision({"type": "type"}),
    json.dumps({"actions": []}),
])
def test_parse_rejects_bad_output(raw):
    with pytest.raises(ActionParseError):
        parse_decision(raw)


# ---- screen scaling ----------------------------------------------------------

def test_frame_downscale_maps_back():
    f = frame_from_image(Image.new("RGB", (2560, 1440)), max_width=1280)
    assert (f.width, f.height) == (1280, 720)
    assert f.scale == 2.0 and (f.real_width, f.real_height) == (2560, 1440)
    small = frame_from_image(Image.new("RGB", (800, 600)), max_width=1280)
    assert small.scale == 1.0 and small.width == 800


# ---- agent loop with fakes ---------------------------------------------------

class FakeScreen:
    def capture(self):
        return frame_from_image(Image.new("RGB", (2560, 1440)))


class FakeController:
    def __init__(self):
        self.calls = []

    def execute(self, action, scale):
        self.calls.append((action.describe(), scale))


class ScriptedProvider:
    name = "scripted"

    def __init__(self, replies):
        self.replies, self.turns = list(replies), []

    def complete(self, turn):
        self.turns.append(turn)
        return self.replies.pop(0)


def make_agent(replies, **kw):
    ctl = FakeController()
    prov = ScriptedProvider(replies)
    kw.setdefault("settle", 0)
    return Agent(prov, FakeScreen(), ctl, **kw), ctl, prov


def test_runs_actions_with_scale_then_done():
    agent, ctl, _ = make_agent([
        _decision({"type": "click", "x": 100, "y": 50}, {"type": "type", "text": "hi"}),
        _decision({"type": "done", "message": "finished"}),
    ])
    r = agent.run("do it")
    assert r.status == "done" and r.message == "finished" and r.steps == 2
    assert ctl.calls == [("click(100,50)", 2.0), ("type('hi')", 2.0)]


def test_risky_denied_by_default_and_fed_back():
    agent, ctl, prov = make_agent([
        _decision({"type": "click", "x": 1, "y": 1, "risky": True}, {"type": "type", "text": "x"}),
        _decision({"type": "done", "message": "gave up"}),
    ])
    r = agent.run("send email")
    assert ctl.calls == []                      # nothing ran, rest of batch dropped
    assert r.status == "done"
    assert any("declined" in n for n in prov.turns[1].user_notes)


def test_risky_allowed_when_user_confirms_and_never_mode():
    agent, ctl, _ = make_agent(
        [_decision({"type": "click", "x": 1, "y": 1, "risky": True}), _decision({"type": "done"})],
        confirm_fn=lambda a: True,
    )
    agent.run("x")
    assert len(ctl.calls) == 1
    agent, ctl, _ = make_agent(
        [_decision({"type": "click", "x": 1, "y": 1, "risky": True}), _decision({"type": "done"})],
        confirm="never",
    )
    agent.run("x")
    assert len(ctl.calls) == 1


def test_dry_run_executes_nothing():
    agent, ctl, _ = make_agent(
        [_decision({"type": "click", "x": 1, "y": 1}), _decision({"type": "done"})], dry_run=True)
    assert agent.run("x").status == "done" and ctl.calls == []


def test_recovers_from_bad_reply_then_gives_up():
    agent, _, prov = make_agent(["garbage", _decision({"type": "done", "message": "ok"})])
    assert agent.run("x").status == "done"
    assert prov.turns[1].parse_error
    agent, _, _ = make_agent(["bad", "bad", "bad"])
    assert agent.run("x").status == "error"


def test_ask_answer_and_pause():
    agent, _, prov = make_agent(
        [_decision({"type": "ask", "message": "which?"}), _decision({"type": "done"})],
        ask_fn=lambda q: "the blue one")
    agent.run("x")
    assert any("the blue one" in n for n in prov.turns[1].user_notes)
    agent, _, _ = make_agent([_decision({"type": "ask", "message": "which?"})])
    assert agent.run("x").status == "asked"


def test_midtask_followup_and_stop():
    msgs = iter(["use dark mode", None, "stop"])
    agent, _, prov = make_agent(
        [_decision({"type": "wait", "seconds": 0}), _decision({"type": "wait", "seconds": 0})],
        interrupt_fn=lambda: next(msgs, None))
    r = agent.run("x")
    assert r.status == "stopped"
    assert "use dark mode" in prov.turns[1].user_notes


def test_max_steps_and_failsafe():
    agent, _, _ = make_agent([_decision({"type": "wait", "seconds": 0})] * 3, max_steps=3)
    assert agent.run("x").status == "max_steps"

    class FailSafeException(Exception):
        pass

    class Boom:
        def execute(self, a, s):
            raise FailSafeException()

    agent = Agent(ScriptedProvider([_decision({"type": "click", "x": 1, "y": 1})]),
                  FakeScreen(), Boom(), settle=0)
    assert agent.run("x").status == "stopped"
