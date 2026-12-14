"""User input from the mic and the keyboard at the same time.

A voice thread records and transcribes phrases while Connor is waiting for input; a keyboard thread
reads typed lines (paste commands or links). next() returns whichever comes first. Typing while a
reply is being read aloud cuts the reading; an empty Enter just cuts it.
"""
import os
import queue
import tempfile
import threading
import time

from . import listen, speech

try:
    import readline  # noqa: F401  (line editing for typed input)
except ImportError:
    pass

YEL, DIM, RST = "\033[33m", "\033[2m", "\033[0m"


class Inputs:
    def __init__(self):
        self.q = queue.Queue()
        self.voice_on = True
        self._lock = threading.Lock()
        self._listening = threading.Event()
        self._gen = 0            # bumped each time an input is taken; stale transcriptions are dropped
        self._rec = None
        self._wav = os.path.join(tempfile.mkdtemp(prefix="connor-"), "utt.wav")
        threading.Thread(target=self._keyboard, daemon=True).start()
        threading.Thread(target=self._voice, daemon=True).start()

    def _keyboard(self):
        while True:
            try:
                line = input()
            except (EOFError, OSError):
                return
            self.q.put(("typed", line, None))

    def _voice(self):
        while True:
            self._listening.wait()
            with self._lock:
                if not self._listening.is_set():
                    continue
                gen = self._gen
                self._rec = listen.start_recording(self._wav)
            self._rec.wait()
            with self._lock:
                self._rec = None
                if gen != self._gen:
                    continue
            text = listen.transcribe(self._wav)
            if text:
                self.q.put(("voice", text, gen))

    def _stop_listening(self):
        with self._lock:
            self._listening.clear()
            self._gen += 1
            if self._rec and self._rec.poll() is None:
                self._rec.terminate()

    def _typed_rest(self, first):
        """Join lines that arrive together (a multi-line paste) into one message."""
        lines = [first]
        while True:
            try:
                kind, text, _ = self.q.get(timeout=0.15)
            except queue.Empty:
                return "\n".join(lines)
            if kind == "typed":
                lines.append(text)

    def pause(self):
        self.voice_on = False
        print(f"{DIM}voice paused — press Enter to resume, or keep typing{RST}")

    def next(self, after=None):
        """Block until the user says or types something. `after` is a TTS process still reading aloud:
        typing cuts it; listening starts once it ends (so Connor does not hear itself)."""
        while after is not None and after.poll() is None:
            try:
                kind, text, gen = self.q.get(timeout=0.1)
            except queue.Empty:
                continue
            if kind == "typed":
                speech.stop()
                if text.strip():
                    return "typed", self._typed_rest(text)
                after = None
        shown = False
        while True:
            if self.voice_on and not self._listening.is_set():
                self._listening.set()
            if not shown:
                hint = "talk, or type and press Enter" if self.voice_on else "type and press Enter"
                print(f"{YEL}● {hint}{RST}", flush=True)
                shown = True
            kind, text, gen = self.q.get()
            if kind == "voice" and gen != self._gen:
                continue
            if kind == "typed" and not text.strip():
                if not self.voice_on:
                    self.voice_on = True
                    shown = False
                continue
            self._stop_listening()
            if kind == "typed":
                text = self._typed_rest(text)
            return kind, text
