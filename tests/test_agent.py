"""The agent loop against a fake screen, fake input and a scripted model."""
import json
import threading
import time

import pytest
from PIL import Image

from drift import agent as agent_mod
from drift import screen
from drift.agent import Agent
from drift.config import Config
from drift.providers.base import BrainError


class FakeSession:
    cost = 0.0

    def __init__(self, replies, hook=None):
        self.replies, self.asked, self.killed, self.hook = list(replies), [], False, hook

    def ask(self, content, timeout=0, cancelled=None):
        self.asked.append(content[-1]["text"])
        if self.hook:
            self.hook(len(self.asked))
        r = self.replies.pop(0)
        if isinstance(r, Exception):
            raise r
        return r if isinstance(r, str) else json.dumps(r)

    def kill(self):
        self.killed = True


class FakeBrain:
    def __init__(self, *sessions):
        self.sessions = list(sessions)

    def take(self):
        return self.sessions.pop(0)

    fresh = take

    def prewarm(self):
        pass


class FakeUI:
    def __init__(self, allow=True):
        self.allow, self.asked, self.done, self.log = allow, [], threading.Event(), []

    def confirm(self, q):
        self.asked.append(q)
        return self.allow

    def finish(self, answer, ok):
        self.answer, self.ok = answer, ok
        self.done.set()

    def __getattr__(self, name):
        return lambda *a, **k: self.log.append((name, a))


@pytest.fixture
def pc(monkeypatch, tmp_path):
    """A pretend PC: `pc.did` lists the input, `pc.pos` is the mouse, `pc.shade` the screen's color."""
    class PC:
        did, pos, shade, title, process, window, still = [], (10, 10), 0, "Editor", "editor.exe", 1, False
    pc = PC()
    pc.did = []

    def look():
        return Image.new("L", (100, 100), pc.shade)

    def act(name):
        def f(*a, **k):
            pc.did.append((name, *a))
            if not pc.still:
                pc.shade = (pc.shade + 60) % 256
            if name in ("click", "move", "scroll"):
                pc.pos = (a[0], a[1])
            return len(a[0]) if name == "type_text" else None
        return f
    for name in ("click", "press", "type_text", "scroll", "drag", "move"):
        monkeypatch.setattr(agent_mod.winput, name, act(name))
    monkeypatch.setattr(agent_mod.winput, "cursor_pos", lambda: pc.pos)
    monkeypatch.setattr(agent_mod.winput, "release_all_modifiers", lambda: None)
    monkeypatch.setattr(screen, "capture", lambda: screen.Shot(0, 0, 200, 200, 100, 100, "x", look()))
    monkeypatch.setattr(screen, "glance", look)
    monkeypatch.setattr(screen, "foreground_title", lambda: pc.title)
    monkeypatch.setattr(screen, "foreground_process", lambda: pc.process)
    monkeypatch.setattr(screen, "foreground_window", lambda: pc.window)
    monkeypatch.setattr(agent_mod, "append_history", lambda e: setattr(pc, "history", e))
    return pc


def run(session, task="do it", mode="drive", ui=None, **kw):
    ui = ui or FakeUI()
    sessions = session if isinstance(session, list) else [session]
    a = Agent(Config(instant_commands=False), FakeBrain(*sessions), ui, **kw)
    a.start(task, mode)
    assert ui.done.wait(10), "the task never finished"
    return a, ui


def click(label="Button", **kw):
    return {"do": "click", "x": 50, "y": 50, "label": label, **kw}


def test_finishes_and_counts_steps(pc):
    s = FakeSession([{"say": "a", "actions": [click()]}, {"done": True, "answer": "All set"}])
    _, ui = run(s)
    assert (ui.answer, ui.ok) == ("All set", True)
    assert pc.did == [("click", 100, 100, "left", 1)]
    assert pc.history["steps"] == 2


def test_moving_the_mouse_while_the_model_thinks_is_fine(pc):
    s = FakeSession([{"actions": [click()]}, {"actions": [{"do": "type", "text": "hi"}]}, {"done": True, "answer": "ok"}],
                    hook=lambda n: setattr(pc, "pos", (n * 300, n * 200)))
    _, ui = run(s)
    assert ui.ok, ui.answer


def test_moving_the_mouse_while_it_acts_stops_it(pc, monkeypatch):
    def grab_mouse(text, *a, **k):
        pc.pos = (900, 900)
        return len(text)
    monkeypatch.setattr(agent_mod.winput, "type_text", grab_mouse)
    _, ui = run(FakeSession([{"actions": [{"do": "type", "text": "hi"}]}]))
    assert not ui.ok and "mouse" in ui.answer
    assert pc.history["steps"] == 1


@pytest.mark.parametrize("bad", [
    {"do": "click", "x": None, "y": "12"}, {"do": "click", "x": "left", "y": 3}, {"do": "scroll", "amount": "down"},
    {"do": "click", "x": 1, "y": 1, "clicks": "two"}, {"do": "key", "keys": None}, {"do": None}, {"do": "fly"}])
def test_nonsense_from_the_model_never_ends_the_task(pc, bad):
    _, ui = run(FakeSession([{"actions": [bad]}, "not json", {"actions": 7}, {"done": True, "answer": "ok"}]))
    assert ui.ok, ui.answer


@pytest.mark.parametrize("action,title,asks", [
    (click("Send"), "", True), (click("Delete file"), "", True), (click("Place your order"), "", True),
    (click("Post"), "", True), (click("Confirm booking"), "", True), (click("Anything", risky=True), "", True),
    (click("Blog post by Ana"), "", False), (click("Sort order"), "", False), (click("Forward"), "", True),
    (click("Format options"), "", False), (click("Search"), "", False),
    ({"do": "type", "text": "hi mom\n"}, "WhatsApp", True), ({"do": "type", "text": "hi mom"}, "WhatsApp", False),
    ({"do": "type", "text": "lofi\n"}, "YouTube - Google Chrome", False),
    ({"do": "key", "keys": "enter"}, "Inbox - Gmail", True), ({"do": "key", "keys": "enter"}, "Editor", False),
    ({"do": "type", "text": "del *\n"}, "Windows PowerShell", True),
    ({"do": "open", "target": r"C:\Users\x\Downloads\setup.exe"}, "", True),
    ({"do": "open", "target": r"\\evil\share\a.txt"}, "", True), ({"do": "open", "target": "notepad"}, "", False),
    ({"do": "open", "target": "https://example.com/a.exe"}, "", False),
    ({"do": "key", "keys": "shift+del"}, "", True), ({"do": "key", "keys": "Delete + Shift"}, "", True),
    ({"do": "key", "keys": "control+enter"}, "Inbox - Gmail", True), ({"do": "key", "keys": "delete"}, "Editor", False),
    ({"do": "key", "keys": "delete"}, "Inbox - Gmail", True), ({"do": "key", "keys": "nonsense"}, "Inbox - Gmail", False),
    ({"do": "open", "target": "cmd /c rd /s /q C:\\x"}, "", True), ({"do": "open", "target": "shutdown /s /t 0"}, "", True),
    ({"do": "open", "target": r"C:\x\setup.exe /S"}, "", True), ({"do": "open", "target": "shutdown"}, "", True),
    ({"do": "open", "target": "ping example.com"}, "", True), ({"do": "open", "target": "uninstall Zoom"}, "", True),
    ({"do": "open", "target": "Some New App 2"}, "", False), ({"do": "open", "target": "ms-settings:bluetooth"}, "", False),
    ({"do": "open", "target": "downloads"}, "", False), ({"do": "open", "target": ""}, "", False),
    (click("invoice.exe", clicks=2), "", True), (click("invoice.pdf", clicks=2), "", False),
    ({"do": "drag", "label": "report to Recycle Bin"}, "", True), ({"do": "drag", "label": "slider"}, "", False),
])
def test_what_needs_permission(pc, action, title, asks):
    pc.title = title
    a = Agent(Config(), FakeBrain(), FakeUI())
    assert a._is_risky(action) is asks


def test_declining_stops_before_the_click(pc):
    _, ui = run(FakeSession([{"actions": [click("Send")]}]), ui=FakeUI(allow=False))
    assert not ui.ok and "declined" in ui.answer and pc.did == []


def test_a_dead_session_is_replaced_once(pc):
    first = FakeSession([{"say": "Opened the app", "actions": [click()]}, BrainError("died", retryable=True)])
    second = FakeSession([{"done": True, "answer": "Finished anyway"}])
    _, ui = run([first, second], task="write a note")
    assert ui.ok and ui.answer == "Finished anyway"
    assert first.killed and "write a note" in second.asked[0] and "Opened the app" in second.asked[0]


def test_a_real_error_is_shown_not_retried(pc):
    _, ui = run(FakeSession([BrainError("The API key was rejected.")]))
    assert not ui.ok and "rejected" in ui.answer


def test_steering_drops_queued_actions_and_reaches_the_model(pc):
    box = {}

    def talk(n):
        if n == 1:              # the user opens the island while the model thinks, then speaks
            box["a"].pause()
            threading.Timer(0.2, lambda: box["a"].resume("use the blue one")).start()
    s = FakeSession([{"actions": [click("Red")]}, {"done": True, "answer": "ok"}], hook=talk)
    ui = FakeUI()
    box["a"] = a = Agent(Config(instant_commands=False), FakeBrain(s), ui)
    a.start("pick one", "drive")
    assert ui.done.wait(10)
    assert ui.ok and pc.did == [] and "use the blue one" in s.asked[1]


def test_pausing_and_changing_your_mind_continues(pc):
    box = {}

    def talk(n):
        if n == 1:
            box["a"].pause()
            threading.Timer(0.2, box["a"].resume).start()
    s = FakeSession([{"actions": [click()]}, {"done": True, "answer": "ok"}], hook=talk)
    ui = FakeUI()
    box["a"] = a = Agent(Config(instant_commands=False), FakeBrain(s), ui)
    a.start("go", "drive")
    assert ui.done.wait(10) and ui.ok and len(pc.did) == 1


def test_stop_works_while_paused(pc):
    box = {}
    s = FakeSession([{"actions": [click()]}], hook=lambda n: box["a"].pause())
    ui = FakeUI()
    box["a"] = a = Agent(Config(instant_commands=False), FakeBrain(s), ui)
    a.start("go", "drive")
    time.sleep(0.3)
    a.request_stop("Stopped.")
    assert ui.done.wait(5) and not ui.ok and pc.did == []


def test_it_tells_the_model_when_nothing_happened(pc):
    pc.still = True
    s = FakeSession([{"actions": [click()]}, {"done": True, "answer": "ok"}])
    run(s)
    assert "no effect" in s.asked[1]


def test_follow_ups_know_the_last_task(pc):
    s1 = FakeSession([{"done": True, "answer": "Found 3 videos"}])
    s2 = FakeSession([{"done": True, "answer": "ok"}])
    ui = FakeUI()
    a = Agent(Config(instant_commands=False), FakeBrain(s1, s2), ui)
    a.start("search lofi", "drive")
    assert ui.done.wait(5)
    ui.done.clear()
    a.start("play the first one", "drive")
    assert ui.done.wait(5)
    assert "Earlier" not in s1.asked[0]
    assert "search lofi" in s2.asked[0] and "Found 3 videos" in s2.asked[0]


def test_guide_mode_waits_for_the_user_and_never_acts(pc, monkeypatch):
    presses = iter([False, False, False, True])
    monkeypatch.setattr(agent_mod.winput, "left_button_down", lambda: next(presses, False))
    s = FakeSession([{"say": "Click Start", "actions": [{"do": "point", "x": 5, "y": 5, "label": "Start"}]},
                     {"say": "Done", "done": True, "answer": "That's how"}])
    _, ui = run(s, mode="guide")
    assert ui.ok and ui.answer == "That's how" and pc.did == [] and "user acted" in s.asked[1]


def test_dry_run_never_acts(pc):
    _, ui = run(FakeSession([{"actions": [click("Send")], "answer": "I would send it"}]), mode="dry-run")
    assert ui.answer == "I would send it" and pc.did == [] and ui.asked == []


def test_typing_resumes_where_it_was_paused(pc, monkeypatch):
    typed, box = [], {}

    def slow(text, delay, should_stop=None):
        if not typed:
            typed.append(text[:3])
            box["a"].pause()
            threading.Timer(0.1, box["a"].resume).start()
            return 3
        typed.append(text)
        return len(text)
    monkeypatch.setattr(agent_mod.winput, "type_text", slow)
    ui = FakeUI()
    s = FakeSession([{"actions": [{"do": "type", "text": "hello world"}]}, {"done": True, "answer": "ok"}])
    box["a"] = a = Agent(Config(instant_commands=False), FakeBrain(s), ui)
    a.start("go", "drive")
    assert ui.done.wait(10) and ui.ok and "".join(typed) == "hello world"


def test_delete_in_file_explorer_asks(pc):
    pc.process = "explorer.exe"
    assert Agent(Config(), FakeBrain(), FakeUI())._is_risky({"do": "key", "keys": "del"})


def _ui_that_changes(pc, **change):
    class UI(FakeUI):
        def confirm(self, q):
            for k, v in change.items():
                setattr(pc, k, v)
            return super().confirm(q)
    return UI()


@pytest.mark.parametrize("change", [{"shade": 200}, {"window": 2}])
def test_an_allowed_click_waits_when_the_screen_moved_on(pc, change):
    """Asking closes an open menu. The click must not land on what is behind it, and must not ask twice."""
    ui = _ui_that_changes(pc, **change)
    s = FakeSession([{"actions": [click("Delete")]}, {"actions": [click("Delete")]}, {"done": True, "answer": "ok"}],
                    hook=lambda n: pc.did.append(("ask", n)))
    run(s, ui=ui)
    assert [d[0] for d in pc.did] == ["ask", "ask", "click", "ask"] and len(ui.asked) == 1
    assert "user allowed it" in s.asked[1]


def test_an_approval_is_used_only_once(pc):
    ui = _ui_that_changes(pc, shade=200)
    run(FakeSession([{"actions": [click("Delete")]}, {"actions": [click("Delete"), click("Delete")]},
                     {"done": True, "answer": "ok"}]), ui=ui)
    assert len(ui.asked) == 2


def test_the_question_shows_the_whole_command(pc):
    pc.title = "Windows PowerShell"
    ui = FakeUI(allow=False)
    run(FakeSession([{"actions": [{"do": "type", "text": "echo " + "x" * 60 + "; rm -r C:/work\n"}]}]), ui=ui)
    assert "rm -r C:/work" in ui.asked[0]


def test_key_repeats_stop_at_once(pc, monkeypatch):
    box = {}

    def press(keys):
        pc.did.append(keys)
        if len(pc.did) == 2:
            box["a"].request_stop("Stopped.")
    monkeypatch.setattr(agent_mod.winput, "press", press)
    ui = FakeUI()
    s = FakeSession([{"actions": [{"do": "key", "keys": "down", "times": 30}]}])
    box["a"] = a = Agent(Config(instant_commands=False), FakeBrain(s), ui)
    a.start("go", "drive")
    assert ui.done.wait(5) and not ui.ok and len(pc.did) == 2


def test_taking_the_mouse_stops_typing_midway(pc, monkeypatch):
    def slow(text, delay, should_stop=None):
        for i in range(len(text)):
            if should_stop():
                return i
            pc.did.append(text[i])
            if i == 2:
                pc.pos = (900, 900)
        return len(text)
    monkeypatch.setattr(agent_mod.winput, "type_text", slow)
    _, ui = run(FakeSession([{"actions": [{"do": "type", "text": "x" * 60}]}]))
    assert not ui.ok and "mouse" in ui.answer and len(pc.did) == 3


def test_running_out_of_steps_is_not_success(pc):
    ui = FakeUI()
    a = Agent(Config(instant_commands=False, max_steps=2), FakeBrain(FakeSession([{"actions": [click()]}] * 2)), ui)
    a.start("go", "drive")
    assert ui.done.wait(5) and not ui.ok and "2 steps" in ui.answer


def test_guide_mode_explains_even_instant_commands(pc):
    ui = FakeUI()
    s = FakeSession([{"done": True, "answer": "Press Win+I"}])
    Agent(Config(), FakeBrain(s), ui).start("open settings", "guide")
    assert ui.done.wait(5) and ui.answer == "Press Win+I"


def test_real_scrolling_can_be_interrupted(monkeypatch):
    from drift import winput
    sent = []
    monkeypatch.setattr(winput, "_send", lambda *a: sent.append(a))
    monkeypatch.setattr(winput, "move", lambda x, y: None)
    winput.scroll(0, 0, -20, should_stop=lambda: len(sent) >= 3)
    assert len(sent) == 3


def test_a_page_that_is_still_loading_gets_time(pc, monkeypatch):
    """An empty browser page is not worth asking the model about."""
    pc.process, pc.still = "chrome.exe", True
    began = time.monotonic()
    page = Image.effect_noise((100, 100), 90)

    def look():
        t = time.monotonic() - began
        return Image.new("L", (100, 100), 200) if t < 0.3 else Image.new("L", (100, 100), 255) if t < 1.2 else page
    monkeypatch.setattr(screen, "glance", look)
    a = Agent(Config(), FakeBrain(), FakeUI())
    a._settle(loading=True, before=look())
    assert 1.2 < time.monotonic() - began < 2.5


def test_the_models_own_wait_ends_when_the_page_is_there(pc, monkeypatch):
    began = time.monotonic()
    page = Image.effect_noise((100, 100), 90)
    monkeypatch.setattr(screen, "glance", lambda: page if time.monotonic() - began > 0.4 else Image.new("L", (100, 100)))
    s = FakeSession([{"actions": [{"do": "wait", "seconds": 8}]}, {"done": True, "answer": "ok"}])
    _, ui = run(s)
    assert ui.ok and time.monotonic() - began < 3


def test_what_it_is_doing_shows_before_the_reply_is_complete(pc):
    class Streaming(FakeSession):
        def ask(self, content, timeout=0, cancelled=None):
            for part in ('{"sa', '{"say": "Opening \\"No', '{"say": "Opening \\"Notes\\"", "act'):
                self.on_partial(part)
            assert ("status", ('Opening "Notes"',)) in ui.log
            return super().ask(content)
    ui = FakeUI()
    run(Streaming([{"say": "Opening \"Notes\"", "done": True, "answer": "ok"}]), ui=ui)
    assert ui.ok


def test_every_request_says_which_language_to_answer_in(pc):
    s = FakeSession([{"done": True, "answer": "ok"}])
    run(s, "क्रोम खोलो")
    assert "in English, whatever language" in s.asked[0]


def test_a_spoken_request_shows_what_was_heard_before_something_risky(pc):
    ui = FakeUI(allow=False)
    a = Agent(Config(instant_commands=False), FakeBrain(FakeSession([{"actions": [click(label="Delete button")]}])), ui)
    a.start("Gleed this picture.", "drive", spoken=True)
    assert ui.done.wait(10) and "I heard: “Gleed this picture.”" in ui.asked[0] and pc.did == []


def test_only_overheard_requests_may_be_ignored(pc):
    s = FakeSession([{"ignore": True, "done": True, "answer": "fine"}])
    _, ui = run(s)
    assert ui.answer == "fine" and "always on" not in s.asked[0]
