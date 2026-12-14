"""Text-to-speech: turn an agent's markdown reply into speakable prose and read it aloud.

With macOS `say`, Connor renders each few sentences to a 16 kHz WAV first and plays it with afplay.
Having the exact audio it plays is what lets the mic tell Connor's own voice from the user's talking
over it (bargein.py) and lets a paused reading resume at the word where it stopped. Rendering takes ~0.5 s whatever the length, so the next sentence renders while one plays, and
the fixed acks and "still on it" lines are rendered once into a cache (prepare()).
A custom CONNOR_TTS command or espeak is streamed as before: with no reference audio, only the name
windows (inputs.py) can interrupt it.

Every sentence Connor says is kept for a few seconds with its timing, so a transcript that is only
Connor's own voice coming back through the speakers can be recognised and dropped (echo_of(),
fresh_words()).
"""
import collections
import difflib
import hashlib
import itertools
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unicodedata
import wave

from . import bargein, instances
from .listen import rms, write_wav

ES = {"que", "el", "la", "los", "las", "de", "en", "es", "un", "una", "para", "con", "por", "no", "lo", "se", "del", "y", "está", "hay"}
EN = {"the", "is", "are", "to", "of", "and", "in", "it", "that", "for", "with", "this", "you", "on", "be", "not", "a"}
CACHE = os.path.expanduser("~/.cache/connor/tts")
CHUNK = 60                # characters: shorter sentences are joined up to about this size
ECHO_SECS = 10            # how far back a transcript is compared with what Connor said
CHARS_PER_SEC = 15        # speaking speed estimate when the audio length is unknown (streamed TTS)
BYTES_PER_SEC = 32000     # rendered speech: 16 kHz s16le mono
REPLAY = 0.5              # a reading resumed after a false barge-in goes back this long before the pause
GAP_LEVEL = 150           # rendered audio quieter than this is a gap between words
MAX_FALSE_ONSETS = 2      # false barge-ins in one chunk before the rest of it plays without barge-in

gate = bargein.EchoGate()


def to_speakable(text):
    text = re.sub(r"```.*?```", " (code block) ", text, flags=re.S)
    text = re.sub(r"^\s*\|.*\|\s*$", "", text, flags=re.M)        # tables
    text = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", text)            # links
    text = re.sub(r"https?://\S+", " link ", text)
    text = re.sub(r"`([^`]*)`", r"\1", text)
    text = re.sub(r"[*_#>~]+", "", text)
    text = re.sub(r"^\s*[-•]\s+", "", text, flags=re.M)
    text = re.sub(r"\n{2,}", ".\n", text)
    return re.sub(r"[ \t]+", " ", text).strip()


def language(text):
    words = re.findall(r"[a-záéíóúñü]+", text.lower())
    return "es" if sum(w in ES for w in words) >= sum(w in EN for w in words) else "en"


def normalize(text):
    """Lowercase words without accents or punctuation: how transcripts and Connor's lines are compared."""
    text = unicodedata.normalize("NFD", text.lower())
    text = "".join(c for c in text if unicodedata.category(c) != "Mn")
    return " ".join(re.sub(r"[^a-z0-9ñ ]", " ", text).split())


def sentences(text):
    """Split speakable text into sentences (joining short ones): each is rendered and played on its own,
    and a paused reading resumes from the start of one."""
    chunks, cur = [], ""
    for piece in re.split(r"(?<=[.!?])\s+|\n+", text):
        piece = piece.strip()
        if not re.search(r"\w", piece):            # a stray "." left by a paragraph break
            continue
        cur = f"{cur} {piece}".strip()
        if len(cur) >= CHUNK:
            chunks.append(cur)
            cur = ""
    return chunks + [cur] if cur else chunks


_voices = {}


def _best_voice(lang):
    """The most natural installed macOS voice for the language: Premium > Enhanced > the default."""
    if lang in _voices:
        return _voices[lang]
    default = {"es": "Paulina", "en": "Samantha"}[lang]
    try:
        listing = subprocess.run(["say", "-v", "?"], capture_output=True, text=True, timeout=5).stdout
    except Exception:
        listing = ""
    ranked = []
    for line in listing.splitlines():
        m = re.match(r"^(.+?)\s+([a-z]{2})_[A-Z]{2,3}\s+#", line)
        if not m or m.group(2) != lang:
            continue
        name = m.group(1).strip()
        rank = 2 if "Premium" in name else 1 if "Enhanced" in name else 0
        if rank:
            ranked.append((rank, name))
    _voices[lang] = max(ranked)[1] if ranked else default
    return _voices[lang]


def _say_args(lang):
    voice = os.environ.get(f"CONNOR_VOICE_{lang.upper()}") or _best_voice(lang)
    return ["say", "-v", voice, "-r", _rate()]


def _rate():
    """Words per minute: CONNOR_RATE times this Connor's speed (`connor speed`, the Orca plugin)."""
    return instances.rate(os.environ.get("CONNOR_RATE", "195"))


def _command(lang):
    """Streaming TTS command that reads text on stdin. CONNOR_TTS overrides it (e.g. "piper ...")."""
    custom = os.environ.get("CONNOR_TTS")
    if custom:
        return custom.split()
    if sys.platform == "darwin" and shutil.which("say"):
        return _say_args(lang)
    for exe in ("espeak-ng", "espeak"):
        if shutil.which(exe):
            return [exe, "-v", lang, "-s", _rate(), "--stdin"]
    return None


def renders():
    """True when speech is rendered to audio Connor plays itself (macOS say + afplay)."""
    return (not os.environ.get("CONNOR_TTS") and sys.platform == "darwin"
            and bool(shutil.which("say")) and bool(shutil.which("afplay")))


def _for_say(text):
    return re.sub(r"\s*(…|\.\.\.)\s*", " [[slnc 350]] ", text)     # "…" becomes a real pause, like a person


_tmp = None
_names = itertools.count()


def _tmpdir():
    global _tmp
    if _tmp is None:
        _tmp = tempfile.mkdtemp(prefix="connor-tts-")
    return _tmp


def _render(text, lang, path):
    """Render text with `say` to a 16 kHz mono WAV at path. Returns its PCM, or None if it failed."""
    txt = os.path.join(_tmpdir(), f"{threading.get_ident()}.txt")
    with open(txt, "w", encoding="utf-8") as f:
        f.write(_for_say(text))
    part = path + ".part"
    run = subprocess.run(_say_args(lang) + ["-o", part, "--file-format=WAVE", "--data-format=LEI16@16000",
                                            "-f", txt], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    os.remove(txt)
    if run.returncode or not os.path.exists(part):
        return None
    os.replace(part, path)
    try:
        with wave.open(path) as w:
            return w.readframes(w.getnframes())
    except (OSError, wave.Error, EOFError):
        return None


def _cache_path(text, lang):
    key = hashlib.sha1("|".join(_say_args(lang) + [text]).encode("utf-8")).hexdigest()
    return os.path.join(CACHE, key + ".wav")


def _audio(text, lang):
    """(wav path, pcm, cached) for one chunk; a cached rendering when there is one."""
    cached = _cache_path(text, lang)
    if os.path.exists(cached):
        try:
            with wave.open(cached) as w:
                return cached, w.readframes(w.getnframes()), True
        except (OSError, wave.Error, EOFError):
            pass
    path = os.path.join(_tmpdir(), f"{next(_names)}.wav")
    pcm = _render(text, lang, path)
    return (path, pcm, False) if pcm else None


def prepare():
    """Render the acks and "still on it" lines into the cache in the background, so they start at once."""
    if not renders():
        return

    def run():
        os.makedirs(CACHE, exist_ok=True)
        for table in (ACKS, STILL):
            for lang, phrases in table.items():
                for phrase in phrases:
                    for chunk in sentences(to_speakable(phrase)):
                        if not os.path.exists(_cache_path(chunk, lang)):
                            _render(chunk, lang, _cache_path(chunk, lang))
    threading.Thread(target=run, daemon=True).start()


# What Connor said lately: {"t0", "t1" (None while playing), "dur", "words"} per chunk.
_said = collections.deque(maxlen=40)
_lock = threading.Lock()


def _recent(secs):
    """For each chunk Connor said in the last `secs` seconds, the normalised words it reached (by
    estimated timing)."""
    now, out = time.time(), []
    with _lock:
        entries = list(_said)
    for e in entries:
        end = e["t1"] or now
        if end < now - secs or not e["words"]:
            continue
        n, reached = len(e["words"]), []
        for k, w in enumerate(e["words"]):
            t = e["t0"] + e["dur"] * k / n
            if t > end + 0.3:                 # never reached: the reading was cut before it
                break
            if t >= now - secs - 0.5:
                reached.append(w)
        if reached:
            out.append(reached)
    return out


def recent_words(secs):
    """Normalised words Connor said in the last `secs` seconds."""
    return [w for chunk in _recent(secs) for w in chunk]


def _similar(a, b, cut):
    return difflib.SequenceMatcher(None, a, b).ratio() >= cut


def echo_of(text, whole=False):
    """True if a transcript of three or more words is mostly what Connor said in the last ECHO_SECS:
    its own voice heard back. Shorter transcripts ("sí", "dale") are too common to judge this way.

    While Connor plays (barge-in, name windows) the mic hears any stretch of it, so the transcript is
    compared as text (difflib ratio >= 0.6) against every stretch of about as many words, and a misheard
    echo ("para el usuario" for "la del usuario") still matches. With whole=True (a phrase heard once
    Connor is quiet) only a near-full repeat of one chunk counts (>= 70% of its words, ratio >= 0.8):
    an answer to Connor reuses its words ("¿querés que te cuente cómo?" -> "sí, contame cómo") and must
    still be sent."""
    words = normalize(text).split()
    if len(words) < 3:
        return False
    said, n = " ".join(words), len(words)
    if whole:
        return any(n >= 0.7 * len(chunk) and _similar(said, " ".join(chunk), 0.8)
                   for chunk in _recent(ECHO_SECS))
    heard = recent_words(ECHO_SECS)
    return bool(heard) and any(_similar(said, " ".join(heard[i:i + size]), 0.6)
                               for size in (n - 1, n, n + 1) for i in range(max(1, len(heard) - size + 1)))


def fresh_words(text, secs):
    """The transcript's words that Connor did not say in the last `secs` (close spellings count as said:
    whisper mishears the echo, "buenas" for "bueno")."""
    heard = set(recent_words(secs))
    return [w for w in normalize(text).split()
            if w not in heard and not (len(w) > 2 and any(_similar(w, h, 0.7) for h in heard))]


def _discard(got):
    """Delete a rendered chunk unless it is a cached one."""
    if got and not got[2]:
        try:
            os.remove(got[0])
        except OSError:
            pass


def _resume_point(pcm, pos):
    """Where to resume a reading paused at byte `pos` of a chunk: REPLAY earlier (the pause comes a
    moment after the user started), moved back to the nearest gap between words in the 0.3 s before,
    so the resumed audio does not start mid-word."""
    frame = bargein.FRAME * 2
    pos = max(0, min(len(pcm), pos - int(REPLAY * BYTES_PER_SEC))) // frame * frame
    for start in range(pos, max(-1, pos - BYTES_PER_SEC * 3 // 10), -frame):
        if rms(pcm[start:start + frame]) < GAP_LEVEL:
            return start
    return pos


_warned = False


def _warn(message):
    """Tell the user once that speech is broken (a wrong CONNOR_TTS, afplay missing...)."""
    global _warned
    if not _warned:
        _warned = True
        from . import ui                      # ui imports this module
        ui.dock.print(f"connor: speech failed: {message}")


class Playback:
    """One utterance, played chunk by chunk. Callers treat it like a TTS process: poll() and wait().

    pause() cuts the sound at once (killing afplay: SIGSTOP does not silence it) and remembers where;
    resume() goes on from a word gap just before that point (after a false barge-in) instead of
    replaying the whole chunk; stop() ends it for good. After MAX_FALSE_ONSETS false barge-ins in one
    chunk, the rest of it plays with barge-in off (the name windows and the keyboard still cut it), so
    steady noise or a loud echo cannot restart it forever. If the TTS cannot start, the utterance ends
    (with a message) instead of leaving everyone waiting for it."""

    def __init__(self, text, lang, stream_cmd=None):
        self.lang, self.cmd = lang, stream_cmd
        self.chunks = [text] if stream_cmd else sentences(text)
        self.index = 0
        self.offset = 0                   # bytes of the current chunk already heard (rendered speech)
        self.state = "playing"            # playing | paused | stopped
        self._proc = None
        self._token = None                # the echo gate's reference for the chunk playing now
        self._false = collections.Counter()   # chunk index -> false barge-ins
        self._audio = {}                  # chunk index -> (path, pcm, cached) or None
        self._cv = threading.Condition()
        self._done = threading.Event()
        if not stream_cmd:
            threading.Thread(target=self._render_all, daemon=True).start()
        threading.Thread(target=self._play, daemon=True).start()

    def poll(self):
        return 0 if self._done.is_set() else None

    def wait(self):
        self._done.wait()
        return 0

    def talking(self):
        return self.state == "playing" and not self._done.is_set()

    def _render_all(self):
        for n, chunk in enumerate(self.chunks):
            if self.state == "stopped":
                return
            got = _audio(chunk, self.lang)
            with self._cv:
                self._audio[n] = got
                self._cv.notify_all()
                if self._done.is_set():           # stopped while rendering: nobody will play or delete it
                    _discard(got)

    def _start(self, n):
        """Start playing chunk n from self.offset (called with the lock held). Returns (process,
        reference PCM, temporary file to delete after it) or None."""
        if self.cmd:
            proc = subprocess.Popen(self.cmd, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL,
                                    stderr=subprocess.DEVNULL, start_new_session=True)
            body = _for_say(self.chunks[n]) if self.cmd[0] == "say" else self.chunks[n]
            try:
                proc.stdin.write(body.encode("utf-8"))
                proc.stdin.close()
            except OSError:                       # it exited at once (EPIPE)
                proc.kill()
                raise
            return proc, None, None
        while n not in self._audio and self.state == "playing":
            self._cv.wait()
        got = self._audio.get(n)
        if self.state != "playing" or not got:
            return None
        path, pcm, tmp = got[0], got[1][self.offset:], None
        if self.offset:                           # resuming mid-chunk: play only the rest
            path = tmp = os.path.join(_tmpdir(), f"{next(_names)}.wav")
            write_wav(tmp, pcm)
        return subprocess.Popen(["afplay", path], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                stderr=subprocess.DEVNULL, start_new_session=True), pcm, tmp

    def _play(self):
        try:
            self._run()
        except (OSError, ValueError) as e:        # a missing or broken TTS command, afplay not starting
            _warn(e)
        finally:
            gate.stop(self._token)
            with self._cv:
                self.state = "stopped"
                if self._proc and self._proc.poll() is None:
                    self._proc.kill()
                self._done.set()
                for got in self._audio.values():
                    _discard(got)

    def _run(self):
        global _quiet_since
        while True:
            with self._cv:
                while self.state == "paused":
                    self._cv.wait()
                if self.state == "stopped" or self.index >= len(self.chunks):
                    return
                if not instances.has_mic():           # another Connor took the mic: go quiet
                    return
                n = self.index
                started = self._start(n)
                if not started:
                    if self.state == "playing":       # the chunk failed to render: skip it
                        self.index, self.offset = n + 1, 0
                    continue
                self._proc, pcm, tmp = started
                text, words = self.chunks[n], normalize(self.chunks[n]).split()
                if self.offset:                       # only the rest of the chunk is said this time
                    words = words[round(len(words) * self.offset / (self.offset + len(pcm))):]
                dur = len(pcm) / BYTES_PER_SEC if pcm is not None else len(text) / CHARS_PER_SEC
                entry = {"t0": time.time(), "t1": None, "dur": dur, "words": words}
                with _lock:
                    _said.append(entry)
                listened = pcm is not None and self._false[n] < MAX_FALSE_ONSETS
                self._token = gate.start(pcm) if listened else None
            self._proc.wait()
            gate.stop(self._token)
            with self._cv:
                entry["t1"] = _quiet_since = time.time()
                if tmp:
                    os.remove(tmp)
                if pcm is None and self.state == "playing":   # streamed: it lasted as long as the speech
                    entry["dur"] = entry["t1"] - entry["t0"]
                self._proc = None
                if self.state == "playing":
                    self.index, self.offset = n + 1, 0
                elif self.state == "paused" and pcm is not None:
                    heard = self.offset + int((entry["t1"] - entry["t0"]) * BYTES_PER_SEC)
                    self.offset = _resume_point(self._audio[n][1], heard)

    def _set(self, state):
        with self._cv:
            if self.state == "stopped" or self._done.is_set():
                return
            self.state = state
            if state != "playing" and self._proc and self._proc.poll() is None:
                self._proc.kill()
            self._cv.notify_all()

    def pause(self):
        if self.state == "playing":
            self._set("paused")

    def resume(self):
        """Play on after a barge-in that was not the user (it counts against the chunk)."""
        if self.state == "paused":
            self._false[self.index] += 1
            self._set("playing")

    def stop(self):
        self._set("stopped")


_current = None
_quiet_since = 0.0        # when Connor's last sound ended


def is_talking():
    """Connor is reading something (rendering counts; a paused reading does not)."""
    return _current is not None and _current.talking()


def speaking_text():
    """The sentence Connor is saying now ('' when it is quiet), for the terminal dock."""
    cur = _current
    if cur is None or not cur.talking():
        return ""
    return cur.chunks[min(cur.index, len(cur.chunks) - 1)]


def silent_for():
    """Seconds since Connor last made a sound (0 while it talks)."""
    return 0.0 if is_talking() else time.time() - _quiet_since


def pause():
    if _current:
        _current.pause()


def resume():
    if _current:
        _current.resume()


def stop():
    """Stop Connor's own reading."""
    if _current:
        _current.stop()


def stop_all():
    """Also stop speech started by other processes (speaker-mode hooks)."""
    stop()
    for proc in ("say", "espeak-ng", "espeak"):
        subprocess.run(["pkill", "-x", proc], stderr=subprocess.DEVNULL)


def speak(text, wait=False):
    """Read text aloud. Returns the Playback (None if nothing to say, or if another Connor has the mic:
    then the text is only on screen); waits for it if wait=True."""
    text = to_speakable(text or "")
    if not text or not instances.has_mic():
        return None
    lang = language(text)
    cmd = None if renders() else _command(lang)
    if cmd is None and not renders():
        print("connor: no TTS engine found (install espeak-ng or set CONNOR_TTS)", file=sys.stderr)
        return None
    global _current
    stop()
    proc = _current = Playback(text, lang, cmd)
    if wait:
        proc.wait()
    return proc


def speak_detached(text):
    """Read text aloud in a TTS process that outlives this one (speaker-mode hooks exit right away)."""
    text = to_speakable(text or "")
    cmd = _command(language(text)) if text else None
    if not cmd:
        return
    proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL,
                            stderr=subprocess.DEVNULL, start_new_session=True)
    proc.stdin.write((_for_say(text) if cmd[0] == "say" else text).encode("utf-8"))
    proc.stdin.close()


ACKS = {"es": ["Mmm… dale, dejame ver.", "Ajá… a ver.", "Uh, buena. Dame un segundo.", "Ok, ok… lo miro.",
               "Eh… dale, ya me fijo.", "A ver, a ver…", "Mirá… dejame chequear.", "Dale, dale. Un toque."],
        "en": ["Hmm… okay, let me check.", "Uh-huh… one sec.", "Oh, good one. Give me a moment.",
               "Okay, okay… looking.", "Right… let me see.", "Sure… give me a sec."]}
# Said when a turn runs long with nothing spoken, so the silence does not feel dead.
STILL = {"es": ["Mmm… sigo con esto.", "Esto tiene varias vueltas… ya casi.", "Sigo acá, dame un toque más.",
                "Uf… un poquito más.", "Sigo, sigo…"],
         "en": ["Hmm… still on it.", "This one has a few moving parts… almost there.", "Still here, one more moment.",
                "Bear with me… nearly done."]}


class Speaker:
    """Coordinates what Connor says during a turn: short acks and progress lines never cut each other,
    and the final reply waits for them to finish."""

    def __init__(self):
        self.proc = None

    def busy(self):
        return self.proc is not None and self.proc.poll() is None

    def aside(self, text):
        """Say something short unless Connor is already talking."""
        if not self.busy():
            self.proc = speak(text)

    def ack(self, lang):
        self.aside(_pick(ACKS, lang))

    def still(self, lang):
        self.aside(_pick(STILL, lang))

    def reply(self, text, wait=False):
        """Say the final reply once the current aside is over. Returns the Playback."""
        if not text:
            return None
        if self.busy():
            self.proc.wait()
        self.proc = speak(text, wait=wait)
        return self.proc


_last = {}


def _pick(phrases, lang):
    """A random phrase, never the same one twice in a row."""
    import random
    options = phrases.get(lang, phrases["en"])
    choice = random.choice([o for o in options if o != _last.get(id(phrases))] or options)
    _last[id(phrases)] = choice
    return choice
