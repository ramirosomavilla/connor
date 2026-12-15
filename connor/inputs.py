"""User input from the mic and the keyboard at the same time.

The mic stays open; a capture thread cuts phrases while Connor is waiting for input and a transcriber
thread turns them into text, so speaking again during a transcription loses nothing. The phrase path
is closed while Connor talks and for TALK_TAIL after, so Connor never takes its own voice as the
user's; a transcript that still repeats a whole line Connor said in the last seconds is dropped too
(only a whole line: an answer to Connor reuses its words).
A keyboard thread reads typed lines (paste commands or links). next() returns whichever comes first.

While Connor talks or the agent works, only speech addressed to Connor counts ("Connor" -> stop
talking and listen; "Connor, pará" -> also stop the agent's turn; "Connor, <something>" -> stop
talking and take <something> as the next message; while it talks, a bare "pará" / "esperá" too).
Two paths hear it:
- barge-in: while Connor plays audio it rendered itself, the echo gate (bargein.py) compares the mic
  with that audio. When the user starts talking over it, the reading pauses at once (~0.3-0.5 s), the
  phrase is transcribed, and it is either a command, or echo/noise (the reading resumes where it
  paused), or plain speech not meant for Connor (the reading stays cut, nothing is sent).
- name windows: Connor's own voice never leaves a pause, so while Connor talks or the agent works,
  overlapping 2 s windows that hold voice (louder than the room's noise) are transcribed with the
  small model, looking for the name. They also cover the agent working in silence and TTS engines
  with no reference audio. Idle, paused or quiet, no window is transcribed. A window only holds the start of "Connor, <message>",
  so when it hears one, Connor goes quiet and the message is recorded to its end (a follow-up) and
  transcribed with the large model.
Both record with the room's noise floor (measured while Connor is quiet) already known, so steady
sound (a fan, music) does not keep them recording.

Only the Connor that has the mic (instances.py) hears anything: the others drop every mic frame, so
no phrase, window or barge-in reaches whisper, and after MUTED_CLOSE they close the mic.

The keyboard acts on the first keystroke: Esc cuts Connor and stops the agent's turn (like Esc in
Claude Code), Tab switches the view (Connor / Claude), any other key cuts the reading. The rest of the line is then edited as usual; an Esc
in the middle of a line belongs to the line editor and is not a cut. A lone space or control key only
cuts: it is not kept, so the next key is read on its own again.
"""
import collections
import os
import queue
import re
import select
import sys
import threading
import time
import unicodedata

from . import instances, listen, speech, ui

try:
    import readline  # noqa: F401  (line editing for typed input)
except ImportError:
    pass
try:
    import fcntl
    import termios
except ImportError:                       # not a Unix terminal: plain input()
    termios = None

BOLD, DIM, RST = ui.BOLD, ui.DIM, ui.RST

NAME = re.compile(r"\b(c|k)h?o+(n+d?|m)\s?n?(o|e)+r+s?\b")  # Connor/Conor/Konor/Coner/Comor/Condor
STOP = re.compile(r"^(para(r|da|te)?|frena(r|te)?|stop|basta|cancela(r|lo)?|alto|deten\w*|corta(la)?|"
                  r"abort\w*|halt)\b")      # whisper often adds a syllable: "¡Conor, parada!"
HUSH = re.compile(r"^(callate|silencio|espera|escuchame|wait|hold on|listen|shh+)\b")
BARE = re.compile(r"^(?:(para|frena|basta|stop|alto|corta|espera|callate|silencio|wait)\s*){1,3}$")
BARE_HUSH = {"espera", "callate", "silencio", "wait"}
TYPED_STOP = re.compile(r"^\s*(/stop|stop|par[aá]|fren[aá])\s*$", re.I)
LOCAL = re.compile(r"^\s*/(mic|vista|view)\s*$", re.I)     # typed commands for Connor itself, never sent

WINDOW, STEP = 2.0, 1.0      # name windows: length and hop, in seconds
TALK_TAIL = 0.4              # the phrase path opens this long after Connor stops making sound
CONFIRM_SILENCE = 0.6        # pause that ends an interruption
CONFIRM_MAX = 8.0            # longest interruption kept
FOLLOW_MAX = 30.0            # longest "Connor, <message>" recorded after a name window
ECHO_RESUME = 0.3            # after a false barge-in, wait this long and resume the reading
INTERRUPT_PRE_ROLL = 0.4    # audio kept from before a barge-in onset (detected 120-330 ms in)
FIRE_GAP = 2.5               # seconds in which the barge-in and the overlapping windows count as one command
WINDOW_VOICED = 8            # frames above the voice bar a name window needs to be transcribed
MUTED_CLOSE = 10.0           # seconds without the mic before the mic stream itself is closed


def _fold(text):
    """Lowercase without accents, one character per character of text (so match positions map back)."""
    return "".join(unicodedata.normalize("NFD", c)[0].lower()[:1] for c in text)


def wake_command(text, talking=False):
    """('stop' | 'hush' | 'say', rest) if the phrase is for Connor, else None.

    It is for Connor when it calls it by name; while Connor is talking, a phrase made only of "pará",
    "basta", "esperá"... also counts. Accents and ¡¿ are ignored: whisper writes "¡Para! ¡Para!"."""
    m = NAME.search(_fold(text))
    if not m:
        words = speech.normalize(text)
        if talking and BARE.match(words):
            return ("hush" if words.split()[0] in BARE_HUSH else "stop"), ""
        return None
    rest = text[m.end():].strip(" ,.!?¡¿…:;-").strip()
    said = speech.normalize(rest)
    if not said or HUSH.match(said):
        return "hush", ""
    if STOP.match(said):
        return "stop", ""
    return "say", rest[0].upper() + rest[1:]


def classify(text, talking, secs=speech.ECHO_SECS):
    """What a phrase heard while Connor talks or works is: ('stop' | 'hush' | 'say', rest), "echo"
    (Connor's own voice from the last `secs` heard through the speakers, or a lone word of noise), or
    None (someone talking, not to Connor).

    A barge-in recording mixes the user with the end of Connor's sentence, so the words Connor just
    said are set aside before looking for a bare "pará"; what is left decides whether it was echo."""
    words = speech.normalize(text).split()
    if not words:
        return "echo"
    said_name = any(NAME.search(w) for w in speech.recent_words(secs))
    if NAME.search(_fold(text)) and not said_name:     # Connor does not say its own name...
        cmd = wake_command(text, talking)
        if cmd[0] == "say" and (speech.echo_of(cmd[1]) or not speech.fresh_words(cmd[1], secs)):
            return "echo"                 # ...but whisper may hear it in Connor's words ("como" -> "Comor")
        return cmd
    if speech.echo_of(text):
        return "echo"
    fresh = speech.fresh_words(text, secs)
    if not fresh:
        return "echo"
    bare = wake_command(" ".join(fresh), talking)
    if bare:
        return bare
    if len(words) < 3 or 3 * len(fresh) <= len(words):     # "De", "De la", "Ok": echo or noise, not a sentence
        return "echo"
    return None


def _frames(secs):
    return max(1, int(secs * 1000 / listen.FRAME_MS))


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
        self._interruptions = queue.Queue()
        self._confirming = False   # a barge-in or a follow-up is being recorded or transcribed
        self._follow = None        # (window end frame, command) a name window asks to record the rest of
        self._last_wake, self._last_cmd = 0.0, None
        self.on_wake = None      # called with ("stop" | "hush" | "say", rest)
        self.on_key = None       # called with "esc", "tab" or "key" on the first keystroke of a line
        self.on_command = None   # called with "mic" or "vista" for a typed /mic, /vista
        self._tty = None
        if termios and sys.stdin.isatty():
            try:
                self._tty = termios.tcgetattr(sys.stdin.fileno())
            except termios.error:
                pass
        for target in (self._keyboard, self._capture, self._transcriber, self._wake_transcriber, self._confirmer):
            threading.Thread(target=target, daemon=True).start()

    def close(self):
        """Give the terminal back as it was (the keyboard thread may be waiting in no-echo mode)."""
        if self._tty:
            termios.tcsetattr(sys.stdin.fileno(), termios.TCSANOW, self._tty)

    # keyboard

    def _keyboard(self):
        while True:
            try:
                lines = self._read_lines()
            except (EOFError, OSError):
                return
            for line in lines:
                local = LOCAL.match(line)
                if local and self.on_command:
                    self.on_command("mic" if local.group(1).lower() == "mic" else "vista")
                    continue
                if line.strip() and ui.dock.on:      # the input row is emptied: show the line above
                    ui.dock.log(f"{BOLD}you:{RST} {line}  {DIM}(typed){RST}", f"{BOLD}>{RST} {line}")
                if self._watching.is_set() and TYPED_STOP.match(line) and self.on_wake:
                    self.on_wake("stop", "")
                    continue
                self.q.put(("typed", line, None))

    def _key(self, kind):
        if self.on_key:
            self.on_key(kind)

    def _read_lines(self):
        """The next typed line(s). The first keystroke is read on its own, so it can cut Connor at once;
        then it is pushed back into the terminal (TIOCSTI) for input() to edit the whole line."""
        if not self._tty:
            return [input()]
        ui.dock.prompt()
        fd = sys.stdin.fileno()
        cbreak = termios.tcgetattr(fd)
        cbreak[3] &= ~(termios.ICANON | termios.ECHO)
        cbreak[6][termios.VMIN], cbreak[6][termios.VTIME] = 1, 0
        termios.tcsetattr(fd, termios.TCSANOW, cbreak)
        unsent = b""
        try:
            keys = os.read(fd, 1)
            if keys in (b"", b"\x04"):
                raise EOFError
            if keys == b"\x1b":
                if select.select([fd], [], [], 0.03)[0]:
                    os.read(fd, 16)               # an arrow or another escape sequence: ignore it
                else:
                    self._key("esc")
                return []
            if keys in (b"\n", b"\r"):
                ui.dock.clear_input()
                return [""]
            if keys == b"\t" and not select.select([fd], [], [], 0)[0]:   # a lone Tab, not a paste
                self._key("tab")
                return []
            if keys[0] >= 0xC0:                   # utf-8 lead byte: read the rest of the character
                keys += os.read(fd, 1 if keys[0] < 0xE0 else 2 if keys[0] < 0xF0 else 3)
            while select.select([fd], [], [], 0)[0]:     # a paste: keep everything behind it in order
                keys += os.read(fd, 4096)
            self._key("key")
            if not keys.strip() or (len(keys) == 1 and (keys[0] < 0x20 or keys[0] == 0x7F)):
                return []                         # a lone space or control key only cuts: pushed back,
                                                  # it would leave input() waiting on an invisible line
            for i in range(len(keys)):
                try:
                    fcntl.ioctl(fd, termios.TIOCSTI, keys[i:i + 1])
                except OSError:                   # TIOCSTI disabled (Linux 6.2+): hand them over by hand
                    unsent = keys[i:]
                    break
        finally:
            termios.tcsetattr(fd, termios.TCSANOW, self._tty)
        if not unsent:
            return [self._input()]
        *lines, last = unsent.decode("utf-8", "replace").replace("\r", "\n").split("\n")
        ui.dock.prompt(last)
        return lines + [last + self._input(prompt=False)]

    @staticmethod
    def _input(prompt=True):
        """input() on the dock's input row: its own prompt replaces the one drawn before the first key,
        and the row is emptied after Enter (the line is shown above the dock instead)."""
        if not ui.dock.on:
            return input()
        if prompt:
            ui.dock.clear_input()
        try:
            return input(ui.PROMPT if prompt else "")
        finally:
            ui.dock.clear_input()

    # mic

    def watch(self, on):
        """Listen only for Connor's name (while it talks or the agent works)."""
        (self._watching.set if on else self._watching.clear)()

    def inject(self, text):
        """Queue something the user said in watch mode as their next message."""
        self.q.put(("said", text, None))

    def _show(self):
        """Mirror what the mic side is doing into the terminal dock."""
        p = ui.presence
        p.paused, p.waiting, p.hearing = not self.voice_on, self._listening.is_set(), self._hearing
        p.transcribing = self._pending > 0 or self._confirming

    @staticmethod
    def _recorder(silence):
        """A Segmenter for what the user says over Connor or the agent. It starts out knowing the room's
        noise floor, so steady sound (music from another app, a fan) is quiet to it and ends the
        recording instead of keeping it going until the time limit."""
        seg = listen.Segmenter(silence=silence, min_speech=0.1)
        seg.floor = max(speech.gate.noise, listen.MIN_LEVEL / listen.RATIO)
        return seg

    def _drop_audio(self):
        """This Connor lost the mic: forget whatever it was recording."""
        if self._confirming:
            speech.stop()
        self._confirming, self._follow, self._hearing = False, None, False
        ui.presence.level = 0.0

    def _wait_for_mic(self):
        while not instances.has_mic():
            time.sleep(0.3)

    def _capture(self):
        seg = listen.Segmenter()
        recent = collections.deque(maxlen=_frames(WINDOW + 1.5))   # seeds an interruption or a follow-up
        window = collections.deque(maxlen=_frames(WINDOW))
        hop = _frames(STEP)
        since = count = 0
        interruption, kind, heard_for, limit = None, None, 0, 0
        while True:
            self._wait_for_mic()
            mic = listen.open_mic()
            gen = self._gen
            muted = 0
            for frame in listen.read_frames(mic.stdout):
                if not instances.has_mic():           # another Connor has the mic: hear nothing
                    if not muted:
                        seg.reset()
                        window.clear()
                        recent.clear()
                        interruption, since = None, 0
                        self._drop_audio()
                        self._show()
                    muted += 1
                    if muted >= _frames(MUTED_CLOSE):
                        mic.kill()
                        break
                    continue
                muted = 0
                recent.append(frame)
                count += 1
                self._show()
                follow = self._follow
                if interruption is None and follow is not None:     # a window heard "Connor, <message>"
                    self._follow = None
                    interruption, kind, heard_for = self._recorder(listen.SILENCE_SECS), follow, 0
                    limit = _frames(FOLLOW_MAX)
                    for f in list(recent)[-(count - follow[0] + _frames(WINDOW)):]:   # from the window's start
                        interruption.feed(f)
                    window.clear()
                    continue
                if interruption is not None:      # record what the user says (the reading is paused)
                    pcm = interruption.feed(frame)
                    heard_for += 1
                    if pcm is None and (heard_for >= limit
                                        or (interruption.phrase is None and heard_for >= _frames(0.5))):
                        pcm = b"".join(interruption.phrase or [])
                    if pcm is not None:
                        self._interruptions.put((kind, pcm))
                        interruption = None
                    continue
                talking = speech.is_talking()
                if not talking:
                    speech.gate.idle(frame)
                if talking and speech.gate.feed(frame):           # the user talks over Connor
                    speech.pause()
                    self._confirming, self._follow = True, None   # this recording covers what a window heard
                    interruption, kind, heard_for = self._recorder(CONFIRM_SILENCE), None, 0
                    limit = _frames(CONFIRM_MAX)
                    for f in list(recent)[-_frames(INTERRUPT_PRE_ROLL):]:
                        interruption.feed(f)
                    window.clear()
                    continue
                phrase_open = (self._listening.is_set() and not self._confirming
                               and not talking and speech.silent_for() > TALK_TAIL)
                if (self._watching.is_set() and (talking or ui.presence.busy)
                        and not phrase_open and not self._confirming):
                    window.append(frame)
                    since += 1
                    if since >= hop and len(window) == window.maxlen:
                        since = 0
                        if self._voiced(window):
                            self._offer_window(b"".join(window), count)
                else:
                    window.clear()
                    since = 0
                if not phrase_open or gen != self._gen:   # forget audio from before a fresh listen
                    seg.reset()
                    self._hearing = False
                    gen = self._gen
                    continue
                pcm = seg.feed(frame)
                if seg.phrase is not None and not self._hearing:
                    listen.warm("phrase")         # its model loads while the user is still talking
                self._hearing = seg.phrase is not None
                ui.presence.level = seg.level
                if pcm:
                    self._pending += 1
                    self._phrases.put((pcm, gen))
            mic.wait()
            if muted:
                continue                          # closed while muted: reopen once the mic is back
            time.sleep(1)                         # mic went away (device change): reopen it

    @staticmethod
    def _voiced(window):
        """Someone talks in this window: enough frames above the voice bar (1% of full scale, raised with
        the room's noise floor), so a fan or a quiet room never costs a transcription."""
        bar = max(listen.MIN_LEVEL, speech.gate.noise * listen.RATIO)
        return sum(listen.rms(f) > bar for f in window) >= WINDOW_VOICED

    def _transcriber(self):
        while True:
            pcm, gen = self._phrases.get()
            text = listen.transcribe(pcm) if gen == self._gen and instances.has_mic() else ""
            if text and speech.echo_of(text, whole=True):
                ui.dock.print(f"{DIM}(ignored my own voice: {text}){RST}")
                text = ""
            self._pending -= 1
            if text and gen == self._gen:
                self.q.put(("voice", text, gen))

    def _confirmer(self):
        while True:
            follow, pcm = self._interruptions.get()
            try:
                if not instances.has_mic():           # recorded just before the mic was taken away
                    pass
                elif follow:
                    self._follow_up(pcm, follow[1])
                else:
                    self._confirm(pcm)
            except Exception:                     # this thread must survive, or the next barge-in would
                speech.resume()                   # leave the reading paused for good
            finally:
                try:
                    self._wake_phrases.get_nowait()       # a window from before the recording: stale
                except queue.Empty:
                    pass
                self._confirming = False

    def _confirm(self, pcm):
        """Decide what a barge-in was, while the reading is paused."""
        text = listen.transcribe_wake(pcm) if pcm else ""
        secs = len(pcm) / (2 * listen.RATE) + 2          # the recording, plus the moment before it
        got = classify(text, True, secs) if text else "echo"
        if got == "echo":
            speech.gate.judged(False, text)
            time.sleep(ECHO_RESUME)
            speech.resume()
            return
        speech.gate.judged(True, text)
        if not got or got[0] == "say":            # the small model may miss the name, and the message
            full = listen.transcribe(pcm)         # itself deserves the large one
            better = classify(full, True, secs) if full else None
            got = better if isinstance(better, tuple) and (not got or better[0] == "say") else got
        if not got:
            ui.dock.print(f"{DIM}(not sent — say \"Connor, …\" to talk to me: {text}){RST}")
        if not got or not self._fire(*got):
            speech.stop()

    def _follow_up(self, pcm, heard):
        """A name window heard the start of "Connor, <message>" (`heard`); pcm runs from that window to
        the end of the message. The large model transcribes it whole; if it loses the name, the window
        already showed the message is for Connor."""
        text = listen.transcribe(pcm) if pcm else ""
        got = wake_command(text) if text else None
        if not got and text and not speech.echo_of(text):
            got = ("say", text)
        self._fire(*(got or heard))

    def _offer_window(self, pcm, end):
        try:
            self._wake_phrases.put_nowait((pcm, end))
        except queue.Full:                    # whisper is still on an older window: replace it
            try:
                self._wake_phrases.get_nowait()
            except queue.Empty:
                pass
            self._wake_phrases.put_nowait((pcm, end))

    def _wake_transcriber(self):
        while True:
            pcm, end = self._wake_phrases.get()
            if not self._watching.is_set() or self._confirming or not instances.has_mic():
                continue
            text = listen.transcribe_wake(pcm)
            got = classify(text, speech.is_talking(), WINDOW + 2) if text else None
            if not isinstance(got, tuple) or self._confirming:
                continue
            if got[0] != "say":
                self._fire(*got)
            elif not self._repeat("say"):         # only the start of a message: quiet, then record the rest
                self._confirming = True
                self._fire("hush", "")
                self._follow = (end, got)

    def _repeat(self, cmd):
        """True if cmd only repeats the last command (the barge-in and the overlapping windows may all
        hear it). A "hush" does not hold back a stop or a message right after it: a window may catch
        the name alone and the next one the whole "Connor, pará"."""
        return time.time() - self._last_wake < FIRE_GAP and not (self._last_cmd == "hush" and cmd != "hush")

    def _fire(self, cmd, rest):
        """Hand a command to on_wake, once."""
        if not self.on_wake or self._repeat(cmd):
            return False
        self._last_wake, self._last_cmd = time.time(), cmd
        self.on_wake(cmd, rest)
        return True

    # taking input

    def _stop_listening(self):
        with self._lock:
            self._listening.clear()
            self._gen += 1
        self._show()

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
        self._show()
        ui.dock.print(f"{DIM}voice paused — press Enter to resume, or keep typing{RST}")

    def next(self, after=None):
        """Block until the user says or types something. `after` is a reading still going on: typing
        cuts it; voice is only taken once it ends (so Connor does not hear itself)."""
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
        while True:
            if self.voice_on and not self._listening.is_set():
                self._listening.set()
                self._show()
            kind, text, gen = self.q.get()
            if kind == "said":
                self._stop_listening()
                return "voice", text
            if kind == "voice" and gen != self._gen:
                continue
            if kind == "typed" and not text.strip():
                if not self.voice_on:
                    self.voice_on = True
                    self._show()
                continue
            if kind == "voice":
                text = self._voice_rest(text, gen)
            self._stop_listening()
            if kind == "typed":
                text = self._typed_rest(text)
            return kind, text
