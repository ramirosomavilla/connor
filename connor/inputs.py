"""User input from the mic and the keyboard at the same time.

The mic stays open; a capture thread cuts phrases while Connor is waiting for input (audio is
dropped while Connor talks or works) and a transcriber thread turns them into text, so speaking
again during a transcription loses nothing. A keyboard thread reads typed lines (paste commands
or links). next() returns whichever comes first. Typing while a
reply is being read aloud cuts the reading; an empty Enter just cuts it.

While Connor talks or the agent works, the mic is in watch mode: only phrases that call Connor by
name count ("Connor" -> stop talking and listen; "Connor, pará" -> also stop the agent's turn;
"Connor, <something>" -> stop talking and take <something> as the next message). Connor's own voice
from the speakers never leaves a pause, so watch mode does not wait for one: it transcribes
overlapping 2 s windows of audio and looks for the name in each.
"""
import collections
import re
import os
import queue
import tempfile
import threading
import time

from . import listen, speech, ui

try:
    import readline  # noqa: F401  (line editing for typed input)
except ImportError:
    pass

YEL, DIM, RST = "\033[33m", "\033[2m", "\033[0m"

WAKE = re.compile(r"\b[ck]h?o+n+n?o+r+s?\b", re.I)                   # whisper spells it Connor/Conor/Konor
STOP = re.compile(r"^(par[aá]|parar|para ya|fren[aá]|frenar|stop|basta|cancel[aá]|cancelar|alto|"
                  r"deten\w*|cort[aá]|abort\w*|halt)\b", re.I)
HUSH = re.compile(r"^(call[aá]te|silencio|esper[aá]|escuch[aá]me|wait|hold on|listen|shh+)\b", re.I)
TYPED_STOP = re.compile(r"^\s*(/stop|stop|par[aá]|fren[aá])\s*$", re.I)


BARE_STOP = re.compile(r"^(?:(par[aá]|fren[aá]|basta|stop|alto|cort[aá])[\s,.!¡]*){1,3}$", re.I)


def wake_command(text, spoken=""):
    """('stop' | 'hush' | 'say', rest) if the phrase calls Connor by name, else None. While Connor is
    talking (`spoken`), a phrase that is only "pará" / "basta" / "stop" also counts, unless Connor
    itself is saying that word."""
    m = WAKE.search(text)
    if not m:
        bare = BARE_STOP.match(text.strip())
        if bare and spoken and not re.search(rf"\b{re.escape(bare.group(1))}\b", spoken, re.I):
            return "stop", ""
        return None
    rest = text[m.end():].strip(" ,.!?¡¿…:;-").strip()
    if not rest or HUSH.match(rest):
        return "hush", ""
    if STOP.match(rest):
        return "stop", ""
    return "say", rest[0].upper() + rest[1:]


def accept_wake(cmd, spoken):
    """Connor's own voice says its name only if its text does: then only an explicit command counts."""
    if not WAKE.search(spoken or ""):
        return True
    return cmd[0] == "stop"


WINDOW, STEP = 2.0, 1.0      # watch-mode windows: length and hop, in seconds


class Inputs:
    def __init__(self):
        self.q = queue.Queue()
        self.voice_on = True
        self._lock = threading.Lock()
        self._listening = threading.Event()
        self._gen = 0            # bumped each time an input is taken; stale phrases are dropped
        self._phrases = queue.Queue()
        self._pending = 0        # phrases heard but not transcribed yet
        self._hearing = False    # a phrase is being recorded right now
        self._watching = threading.Event()   # Connor talks or the agent works: listen for its name only
        self._wake_phrases = queue.Queue(maxsize=1)   # only the newest window matters
        self._last_wake = 0.0
        self.on_wake = None      # called with ("stop" | "hush" | "say", rest)
        self._dir = tempfile.mkdtemp(prefix="connor-")
        threading.Thread(target=self._keyboard, daemon=True).start()
        threading.Thread(target=self._capture, daemon=True).start()
        threading.Thread(target=self._transcriber, daemon=True).start()
        threading.Thread(target=self._wake_transcriber, daemon=True).start()

    def _keyboard(self):
        while True:
            try:
                line = input()
            except (EOFError, OSError):
                return
            if self._watching.is_set() and TYPED_STOP.match(line) and self.on_wake:
                self.on_wake("stop", "")
                continue
            self.q.put(("typed", line, None))

    def watch(self, on):
        """Listen only for Connor's name (while it talks or the agent works)."""
        (self._watching.set if on else self._watching.clear)()

    def inject(self, text):
        """Queue something the user said in watch mode as their next message."""
        self.q.put(("said", text, None))

    def _heard(self):
        ui.status.start("hearing you")

    def _capture(self):
        seg = listen.Segmenter(on_start=self._heard)
        window = collections.deque(maxlen=int(WINDOW * 1000 / listen.FRAME_MS))
        hop = int(STEP * 1000 / listen.FRAME_MS)
        since = 0
        while True:
            mic = listen.open_mic()
            was_on, gen = False, self._gen
            for frame in listen.read_frames(mic.stdout):
                if self._watching.is_set() and not self._listening.is_set():
                    window.append(frame)
                    since += 1
                    if since >= hop and len(window) == window.maxlen:
                        since = 0
                        if sum(listen.rms(f) > listen.MIN_LEVEL for f in window) >= 8:   # someone is talking
                            self._offer_window(b"".join(window))
                else:
                    window.clear()
                    since = 0
                if not self._listening.is_set() or gen != self._gen:
                    seg.reset()                   # _stop_listening already cleared the indicator
                    self._hearing = False
                    was_on, gen = self._listening.is_set(), self._gen
                    continue
                if not was_on:                    # a fresh listen: forget audio from before it
                    seg.reset()
                    was_on = True
                pcm = seg.feed(frame)
                self._hearing = seg.phrase is not None
                if pcm is None:
                    continue
                if pcm:
                    self._pending += 1
                    ui.status.set("transcribing")
                    self._phrases.put((pcm, gen))
                elif not self._pending:           # a blip, not a phrase
                    ui.status.stop()
            mic.wait()
            time.sleep(1)                         # mic went away (device change): reopen it

    def _transcriber(self):
        n = 0
        while True:
            pcm, gen = self._phrases.get()
            text = ""
            if gen == self._gen:
                n += 1
                path = os.path.join(self._dir, f"utt{n % 4}.wav")
                listen.write_wav(path, pcm)
                text = listen.transcribe(path)
            self._pending -= 1
            if not self._pending and gen == self._gen:     # a turn may own the status line now
                ui.status.stop()
            if text and gen == self._gen:
                self.q.put(("voice", text, gen))

    def _offer_window(self, pcm):
        try:
            self._wake_phrases.put_nowait(pcm)
        except queue.Full:                    # whisper is still on an older window: replace it
            try:
                self._wake_phrases.get_nowait()
            except queue.Empty:
                pass
            self._wake_phrases.put_nowait(pcm)

    def _wake_transcriber(self):
        n = 0
        while True:
            pcm = self._wake_phrases.get()
            if not self._watching.is_set() or self._listening.is_set():
                continue
            n += 1
            path = os.path.join(self._dir, f"wake{n % 4}.wav")
            listen.write_wav(path, pcm)
            text = listen.transcribe(path, prompt="Connor")
            talking = speech.speaking_text if speech.is_talking() else ""
            cmd = wake_command(text, talking) if text else None
            if not cmd or not accept_wake(cmd, speech.speaking_text) or not self.on_wake:
                continue
            if time.time() - self._last_wake < 2.5:      # overlapping windows hear it twice
                continue
            self._last_wake = time.time()
            self.on_wake(*cmd)

    def _stop_listening(self):
        with self._lock:
            self._listening.clear()
            self._gen += 1
        ui.status.stop()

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

    def _voice_rest(self, first, gen):
        """The user kept talking after a pause: wait for the rest and send it all as one message."""
        parts = [first]
        grace = time.time() + 0.6               # a moment to notice the user is starting again
        while self._pending or self._hearing or time.time() < grace:
            try:
                kind, text, g = self.q.get(timeout=0.1)
            except queue.Empty:
                continue
            if kind == "voice" and g == gen:
                parts.append(text)
            elif kind == "typed":
                self.q.put((kind, text, g))       # keep typed lines for the next turn
                break
        return " ".join(parts)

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
            if kind == "said":
                return "voice", text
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
            if kind == "said":
                self._stop_listening()
                return "voice", text
            if kind == "voice" and gen != self._gen:
                continue
            if kind == "typed" and not text.strip():
                if not self.voice_on:
                    self.voice_on = True
                    shown = False
                continue
            if kind == "voice":
                text = self._voice_rest(text, gen)
            self._stop_listening()
            if kind == "typed":
                text = self._typed_rest(text)
            return kind, text
