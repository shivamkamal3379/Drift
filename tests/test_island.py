"""The real island and the real agent together, drawn off-screen."""
import os
import time

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest  # noqa: E402
from test_agent import FakeBrain, FakeSession, click, pc  # noqa: E402, F401

pytest.importorskip("PySide6.QtWidgets")
from PySide6.QtCore import QEvent, QPoint, QPointF, Qt  # noqa: E402
from PySide6.QtGui import QKeyEvent  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from drift import island as island_mod  # noqa: E402
from drift import winput  # noqa: E402
from drift.agent import Agent  # noqa: E402
from drift.config import Config  # noqa: E402


@pytest.fixture
def ui(pc, monkeypatch, tmp_path):  # noqa: F811
    from drift import config
    monkeypatch.setattr(config, "HISTORY_FILE", tmp_path / "history.jsonl")
    monkeypatch.setattr(config, "CONFIG_FILE", tmp_path / "config.json")
    monkeypatch.setattr(island_mod.win32ui, "force_foreground", lambda hwnd: None)
    monkeypatch.setattr(island_mod.win32ui, "is_fullscreen", lambda hwnd: False)
    app = QApplication.instance() or QApplication([])
    u = island_mod.UI(Config(instant_commands=False, voice_engine="windows"), app)      # never a real microphone
    u.island._mouse.stop()
    yield u
    for t in (u._fg_timer, u._top_timer, u.island._tick, u.island._breath, u._voice_rest, u.overlay._timer, u.island._collapse_timer):
        t.stop()
    u.tray.hide()
    u.island.close()
    u.overlay.close()


def until(cond, secs=8.0):
    end = time.monotonic() + secs
    while time.monotonic() < end:
        QApplication.processEvents()
        if cond():
            return True
        time.sleep(0.005)
    return False


def go(ui, *replies, hook=None, task="do it"):
    s = FakeSession(replies, hook)
    ui.agent = Agent(ui.cfg, FakeBrain(s), ui)
    ui.island.open_input(False)
    ui.island.edit.setText(task)
    ui.island._submit()
    return s


def state(ui, name):
    return lambda: ui.island.state == name


def test_a_task_from_typing_to_answer(ui, pc):  # noqa: F811
    go(ui, {"say": "Clicking", "actions": [click()]}, {"done": True, "answer": "All set"})
    assert until(state(ui, "answer")) and ui.island.text == "All set"
    assert [d[0] for d in pc.did] == ["click"] and not ui.agent.busy


@pytest.mark.parametrize("hit,clicked", [("allow", 1), ("deny", 0)])
def test_permission_buttons(ui, pc, hit, clicked):  # noqa: F811
    go(ui, {"actions": [click("Send")]}, {"done": True, "answer": "ok"})
    assert until(state(ui, "confirm")) and pc.did == []
    ui.island._hit(hit)
    assert until(state(ui, "answer")) and len(pc.did) == clicked


def test_an_enter_meant_for_another_window_is_not_permission(ui, pc):  # noqa: F811
    go(ui, {"actions": [click("Send")]}, {"done": True, "answer": "ok"})
    assert until(state(ui, "confirm"))
    enter = QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_Return, Qt.KeyboardModifier.NoModifier)
    ui.island.keyPressEvent(enter)
    assert ui.island.state == "confirm"
    ui.island.t0 -= 1
    ui.island.keyPressEvent(enter)
    assert until(state(ui, "answer")) and len(pc.did) == 1


def test_stop_while_asking_permission(ui, pc):  # noqa: F811
    go(ui, {"actions": [click("Send")]})
    assert until(state(ui, "confirm"))
    ui.agent.request_stop("Stopped.")
    assert until(lambda: ui.island.state == "answer" and not ui.agent.busy, 4)
    assert ui.island.text == "Stopped." and pc.did == []


def test_talking_mid_task(ui, pc):  # noqa: F811
    opened = []

    def hook(n):
        if n == 1:
            ui.post(ui.island.open_input, False)
            ui.post(lambda: opened.append(1))
            while not opened:
                time.sleep(0.005)
    s = go(ui, {"say": "Clicking red", "actions": [click("Red")]}, {"done": True, "answer": "ok"}, hook=hook)
    assert until(lambda: bool(opened) and len(s.asked) == 1)
    until(lambda: False, 0.4)
    assert ui.island.state == "type" and pc.did == [], "it must hold still while the user types"
    ui.island.edit.setText("no, the blue one")
    ui.island._submit()
    assert until(state(ui, "answer")) and pc.did == [] and "no, the blue one" in s.asked[1]


def test_opening_and_leaving_the_box_mid_task_continues(ui, pc):  # noqa: F811
    opened = []

    def hook(n):
        if n == 1:
            ui.post(ui.island.open_input, False)
            ui.post(lambda: opened.append(1))
            while not opened:
                time.sleep(0.005)
    go(ui, {"actions": [click()]}, {"done": True, "answer": "ok"}, hook=hook)
    assert until(lambda: bool(opened))
    until(lambda: False, 0.2)
    ui.island.close_input()
    assert ui.island.state == "work"
    assert until(state(ui, "answer")) and len(pc.did) == 1


def test_everything_rests_when_nothing_happens(ui):
    ui.island.set_state("work", "x")
    ui.overlay.ripple(50, 50)
    ui.island.set_state("idle")
    assert until(lambda: not ui.island._tick.isActive() and not ui.overlay._timer.isActive(), 4)
    assert not ui.overlay.isVisible()


def test_long_answers_fit_and_copy_gives_everything(ui):
    text = "A long line of words to wrap. " * 120
    ui.island.set_state("answer", text)
    assert ui.island._target_rect().bottom() < ui.island.H and ui.island._shown.endswith("…")
    ui.island._hit("copy")
    assert QApplication.clipboard().text() == text


def test_up_arrow_recalls_earlier_tasks(ui, monkeypatch):
    monkeypatch.setattr(ui, "recent_tasks", lambda: ["first", "second"])
    ui.agent = None
    ui.island.open_input(False)

    def press(k):
        ui.island.eventFilter(ui.island.edit, QKeyEvent(QEvent.Type.KeyPress, k, Qt.KeyboardModifier.NoModifier))
        return ui.island.edit.text()
    assert [press(Qt.Key.Key_Up), press(Qt.Key.Key_Up), press(Qt.Key.Key_Down), press(Qt.Key.Key_Down)] == \
        ["second", "first", "second", ""]


def test_only_the_pill_takes_clicks(ui):
    c = ui.island.rect_.center()
    assert ui.island._inside(c) and not ui.island._inside(QPointF(c.x(), ui.island.rect_.bottom() + 6))
    assert isinstance(ui.island.mapToGlobal(QPoint(0, 0)), QPoint)


def listen(ui, pc):  # noqa: F811
    ui.agent = Agent(ui.cfg, FakeBrain(), ui)
    ui.island.open_input(True)


def test_voice_waits_for_the_shortcut_to_be_released(ui, pc, monkeypatch):  # noqa: F811
    held = [True]
    monkeypatch.setattr(winput, "modifiers_down", lambda: held[0])
    listen(ui, pc)
    until(lambda: False, 0.5)
    assert pc.did == []
    held[0] = False
    assert until(lambda: pc.did == [("press", "win+h")], 2)


def test_closing_at_once_never_starts_voice_in_another_app(ui, pc):  # noqa: F811
    listen(ui, pc)
    ui.island.close_input()
    until(lambda: False, 0.5)
    assert pc.did == [] and ui.island.state == "idle"


def test_typing_by_hand_while_listening_never_sends_by_itself(ui, pc, monkeypatch):  # noqa: F811
    monkeypatch.setattr(winput, "modifiers_down", lambda: False)
    ui.cfg.voice_pause = -0.8
    listen(ui, pc)
    assert until(lambda: bool(ui.island._voice["on"]))
    ui.island.type_by_hand()
    ui.island.edit.setText("delete all my")
    until(lambda: False, 0.7)
    assert ui.island.state == "type" and not ui.agent.busy and ui.island.edit.text() == "delete all my"


def test_dictated_text_still_sends_itself(ui, pc, monkeypatch):  # noqa: F811
    monkeypatch.setattr(winput, "modifiers_down", lambda: False)
    ui.cfg.voice_pause = -0.8
    ui.agent = Agent(ui.cfg, FakeBrain(FakeSession([{"done": True, "answer": "hi"}])), ui)
    ui.island.open_input(True)
    assert until(lambda: bool(ui.island._voice["on"]))
    ui.island.edit.setText("say hi")
    assert until(state(ui, "answer")) and ui.island.text == "hi"


def test_voice_that_cannot_start_leaves_a_box_to_type_in(ui, pc, monkeypatch):  # noqa: F811
    def blocked(keys):
        raise OSError("blocked")
    monkeypatch.setattr(winput, "modifiers_down", lambda: False)
    monkeypatch.setattr(winput, "press", blocked)
    listen(ui, pc)
    assert until(state(ui, "type"), 2)


def test_a_result_never_wipes_what_you_are_typing(ui):
    ui.agent = None
    ui.island.open_input(False)
    ui.island.edit.setText("half a sentence")
    ui.finish("The model is offline.", False)
    until(lambda: False, 0.2)
    assert ui.island.state == "type" and ui.island.edit.text() == "half a sentence"
    ui.island.close_input()
    assert ui.island.state == "answer" and ui.island.text == "The model is offline."


def test_clicking_away_from_an_empty_box_closes_it(ui):
    ui.agent = None
    ui.island.open_input(False)
    ui.island.watch_focus(False)              # the focus hasn't reached us yet
    assert ui.island.state == "type"
    ui.island.watch_focus(True)
    ui.island.edit.setText("keep this")
    ui.island.watch_focus(False)
    assert ui.island.state == "type"
    ui.island.edit.clear()
    ui.island.watch_focus(False)
    assert ui.island.state == "idle"


def test_the_pill_shrinks_after_allowing(ui, pc):  # noqa: F811
    answers = []
    ui.island.ask_confirm("Allow this?", answers.append)
    until(lambda: False, 0.8)
    ui.island._finish_confirm(True)
    assert until(lambda: ui.island.rect_.height() < 50, 2) and until(lambda: answers == [True], 2)


def test_window_styles_change_only_on_the_gui_thread(ui, monkeypatch):
    import threading
    seen = []
    monkeypatch.setattr(island_mod.win32ui, "set_click_through", lambda h, on: seen.append((threading.get_ident(), on)))
    t = threading.Thread(target=lambda: (ui.passthrough(True), ui.passthrough(False)))
    t.start()
    assert until(lambda: len(seen) == 2) and seen == [(threading.get_ident(), True), (threading.get_ident(), False)]
    t.join()


class FakeListener:
    made = []

    def __init__(self, on_level, on_text, on_done, on_error, languages, pause, keep=False):
        self.on_level, self.on_text, self.on_done, self.on_error = on_level, on_text, on_done, on_error
        self.languages, self.keep = languages, keep
        self.cancelled = self.finished = self.silent = False
        FakeListener.made.append(self)

    def start(self):
        return self

    def cancel(self):
        self.cancelled = True

    def finish(self):
        self.finished = True


@pytest.fixture
def ears(ui, monkeypatch):
    from drift import speech
    FakeListener.made = []
    monkeypatch.setattr(speech, "Listener", FakeListener)
    monkeypatch.setattr(speech, "installed", lambda: True)
    ui.cfg.voice_engine, ui.cfg.voice_languages, ui.cfg.voice_live = "local", "en, hi", False
    return FakeListener.made


def test_talking_needs_no_windows_dictation(ui, pc, ears):  # noqa: F811
    ui.agent = Agent(ui.cfg, FakeBrain(FakeSession([{"done": True, "answer": "Playing"}])), ui)
    ui.island.open_input(True)
    ears[0].on_level(0.5)
    ears[0].on_text("play lo-fi")
    assert until(lambda: ui.island.edit.text() == "play lo-fi") and ui.island.state == "listen"
    assert ears[0].languages == ["en", "hi"] and ui.island._level > 0
    ears[0].on_done("Play lo-fi music.")
    assert until(state(ui, "answer")) and ui.island.text == "Playing"
    assert pc.did == [], "no Win+H, no keys at all"


def test_silence_closes_the_box(ui, pc, ears):  # noqa: F811
    listen(ui, pc)
    ears[0].on_done("")
    assert until(state(ui, "idle"))


def test_a_muted_microphone_is_mentioned(ui, pc, ears):  # noqa: F811
    listen(ui, pc)
    ears[0].silent = True
    ears[0].on_done("")
    assert until(state(ui, "toast")) and "muted" in ui.island.text


def test_escape_turns_the_microphone_off(ui, pc, ears):  # noqa: F811
    listen(ui, pc)
    ui.island.close_input()
    ears[0].on_done("too late")
    until(lambda: False, 0.1)
    assert ears[0].cancelled and ui.island.state == "idle" and not ui.agent.busy


def test_enter_while_talking_sends_the_whole_sentence(ui, pc, ears):  # noqa: F811
    listen(ui, pc)
    ears[0].on_text("open")
    until(lambda: False, 0.1)
    ui.island._submit()
    assert ears[0].finished and ui.island.state == "listen" and not ui.agent.busy


def test_a_missing_microphone_leaves_a_box_to_type_in(ui, pc, ears):  # noqa: F811
    listen(ui, pc)
    ears[0].on_error("No microphone found. Plug one in.")
    assert until(state(ui, "type")) and "microphone" in ui.island.edit.placeholderText()


def test_the_voice_model_is_fetched_on_first_use(ui, pc, ears, monkeypatch):  # noqa: F811
    from drift import speech
    asked = []
    monkeypatch.setattr(speech, "installed", lambda: False)
    monkeypatch.setattr(speech, "download", lambda progress: (asked.append(1), progress(0.42)))
    listen(ui, pc)
    assert ui.island.state == "type" and until(lambda: "42%" in ui.island.edit.placeholderText())
    assert asked == [1] and ears == []


def test_the_orb_keeps_moving_at_rest(ui, monkeypatch):
    painted = []
    orig = type(ui.island)._orb
    monkeypatch.setattr(type(ui.island), "_orb", lambda s, p, c, *a, **k: (painted.append(c.x()), orig(s, p, c, *a, **k)))
    until(lambda: not ui.island._tick.isActive(), 3)
    painted.clear()
    until(lambda: False, 0.6)
    assert 3 <= len(painted) <= 12 and len(set(painted)) > 2


# ---------------------------------------------------------------- live: one click, many requests

SESSIONS = []


def press(ui):
    from PySide6.QtGui import QMouseEvent
    at = ui.island.rect_.center()
    ui.island.mousePressEvent(QMouseEvent(QEvent.Type.MouseButtonPress, at, at, Qt.MouseButton.LeftButton,
                                          Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier))


@pytest.fixture
def live(ui, pc, ears):  # noqa: F811
    """`live(replies, replies, ...)`: one list of model replies per task. Returns the one listener."""
    ui.cfg.voice_live = True

    def begin(*tasks, hook=None):
        SESSIONS[:] = [FakeSession(r, hook) for r in tasks]
        ui.agent = Agent(ui.cfg, FakeBrain(*SESSIONS), ui)
        ui.island.open_input(True)
        assert ears[0].keep and ui.island.live
        return ears[0]
    return begin


def answer(ui, text):
    return lambda: ui.island.state == "answer" and ui.island.text == text and not ui.agent.busy


def test_live_listening_takes_one_request_after_another(ui, live, ears):
    ear = live([{"done": True, "answer": "Photo taken"}], [{"done": True, "answer": "Closed"}])
    ear.on_done("Take a photo.")
    assert until(answer(ui, "Photo taken"))
    assert not ear.cancelled, "the microphone must stay on after a task"
    ear.on_text("Close the")
    assert until(lambda: ui.island._overheard == "Close the")
    ear.on_done("Close the camera.")
    assert until(answer(ui, "Closed"))
    ui.island.set_state("idle")
    assert ui.island.state == "live" and len(ears) == 1 and not ear.cancelled


def test_the_next_click_turns_live_listening_off(ui, live, ears):
    ear = live([{"done": True, "answer": "ok"}])
    ui.island.close_input(end=False)              # the box closes by itself, the microphone stays on
    assert ui.island.state == "live" and not ear.cancelled
    ui.island.rect_ = ui.island._target_rect()
    press(ui)
    assert ear.cancelled and ui.island.state == "idle" and not ui.island.live
    ear.on_done("too late")
    until(lambda: False, 0.2)
    assert not ui.agent.busy and ui.island.state == "idle"
    ui.island.open_input(True)
    assert len(ears) == 2 and ui.island.live, "and the click after that turns it on again"


def test_a_click_while_it_works_only_turns_the_microphone_off(ui, live):
    ear = live([{"actions": [click()]}, {"done": True, "answer": "ok"}],
               hook=lambda n: time.sleep(0.4))
    ear.on_done("do it")
    assert until(state(ui, "work")) and until(lambda: ui.agent.busy)
    ui.island.end_live()
    assert ear.cancelled and ui.island.state == "work"
    assert until(answer(ui, "ok")) and not ui.island.live


def test_what_is_said_during_a_task_reaches_the_model_at_the_next_step(ui, live, pc):  # noqa: F811
    box = {}

    def hook(n):
        if n == 1:
            box["ear"].on_done("Then close it.")
            time.sleep(0.4)
    box["ear"] = live([{"actions": [click()]}, {"done": True, "answer": "Both done"}], hook=hook)
    box["ear"].on_done("Open the camera.")
    assert until(answer(ui, "Both done"))
    assert "Then close it." in SESSIONS[0].asked[1]
    assert any(d[0] == "click" for d in pc.did), "the step it was on is still finished"


def test_what_is_said_as_a_task_ends_becomes_the_next_one(ui, live):
    box = {}

    def hook(n):
        if not box.get("sent"):
            box["sent"] = True
            box["ear"].on_done("Now open Word.")
            time.sleep(0.3)
    box["ear"] = live([{"done": True, "answer": "One"}], [{"done": True, "answer": "Two"}], hook=hook)
    box["ear"].on_done("First thing.")
    assert until(answer(ui, "Two"))


def test_saying_stop_stops_the_task_but_not_the_listening(ui, live):
    ear = live([{"actions": [{"do": "wait", "seconds": 9}]}])
    ear.on_done("Do something long.")
    assert until(lambda: ui.agent.busy and ui.agent._steps == 1)
    ear.on_done("Stop!")
    assert until(answer(ui, "Stopped.")) and ui.island.live and not ear.cancelled


def test_talk_that_is_not_for_drift_leaves_no_trace(ui, live, pc):  # noqa: F811
    ear = live([{"ignore": True}])
    ui.island.close_input(end=False)
    ear.on_done("And then she said to him, let's go home.")
    assert until(lambda: ui.agent.busy) and until(lambda: not ui.agent.busy and ui.island.state == "live")
    assert pc.did == [] and not hasattr(pc, "history") and not ui.agent._recent


@pytest.mark.parametrize("text", ["Okay.", "Thank you so much!", "Hmm."])
def test_small_talk_costs_nothing(ui, live, text):
    ear = live()
    ui.island.close_input(end=False)
    ear.on_done(text)
    until(lambda: False, 0.2)
    assert not ui.agent.busy and ui.island.state == "live"


def test_a_voice_can_decline_but_never_allow(ui, live):
    ear, answers = live(), []
    ui.island.close_input(end=False)
    ui.island.ask_confirm("Allow this?", answers.append)
    for text in ("Yes.", "Allow it.", "Yes, do it."):
        ear.on_done(text)
    until(lambda: False, 0.3)
    assert ui.island.state == "confirm" and answers == []
    ear.on_done("No!")
    assert until(lambda: answers == [False], 2)


def test_the_microphone_is_off_while_typing_and_back_afterwards(ui, live, ears):
    ear = live([{"done": True, "answer": "ok"}])
    ui.island.type_by_hand()
    assert ear.cancelled and ui.island.live
    ui.island.edit.setText("hello")
    ui.island._submit()
    assert until(answer(ui, "ok")) and len(ears) == 2 and not ears[1].cancelled


def test_live_listening_goes_on_when_another_window_is_clicked(ui, live):
    ear = live()
    ui.island.watch_focus(True)
    ui.island.watch_focus(False)
    assert ui.island.state == "live" and not ear.cancelled


def test_escape_ends_live_listening(ui, live):
    ear = live()
    ui.island.close_input()
    assert ui.island.state == "idle" and ear.cancelled and not ui.island.live


def test_saying_stop_listening_turns_the_microphone_off(ui, live):
    ear = live()
    ui.island.close_input(end=False)
    ear.on_done("Stop listening.")
    assert until(state(ui, "idle")) and ear.cancelled


def test_locking_the_pc_turns_the_microphone_off(ui, live, monkeypatch):
    ear = live()
    ui.island.close_input(end=False)
    monkeypatch.setattr(island_mod.win32ui, "is_locked", lambda: True)
    ui._keep_on_top()
    assert ear.cancelled and ui.island.state == "idle"


def test_an_unplugged_microphone_ends_live_listening(ui, live, ears):
    ear = live()
    ui.island.close_input(end=False)
    ear.on_error("The microphone stopped working.")
    assert until(state(ui, "toast")) and not ui.island.live and len(ears) == 1


def test_live_listening_stays_in_sight_over_full_screen_apps(ui, live, monkeypatch):
    monkeypatch.setattr(island_mod.win32ui, "is_fullscreen", lambda hwnd: True)
    live()
    ui.island.close_input(end=False)
    ui._track_foreground()
    assert ui.island.isVisible(), "an open microphone must always be visible"
    ui.island.end_live()
    ui._track_foreground()
    assert not ui.island.isVisible()


@pytest.mark.parametrize("st", ["live", "answer", "confirm", "work", "toast"])
def test_every_state_can_be_drawn_while_live(ui, live, st):
    live()
    ui.island.close_input(end=False)
    for heard in ("", "open the camera"):
        ui.island.set_state(st, "Some text" if st != "live" else heard)
        ui.island._heard(heard)
        ui.island._level = 0.4
        assert not ui.island.grab().isNull()
