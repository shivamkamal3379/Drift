"""Speech to text on this PC: microphone (winmm) -> Whisper (ONNX Runtime). No window, no cloud.

The model files are downloaded once to ~/.drift/models and checked against fixed checksums.
"""
from __future__ import annotations

import ctypes
import hashlib
import json
import logging
import os
import re
import threading
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from ctypes import wintypes
from pathlib import Path

from .config import HOME

log = logging.getLogger("drift.speech")

RATE = 16000
MODEL_DIR = HOME / "models" / "whisper-small"
SOURCE = "https://huggingface.co/onnx-community/whisper-small/resolve/36050c46d777d46dc4b5f43f6d90574fc38f8732/"
FILES = {       # path in the repository -> (bytes, sha256)
    "onnx/encoder_model_int8.onnx": (92326127, "2601c9eb2d345c5916d4576d36f663a7c96589740fb2273828c48c3fc2c7db75"),
    "onnx/decoder_model_merged_int8.onnx": (156750845,
                                            "ec07c3cbb64172c39791e26ee870a65ac22b458c36722bfe2776b3dbf741e0c9"),
    "vocab.json": (1036584, "50d6a919f0a0601d56a04eb583c780d18553aa388254ba3158eb6a00f13e2c1a"),
    "generation_config.json": (3893, "f538b28220c6a6d6f1af1458d4141cacb4ef4963df3de98a19490440c412ddf0"),
}
MIN_SECONDS = 5
TOTAL_BYTES = sum(size for size, _ in FILES.values())


class SpeechError(Exception):
    pass


# ---------------------------------------------------------------- model files

def _local(name: str) -> Path:
    return MODEL_DIR / name.rsplit("/", 1)[-1]


def installed() -> bool:
    return all(_local(n).exists() and _local(n).stat().st_size == size for n, (size, _) in FILES.items())


def download(progress=None) -> None:
    """Fetch what is missing. `progress(fraction)` is called now and then. Safe to call again after a failure."""
    MODEL_DIR.mkdir(parents=True, exist_ok=True)
    got, lock = [0], threading.Lock()

    def add(n: int) -> None:
        with lock:
            got[0] += n
            done = got[0] / TOTAL_BYTES
        if progress:
            progress(min(done, 1.0))

    def fetch(name: str) -> None:
        size, digest = FILES[name]
        target = _local(name)
        if target.exists() and target.stat().st_size == size:
            add(size)
            return
        part = target.with_suffix(f".{os.getpid()}.part")
        check = hashlib.sha256()
        try:
            req = urllib.request.Request(SOURCE + name, headers={"User-Agent": "Mozilla/5.0"})
            with urllib.request.urlopen(req, timeout=30) as r, part.open("wb") as f:
                while chunk := r.read(1 << 18):
                    f.write(chunk)
                    check.update(chunk)
                    add(len(chunk))
            if part.stat().st_size != size or check.hexdigest() != digest:
                raise SpeechError(f"{name} did not download correctly. Please try again.")
            os.replace(part, target)
        except OSError as e:
            raise SpeechError(f"Couldn't download the voice model: {e}") from None
        finally:
            part.unlink(missing_ok=True)
    with ThreadPoolExecutor(4) as pool:
        list(pool.map(fetch, FILES))


# ---------------------------------------------------------------- Whisper

def _mel_filters(np, n_mels: int = 80, n_fft: int = 400):
    """The Slaney mel filter bank Whisper was trained with."""
    def to_mel(f):
        return np.where(f >= 1000, 15 + np.log(np.maximum(f, 1e-9) / 1000) / (np.log(6.4) / 27), f * 3 / 200)

    def to_hz(m):
        return np.where(m >= 15, 1000 * np.exp((np.log(6.4) / 27) * (m - 15)), m * 200 / 3)
    freqs = np.linspace(0, RATE / 2, n_fft // 2 + 1)
    edges = to_hz(np.linspace(to_mel(np.array(0.0)), to_mel(np.array(RATE / 2)), n_mels + 2))
    slopes = edges[:, None] - freqs[None, :]
    down, up = -slopes[:-2] / np.diff(edges)[:-1, None], slopes[2:] / np.diff(edges)[1:, None]
    bank = np.maximum(0, np.minimum(down, up)) * (2 / (edges[2:] - edges[:-2]))[:, None]
    return bank.astype(np.float32)


def _fields(buf, start: int, end: int):
    """Walk protobuf fields: (number, wire type, field start, value start, field end)."""
    def varint(i):
        value = shift = 0
        while True:
            b = buf[i]
            value |= (b & 127) << shift
            i, shift = i + 1, shift + 7
            if b < 128:
                return value, i
    i = start
    while i < end:
        at = i
        tag, i = varint(i)
        kind = tag & 7
        if kind == 0:
            value = i
            _, i = varint(i)
        elif kind == 2:
            size, value = varint(i)
            i = value + size
        else:
            value, i = i, i + (8 if kind == 1 else 4)
        yield tag >> 3, kind, at, value, i


def _message(number: int, body: bytes) -> bytes:
    size, out = len(body), bytearray([number << 3 | 2])
    while size > 127:
        out.append(size & 127 | 128)
        size >>= 7
    out.append(size)
    return bytes(out) + body


POSITIONS = b"embed_positions.weight"


def _any_length(model: bytes) -> tuple[bytes, bytes]:
    """Whisper always processes 30 seconds, because the file fixes a table of 1500 positions.

    Take that table out and make it an input, so a two-second sentence costs two seconds of work.
    Returns (changed model, the table's float32 data)."""
    view = memoryview(model)
    graph = next(f for f in _fields(view, 0, len(view)) if f[0] == 7)
    for number, _, at, value, end in _fields(view, graph[3], graph[4]):
        if number != 5:                                 # GraphProto.initializer
            continue
        parts = {n: (v, e) for n, _, _, v, e in _fields(view, value, end) if n in (8, 9)}      # name, raw_data
        if 8 in parts and 9 in parts and bytes(view[slice(*parts[8])]) == POSITIONS:
            table = bytes(view[slice(*parts[9])])
            dims = _message(1, _message(2, b"positions")) + _message(1, b"\x08" + b"\x80\x06")     # [positions, 768]
            tensor = _message(1, b"\x08\x01" + _message(2, dims))                                # float32
            new_input = _message(11, _message(1, POSITIONS) + _message(2, tensor))
            body = bytes(view[graph[3]:at]) + bytes(view[end:graph[4]]) + new_input
            return bytes(view[:graph[2]]) + _message(7, body) + bytes(view[graph[4]:]), table
    raise SpeechError("The voice model has an unexpected layout.")


def _byte_decoder() -> dict[str, int]:
    """GPT-2's printable stand-ins for raw bytes."""
    keep = [*range(33, 127), *range(161, 173), *range(174, 256)]
    table, extra = {chr(b): b for b in keep}, 0
    for b in range(256):
        if b not in keep:
            table[chr(256 + extra)] = b
            extra += 1
    return table


class Whisper:
    def __init__(self):
        import numpy as np
        import onnxruntime as ort
        self.np = np
        cores = max(2, (os.cpu_count() or 4) // 2)

        def load(model, threads):
            opts = ort.SessionOptions()
            opts.intra_op_num_threads = min(threads, cores)
            opts.log_severity_level = 3
            opts.add_session_config_entry("session.intra_op.allow_spinning", "0")     # idle threads really sleep
            return ort.InferenceSession(model, opts, providers=["CPUExecutionProvider"])
        with ThreadPoolExecutor(2) as pool:
            decoder = pool.submit(load, str(_local("onnx/decoder_model_merged_int8.onnx")), 4)
            model, table = _any_length(_local("onnx/encoder_model_int8.onnx").read_bytes())
            self.enc, self.dec = load(model, 8), decoder.result()
        self.positions = np.frombuffer(table, np.float32).reshape(1500, -1)
        gen = json.loads(_local("generation_config.json").read_text(encoding="utf-8"))
        vocab = json.loads(_local("vocab.json").read_text(encoding="utf-8"))
        self.words = {i: w for w, i in vocab.items()}
        self.languages = {k.strip("<|>"): v for k, v in gen["lang_to_id"].items()}
        self.sot, self.eot = gen["decoder_start_token_id"], gen["eos_token_id"]
        self.eot = self.eot[0] if isinstance(self.eot, list) else self.eot
        self.task, self.plain = gen["task_to_id"]["transcribe"], gen["no_timestamps_token_id"]
        self.never = [t for t in gen.get("suppress_tokens") or [] if t >= 0]
        self.not_first = gen.get("begin_suppress_tokens") or []
        self.mel = _mel_filters(np)
        self.window = np.hanning(401)[:-1].astype(np.float32)
        self.bytes = _byte_decoder()
        self.past = [i for i in self.dec.get_inputs() if i.name.startswith("past_key_values")]
        self.outputs = [o.name for o in self.dec.get_outputs()]
        self.lock = threading.Lock()

    def _features(self, audio):
        np = self.np
        audio = np.asarray(audio, np.float32)[:RATE * 30]
        # a little silence at the end tells Whisper that the sentence is over
        seconds = min(30, max(MIN_SECONDS, int(len(audio) / RATE + 2)))
        audio = np.pad(audio, (0, RATE * seconds - len(audio)))
        padded = np.pad(audio, 200, mode="reflect")
        frames = np.lib.stride_tricks.sliding_window_view(padded, 400)[::160][:seconds * 100]
        power = np.abs(np.fft.rfft(frames * self.window, axis=1)) ** 2
        logs = np.log10(np.maximum(self.mel @ power.T.astype(np.float32), 1e-10))
        return ((np.maximum(logs, logs.max() - 8) + 4) / 4).astype(np.float32)[None]

    def transcribe(self, audio, languages: list[str] | None = None, cancelled=None) -> tuple[str, str]:
        """-> (text, language). `languages` limits what is considered, e.g. ["en", "hi"]."""
        np = self.np
        with self.lock:
            mel = self._features(audio)
            hidden = self.enc.run(None, {"input_features": mel,
                                         POSITIONS.decode(): self.positions[:mel.shape[2] // 2]})[0]
            past = {i.name: np.zeros((1, i.shape[1], 0, i.shape[3]), np.float32) for i in self.past}
            allowed = [self.languages[c] for c in languages or [] if c in self.languages]
            if len(allowed) == 1:
                lang = allowed[0]
            else:
                logits, _ = self._step([self.sot], hidden, past, False)
                pool = allowed or list(self.languages.values())
                lang = pool[int(np.argmax(logits[pool]))]
            logits, past = self._step([self.sot, lang, self.task, self.plain], hidden, past, False)
            tokens: list[int] = []
            limit = 24 + int(len(audio) / RATE * 20)       # stops runaway repetition; Hindi letters take many tokens
            while len(tokens) < min(limit, 220):
                if cancelled and cancelled():
                    break
                logits[self.never] = -np.inf
                if not tokens:
                    logits[self.not_first] = -np.inf
                token = int(np.argmax(logits[:self.eot + 1]))
                if token == self.eot:
                    break
                tokens.append(token)
                logits, past = self._step([token], hidden, past, True)
        raw = "".join(self.words.get(t, "") for t in tokens)
        text = bytes(self.bytes[c] for c in raw if c in self.bytes).decode("utf-8", "ignore").strip()
        code = next((k for k, v in self.languages.items() if v == lang), "")
        return text, code

    def _step(self, ids, hidden, past, cached: bool):
        np = self.np
        names = [n for n in self.outputs if not (cached and ".encoder." in n)]      # those never change
        out = self.dec.run(names, {"input_ids": np.array([ids], np.int64), "encoder_hidden_states": hidden,
                                   "use_cache_branch": np.array([cached]), **past})
        new = {n.replace("present", "past_key_values"): v for n, v in zip(names[1:], out[1:], strict=True)}
        return out[0][0, -1].copy(), {**past, **new}


_whisper: Whisper | None = None
_load_lock = threading.Lock()
_last_used = 0.0
UNLOAD_AFTER = 10 * 60          # seconds without a word: give the memory back


def preload() -> None:
    """Load in the background, e.g. when the mouse comes near the island."""
    if _whisper is None and not _load_lock.locked() and installed():
        threading.Thread(target=lambda: _quietly(whisper), daemon=True, name="voice-load").start()


def unload_if_idle() -> None:
    global _whisper
    if _whisper is not None and time.monotonic() - _last_used > UNLOAD_AFTER:
        with _load_lock:
            _whisper = None


def _quietly(fn) -> None:
    try:
        fn()
    except Exception as e:
        log.warning("%s", e)


def whisper() -> Whisper:
    """The loaded model. The first call takes a second or two."""
    global _whisper, _last_used
    _last_used = time.monotonic()
    with _load_lock:
        if _whisper is None:
            started = time.monotonic()
            try:
                _whisper = Whisper()
            except ImportError as e:
                raise SpeechError(f"The voice engine could not be loaded: {e}") from None
            log.info("voice model loaded in %.1fs", time.monotonic() - started)
        return _whisper


# ---------------------------------------------------------------- microphone

class _WAVEFORMATEX(ctypes.Structure):
    _pack_ = 1
    _fields_ = [("wFormatTag", wintypes.WORD), ("nChannels", wintypes.WORD), ("nSamplesPerSec", wintypes.DWORD),
                ("nAvgBytesPerSec", wintypes.DWORD), ("nBlockAlign", wintypes.WORD),
                ("wBitsPerSample", wintypes.WORD), ("cbSize", wintypes.WORD)]


class _WAVEHDR(ctypes.Structure):
    _fields_ = [("lpData", ctypes.c_void_p), ("dwBufferLength", wintypes.DWORD), ("dwBytesRecorded", wintypes.DWORD),
                ("dwUser", ctypes.c_size_t), ("dwFlags", wintypes.DWORD), ("dwLoops", wintypes.DWORD),
                ("lpNext", ctypes.c_void_p), ("reserved", ctypes.c_size_t)]


winmm = ctypes.WinDLL("winmm")
_kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
winmm.waveInOpen.argtypes = (ctypes.POINTER(ctypes.c_void_p), wintypes.UINT, ctypes.POINTER(_WAVEFORMATEX),
                             ctypes.c_void_p, ctypes.c_size_t, wintypes.DWORD)
for _name in ("waveInPrepareHeader", "waveInUnprepareHeader", "waveInAddBuffer"):
    getattr(winmm, _name).argtypes = (ctypes.c_void_p, ctypes.POINTER(_WAVEHDR), wintypes.UINT)
for _name in ("waveInStart", "waveInStop", "waveInReset", "waveInClose"):
    getattr(winmm, _name).argtypes = (ctypes.c_void_p,)
_kernel32.CreateEventW.restype = ctypes.c_void_p
_kernel32.CreateEventW.argtypes = (ctypes.c_void_p, wintypes.BOOL, wintypes.BOOL, wintypes.LPCWSTR)
_kernel32.WaitForSingleObject.argtypes = (ctypes.c_void_p, wintypes.DWORD)
_kernel32.CloseHandle.argtypes = (ctypes.c_void_p,)

CHUNK = RATE // 25          # 40 ms


def record(stop: threading.Event):
    """Yield 40 ms pieces of 16-bit mono sound from the default microphone until `stop` is set."""
    fmt = _WAVEFORMATEX(1, 1, RATE, RATE * 2, 2, 16, 0)
    handle, event = ctypes.c_void_p(), _kernel32.CreateEventW(None, False, False, None)
    err = winmm.waveInOpen(ctypes.byref(handle), 0xFFFFFFFF, ctypes.byref(fmt), event, 0, 0x50000)   # CALLBACK_EVENT
    if err:
        _kernel32.CloseHandle(event)
        raise SpeechError("No microphone found. Plug one in or turn it on in Windows sound settings." if err in (2, 6)
                          else "Windows didn't open the microphone. Check Settings > Privacy > Microphone, "
                               "and that no other app is using it alone.")
    size, headers = ctypes.sizeof(_WAVEHDR), []
    try:
        for _ in range(25):                  # one second, so nothing is lost while we are busy
            buf = ctypes.create_string_buffer(CHUNK * 2)
            h = _WAVEHDR(ctypes.cast(buf, ctypes.c_void_p), CHUNK * 2)
            winmm.waveInPrepareHeader(handle, ctypes.byref(h), size)
            winmm.waveInAddBuffer(handle, ctypes.byref(h), size)
            headers.append((h, buf))
        winmm.waveInStart(handle)
        i, last = 0, time.monotonic()
        while not stop.is_set():
            _kernel32.WaitForSingleObject(event, 100)
            if time.monotonic() - last > 3:             # unplugged, or gone after sleep
                raise SpeechError("The microphone stopped working. Click me to try again.")
            while not stop.is_set() and headers[i][0].dwFlags & 1:         # WHDR_DONE
                h, buf = headers[i]
                data = buf.raw[:h.dwBytesRecorded]
                h.dwFlags &= ~1
                winmm.waveInAddBuffer(handle, ctypes.byref(h), size)
                i = (i + 1) % len(headers)
                yield data
                last = time.monotonic()
    finally:
        winmm.waveInReset(handle)
        for h, _ in headers:
            winmm.waveInUnprepareHeader(handle, ctypes.byref(h), size)
        winmm.waveInClose(handle)
        _kernel32.CloseHandle(event)


_NOISE = re.compile(r"^[\s\W]*$|^\W*(?:thank you|thanks for watching|you|bye|music|applause)\W*$|^[\[(].*[\])]$", re.I)


# "for the music, for the music, for the music, ...": Whisper stuck on a sound that isn't speech
_LOOP = re.compile(r"^\W*(\w+(?:\W+\w+){1,7}?)(?:\W+\1){3,}\b", re.I)


def is_noise(text: str) -> bool:
    """What Whisper writes when nobody said anything."""
    return bool(_NOISE.match(text) or _LOOP.match(text))


# ---------------------------------------------------------------- listening

def loudness(data: bytes) -> float:
    """0..1 root mean square of 16-bit samples."""
    samples = memoryview(data).cast("h")
    return (sum(s * s for s in samples[::2]) / max(1, len(samples[::2]))) ** 0.5 / 32768


MUTED = 0.0008      # a microphone that never gets louder than this gives no sound at all


class Ear:
    """Tells speech from background noise by loudness, adapting to the room."""

    def __init__(self):
        self.floor = 0.004

    def hears(self, level: float) -> bool:
        voice = level > max(0.003, self.floor * 2.8)
        if level < self.floor:
            self.floor += (level - self.floor) * 0.3         # quieter than thought: believe it soon
        else:
            self.floor += (level - self.floor) * (0.003 if voice else 0.05)
        return voice


# more is coming, whatever punctuation Whisper puts there
_JOINS = re.compile(r"(?:\b(?:and|or|the|a|but|because|uh|um|aur|ki)|और|कि|,|\.\.\.|…|-)\W*$", re.I)
# more is probably coming, unless the sentence was closed: "search for" but not "turn it on."
_LEANS = re.compile(r"(?:\b(?:to|for|in|on|of|with|so|then|ke|ka|ko|mein|se|phir)|के|का|को|में|से|फिर)$", re.I)


def pause_needed(text: str, base: float) -> float:
    """A finished sentence is sent quickly; after "open Chrome and" we give more time."""
    if _JOINS.search(text) or _LEANS.search(text):
        return base * 2
    return base if re.search(r"[.?!।]$", text) else base * 1.4


class Listener:
    """Hears one request, or with `keep` one after another until cancelled. Callbacks come from background threads:

    on_level(0..1), on_text(text so far), on_done(text), on_error(message).
    on_done("") means nothing was said; with `keep` it isn't called for that."""

    PEEK = 0.3               # seconds of silence before we already start recognizing
    LIVE = 1.4               # how often the text is refreshed while the user keeps talking
    NOTHING = 12.0           # give up when nobody speaks
    LONGEST = 24.0           # Whisper takes 30 s at most, so longer speech is written down piece by piece
    BREATHLESS = 40.0        # nobody talks this long without a breath: it is music or a machine

    def __init__(self, on_level, on_text, on_done, on_error, languages=None, pause: float = 0.8, source=record,
                 keep: bool = False):
        self.on_level, self.on_text, self.on_done, self.on_error = on_level, on_text, on_done, on_error
        self.languages, self.pause, self.source, self.keep = languages, pause, source, keep
        self._stop, self._finish = threading.Event(), threading.Event()
        self._cancelled = False
        self.peak = 0.0          # the loudest moment so far

    @property
    def silent(self) -> bool:
        """The microphone has given no sound at all."""
        return self.peak < MUTED

    def start(self) -> "Listener":
        threading.Thread(target=self._run, daemon=True, name="listener").start()
        return self

    def cancel(self) -> None:
        self._cancelled = True
        self._stop.set()

    def finish(self) -> None:
        """Send what was said so far, now."""
        self._finish.set()

    def _run(self) -> None:
        pieces = self.source(self._stop)
        try:
            ear, more = Ear(), True
            while more:
                self._finish.clear()
                text, more = self._listen(pieces, ear)
                if self._cancelled:
                    return
                if text or not self.keep:
                    self.on_done(text)
                more = more and self.keep
        except Exception as e:
            if not self._cancelled:
                if not isinstance(e, SpeechError):
                    log.exception("listening failed")
                self.on_error(str(e) or "Listening failed.")
        finally:
            pieces.close()                                   # turns the microphone off

    def _recognize(self, sound: bytes, drop: threading.Event | None = None) -> str:
        w = whisper()
        text, lang = w.transcribe(w.np.frombuffer(sound, w.np.int16).astype(w.np.float32) / 32768, self.languages,
                                  cancelled=lambda: self._cancelled or bool(drop and drop.is_set()))
        return "" if is_noise(text) else text

    def _listen(self, pieces, ear: Ear) -> tuple[str, bool]:
        """-> (one request, whether there is more sound to come)"""
        sound, written, more = bytearray(), "", True
        second = RATE * 2
        begin = last_voice = 0             # byte positions: where the current piece starts, where speech ended
        spoke, breath = False, 0           # breath: where the last short silence was
        job, job_end, heard, heard_end = None, 0, "", -1     # heard = text of sound[begin:heard_end]
        drop = threading.Event()           # set: the running preview is out of date, stop it
        with ThreadPoolExecutor(1) as pool:
            pool.submit(_quietly, whisper)                   # load while the user starts talking
            for data in pieces:
                level = loudness(data)
                self.peak = max(self.peak, level)
                self.on_level(min(1.0, level * 9))
                sound += data
                now = len(sound)
                if ear.hears(level):
                    if not spoke:
                        spoke, begin = True, max(0, now - second // 2)      # keep the half second before it
                    last_voice = now
                if job and job.done():
                    result, job = job.result(), None
                    if not drop.is_set():
                        heard, heard_end = result, job_end
                        if heard:
                            self.on_text(f"{written} {heard}".strip())
                quiet = (now - last_voice) / second
                if quiet >= self.PEEK:
                    breath = now
                if self._finish.is_set() or (spoke and quiet > 4):
                    break
                if not spoke:
                    if (written and quiet >= self.pause) or (not self.keep and now / second > self.NOTHING):
                        break
                    if self.keep and not written and now > 8 * second:      # only the last second still matters
                        del sound[:-second]
                        last_voice, breath, heard_end = 0, len(sound), -1
                    continue
                if (now - breath) / second > self.BREATHLESS:
                    ear.floor = max(ear.floor, level)        # from now on only something louder counts
                    drop.set()
                    self.on_text("")
                    if self.keep:
                        return "", True
                    break
                complete = heard_end >= last_voice
                if complete and not heard and not job:       # a cough or a door
                    spoke, heard_end = False, -1
                    self.on_text(written)
                    continue
                if complete and quiet >= pause_needed(heard, self.pause):
                    break
                if complete and (now - begin) / second > self.LONGEST:
                    written, heard, heard_end = f"{written} {heard}".strip(), "", -1
                    begin, spoke = now, False
                    continue
                if job and quiet >= self.PEEK and job_end < last_voice:
                    drop.set()
                if not job and ((quiet >= self.PEEK and not complete)
                                or (quiet < self.PEEK and (now - max(heard_end, begin)) / second > self.LIVE)):
                    drop = threading.Event()
                    job, job_end = pool.submit(self._recognize, bytes(sound[begin:now]), drop), now
            else:
                more = False
            if self._cancelled:
                return "", False
            if spoke and heard_end < last_voice:             # asked to finish before we knew all of it
                if job and job_end >= last_voice and not drop.is_set():
                    heard = job.result()
                else:
                    drop.set()
                    heard = self._recognize(bytes(sound[begin:]))
        log.info("heard %.1fs, noise %.4f, peak %.3f", len(sound) / second, ear.floor, self.peak)
        return f"{written} {heard}".strip(), more
