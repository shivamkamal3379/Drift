"""Optional push-to-talk voice input (local, via faster-whisper). Experimental."""

from __future__ import annotations


class Listener:
    def __init__(self, model_size: str = "base.en", sample_rate: int = 16000):
        try:
            import numpy as np  # noqa: F401
            import sounddevice as sd  # noqa: F401
            from faster_whisper import WhisperModel
        except ImportError as e:
            raise RuntimeError("Install the extra: pip install 'drift-agent[voice]'") from e
        self.sample_rate = sample_rate
        self.model = WhisperModel(model_size, compute_type="int8")

    def listen(self) -> str:
        """Record from the default mic until the user presses Enter; return the transcript."""
        import numpy as np
        import sounddevice as sd

        chunks: list = []

        def cb(indata, frames, t, status):
            chunks.append(indata.copy())

        input("Press Enter to start speaking... ")
        with sd.InputStream(samplerate=self.sample_rate, channels=1, dtype="float32", callback=cb):
            input("Listening. Press Enter to stop. ")
        if not chunks:
            return ""
        audio = np.concatenate(chunks).flatten()
        segments, _ = self.model.transcribe(audio, language="en", vad_filter=True)
        return " ".join(s.text.strip() for s in segments).strip()
