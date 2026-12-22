"""Listening, without a microphone or the voice model."""
import math
import struct
import threading
import time

import pytest

from drift import speech
from drift.speech import CHUNK, RATE, Listener


def tone(seconds, amp=6000):
    return b"".join(struct.pack("<h", int(amp * math.sin(i * 0.2))) for i in range(int(seconds * RATE)))


def source(*parts):
    """Plays the parts ten times faster than real, then silence."""
    sound = b"".join(parts)

    def play(stop):
        i = 0
        while not stop.is_set():
            piece = sound[i:i + CHUNK * 2]
            i += CHUNK * 2
            time.sleep(0.004)
            yield piece if len(piece) == CHUNK * 2 else bytes(CHUNK * 2)
    return play


def listen(monkeypatch, texts, *parts, **kw):
    """`texts(seconds)` stands in for Whisper: what it hears in that much sound."""
    monkeypatch.setattr(speech, "whisper", lambda: None)
    monkeypatch.setattr(Listener, "_recognize", lambda self, sound, drop=None: texts(len(sound) / RATE / 2))
    seen, out, done = [], [], threading.Event()
    lis = Listener(lambda v: None, seen.append, lambda t: (out.append(t), done.set()),
                   lambda e: (out.append(("error", e)), done.set()), source=source(*parts), **kw).start()
    if kw.pop("then", None):
        return lis, out, done
    assert done.wait(10)
    return out[0], seen


def test_a_sentence_is_sent_after_a_short_pause(monkeypatch):
    text, seen = listen(monkeypatch, lambda s: "Open Chrome.", tone(1.5))
    assert text == "Open Chrome." and seen


def test_a_pause_inside_a_sentence_does_not_cut_it(monkeypatch):
    text, _ = listen(monkeypatch, lambda s: "Open Chrome and" if s < 2.4 else "Open Chrome and search lo-fi.",
                     tone(1), bytes(int(1.1 * RATE) * 2), tone(1))
    assert text == "Open Chrome and search lo-fi."


def test_a_cough_is_not_a_request(monkeypatch):
    monkeypatch.setattr(Listener, "NOTHING", 5)
    text, seen = listen(monkeypatch, lambda s: "", tone(0.2))
    assert text == "" and not any(seen)


def test_long_speech_is_written_piece_by_piece(monkeypatch):
    monkeypatch.setattr(Listener, "LONGEST", 1.5)
    text, _ = listen(monkeypatch, lambda s: "One." if s > 2 else "Two.", tone(2), bytes(int(0.5 * RATE) * 2), tone(1), pause=0.8)
    assert text == "One. Two."


def test_a_quiet_voice_is_heard(monkeypatch):
    text, _ = listen(monkeypatch, lambda s: "Open Chrome.", bytes(int(0.6 * RATE) * 2), tone(1.5, amp=200))
    assert text == "Open Chrome."


@pytest.mark.parametrize("amp,silent", [(1, True), (60, False)])
def test_a_muted_microphone_is_noticed(monkeypatch, amp, silent):
    monkeypatch.setattr(speech, "whisper", lambda: None)
    monkeypatch.setattr(Listener, "NOTHING", 2)
    done = threading.Event()
    lis = Listener(lambda v: None, None, lambda t: done.set(), None, source=source(tone(3, amp=amp))).start()
    assert done.wait(5) and lis.silent is silent


def test_no_microphone_is_explained(monkeypatch):
    monkeypatch.setattr(speech, "whisper", lambda: None)

    def none(stop):
        raise speech.SpeechError("No microphone found.")
        yield
    out, done = [], threading.Event()
    Listener(None, None, None, lambda e: (out.append(e), done.set()), source=none).start()
    assert done.wait(3) and out == ["No microphone found."]


@pytest.mark.parametrize("text,longer", [("Open Chrome.", False), ("Open Chrome and", True), ("Chrome kholo aur", True),
                                         ("क्रोम खोलो और", True), ("Well...", True), ("Turn it on!", False),
                                         ("Search YouTube for", True), ("Isko kholo", False)])
def test_unfinished_sentences_get_more_time(text, longer):
    assert (speech.pause_needed(text, 0.8) > 1.5) is longer


@pytest.mark.parametrize("text,noise", [("you", True), (" Thank you.", True), ("...", True), ("[BLANK_AUDIO]", True),
                                        ("Thank you note to Sam", False), ("Play music.", False), ("हाँ", False)])
def test_what_whisper_makes_up_in_silence_is_dropped(text, noise):
    assert speech.is_noise(text) is noise


def test_the_position_table_becomes_an_input():
    msg = speech._message
    table = struct.pack("<8f", *range(8))
    other = msg(5, msg(8, b"weights") + msg(9, b"abc"))
    graph = msg(1, b"node") + other + msg(5, msg(8, speech.POSITIONS) + msg(9, table)) + msg(11, msg(1, b"input_features"))
    changed, data = speech._any_length(b"\x08\x07" + msg(7, graph) + msg(8, b"opset"))
    assert data == table and table not in changed and other in changed and changed.count(speech.POSITIONS) == 1
    fields = [f[0] for f in speech._fields(changed, 0, len(changed))]
    assert fields == [1, 7, 8]


def test_a_broken_download_is_not_kept(monkeypatch, tmp_path):
    import io
    monkeypatch.setattr(speech, "MODEL_DIR", tmp_path)
    monkeypatch.setattr(speech, "FILES", {"onnx/a.onnx": (4, "0" * 64)})
    monkeypatch.setattr(speech.urllib.request, "urlopen", lambda *a, **k: io.BytesIO(b"evil"))
    with pytest.raises(speech.SpeechError):
        speech.download()
    assert not speech.installed() and list(tmp_path.iterdir()) == []


def keep_listening(monkeypatch, texts, *parts, want=1, secs=10, **kw):
    monkeypatch.setattr(speech, "whisper", lambda: None)
    monkeypatch.setattr(Listener, "_recognize", lambda self, sound, drop=None: texts(len(sound) / RATE / 2))
    out, enough, errors = [], threading.Event(), []
    lis = Listener(lambda v: None, lambda t: None, lambda t: (out.append(t), len(out) >= want and enough.set()),
                   errors.append, source=source(*parts), keep=True, **kw).start()
    enough.wait(secs)
    lis.cancel()
    return out, errors


def quiet(seconds):
    return bytes(int(seconds * RATE) * 2)


def test_live_listening_hears_one_request_after_another(monkeypatch):
    out, errors = keep_listening(monkeypatch, lambda s: "One." if s < 1.6 else "Two.",
                                 tone(0.8), quiet(12), tone(2.5), quiet(3), want=2)
    assert out == ["One.", "Two."] and not errors, "a long silence in between ends nothing"


def test_live_listening_says_nothing_about_silence(monkeypatch):
    out, errors = keep_listening(monkeypatch, lambda s: "", quiet(20), tone(0.2), quiet(20), secs=2)
    assert out == [] and errors == []


def test_music_without_a_pause_is_not_a_request(monkeypatch):
    monkeypatch.setattr(Listener, "BREATHLESS", 3)
    out, errors = keep_listening(monkeypatch, lambda s: "la la la", tone(20), secs=3)
    assert out == [] and errors == []


@pytest.mark.parametrize("text,noise", [("For the music, " * 13, True), ("Open Chrome and open Word and open Paint", False),
                                        ("Stop stop stop stop stop", False), ("Go to the next one, go to the next one.", False)])
def test_whisper_going_round_in_circles_is_dropped(text, noise):
    assert speech.is_noise(text) is noise
