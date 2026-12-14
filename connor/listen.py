"""Speech-to-text: keep the mic open, cut phrases with a small voice detector, transcribe them locally.

The mic stream never stops between phrases, so nothing said while a phrase is being transcribed is
lost. Each phrase keeps PRE_ROLL seconds of audio from before the voice was detected (the first
syllable is quieter than the threshold) and TAIL seconds after it fades (soft word endings).
The threshold follows the room's noise floor.

Transcription goes to two whisper-server processes, each started the first time it is needed (the
phrase one as soon as a phrase starts, so its model loads while the user is still talking): one with
the large model for phrases, one with a small model for the name windows. stop_servers() kills them
(on exit, and when this Connor loses the mic); whisper-cli is the fallback when whisper-server is
not installed.
"""
import array
import collections
import http.client
import io
import json
import math
import os
import re
import shutil
import socket
import subprocess
import tempfile
import threading
import time
import uuid
import wave

RATE = 16000
FRAME_MS = 30
FRAME_BYTES = RATE * FRAME_MS // 1000 * 2          # 16-bit mono

SILENCE_SECS = float(os.environ.get("CONNOR_SILENCE", "1.5"))   # pause that ends a phrase
PRE_ROLL = 0.6
TAIL = 0.5
MIN_SPEECH = 0.4                                    # shorter blips (clicks, a cough) are ignored
MAX_PHRASE = 120
RATIO = float(os.environ.get("CONNOR_SENSITIVITY_RATIO", "3"))   # voice = this many times the noise floor
LANG = os.environ.get("CONNOR_LANG", "auto")
DEFAULT_MODEL = os.path.expanduser("~/.local/share/connor/models/ggml-large-v3-turbo-q5_0.bin")
MODEL = os.environ.get("CONNOR_MODEL", DEFAULT_MODEL)
# Silero voice detector for whisper.cpp: without it whisper invents whole sentences from noise
# ("Thank you.", "Allah'a emanet olun").
VAD_MODEL = os.path.join(os.path.dirname(DEFAULT_MODEL), "ggml-silero-v5.1.2.bin")
# Small model for the name windows and barge-in checks (~190 MB): fast enough to run every second.
WAKE_MODEL = os.path.join(os.path.dirname(DEFAULT_MODEL), "ggml-small-q5_1.bin")
LANGS = ("es", "en")      # the languages the user speaks; anything else whisper detects is a misheard guess


def _level(value):
    """'1%' or '0.01' -> amplitude on the 16-bit scale."""
    value = value.strip()
    frac = float(value[:-1]) / 100 if value.endswith("%") else float(value)
    return frac * 32768


MIN_LEVEL = _level(os.environ.get("CONNOR_THRESHOLD", "1%"))     # never treat quieter sound as voice

# Hesitations the user says before getting to the point ("eh… mmm, revisá esto").
FILLERS = re.compile(r"^(?:\s*(?:e+h+|e+m+|m+h*|a+h+|u+h*m+|hmm+|este(?=,)|o sea(?=,))\b[\s,.…]*)+", re.I)

# Whisper hallucinates these on silence or noise.
JUNK = re.compile(r"^\W*(\[.*\]|\(.*\)|gracias\.?|thank you\.?|thanks for watching.*|subt[ií]tulos.*|amara.*|suscr[ií]bete.*|"
                  r"you\.?|\.+|allah.*emanet.*)\W*$", re.I)


def _frames(secs):
    return max(1, int(secs * 1000 / FRAME_MS))


def open_mic():
    """Raw 16 kHz mono PCM from the default input, until the process is killed."""
    return subprocess.Popen(["rec", "-q", "-V1", "-t", "raw", "-r", str(RATE), "-c", "1", "-b", "16",
                             "-e", "signed-integer", "-"],
                            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, bufsize=0)


def read_frames(stream):
    """Yield FRAME_BYTES chunks from a byte stream until it ends."""
    buf = b""
    while True:
        chunk = stream.read(FRAME_BYTES * 4)
        if not chunk:
            return
        buf += chunk
        while len(buf) >= FRAME_BYTES:
            yield buf[:FRAME_BYTES]
            buf = buf[FRAME_BYTES:]


def rms(frame):
    samples = array.array("h")
    samples.frombytes(frame)
    return math.sqrt(sum(s * s for s in samples) / len(samples)) if samples else 0.0


class Segmenter:
    """Feed 30 ms frames; get back a phrase's PCM when it ends. `phrase` is not None while one is
    being recorded; `level` is the last frame's loudness as a multiple of the voice threshold."""

    def __init__(self, silence=None, min_speech=MIN_SPEECH):
        self.silence = SILENCE_SECS if silence is None else silence
        self.min_speech = min_speech
        self.floor = None
        self.level = 0.0
        self.reset()

    def reset(self):
        self.pre = collections.deque(maxlen=_frames(PRE_ROLL))
        self.phrase = None
        self.loud = self.quiet = self.voiced = 0

    def threshold(self):
        return max((self.floor or 0) * RATIO, MIN_LEVEL)

    def feed(self, frame):
        level = rms(frame)
        if self.floor is None:
            self.floor = MIN_LEVEL / RATIO      # assume a quiet room until quiet frames say otherwise
        thr = self.threshold()
        self.level = level / thr
        if self.phrase is None:
            self.pre.append(frame)
            if level > thr:
                self.loud += 1
            else:
                self.loud = 0
                self.floor = 0.97 * self.floor + 0.03 * level      # learn the room while it is quiet
            if self.loud >= 3:                                     # ~90 ms of voice starts a phrase
                self.phrase = list(self.pre)
                self.voiced, self.quiet = self.loud, 0
            return None
        self.phrase.append(frame)
        if level > thr * 0.6:                                      # lower bar to stay in: soft endings
            self.quiet = 0
            self.voiced += 1
        else:
            self.quiet += 1
        if self.quiet < _frames(self.silence) and len(self.phrase) < _frames(MAX_PHRASE):
            return None
        keep = len(self.phrase) - self.quiet + _frames(TAIL)
        pcm, voiced = b"".join(self.phrase[:keep]), self.voiced
        self.reset()
        return pcm if voiced >= _frames(self.min_speech) else b""


def write_wav(path, pcm):
    with wave.open(path, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(RATE)
        w.writeframes(pcm)


fallback_lang = "es"      # language of the conversation so far; cli keeps it updated
FOREIGN_SCRIPT = re.compile(r"[\u0370-\u03ff\u0400-\u04ff\u0590-\u06ff\u0900-\u0dff\u3040-\u30ff\u3400-\u9fff\uac00-\ud7af]")
DETECTED = re.compile(r"auto-detected language: (\w+)")


LANG_CODES = {"spanish": "es", "english": "en"}     # whisper-server reports detected languages by name


class _UnixHTTP(http.client.HTTPConnection):
    """HTTP over the whisper-server's unix socket (no TCP port to clash with or expose)."""

    def __init__(self, path, timeout):
        super().__init__("localhost", timeout=timeout)
        self.path = path

    def connect(self):
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.sock.settimeout(self.timeout)
        self.sock.connect(self.path)


class Server:
    """A whisper-server kept running with its model loaded, so a transcription does not pay the model
    load each time (a 2 s window: ~1.2 s with whisper-cli, ~0.5 s here with large-turbo, ~0.13 s with
    small). It dies with Connor, even if Connor is killed."""

    def __init__(self, model, lang="auto"):
        self.sock = os.path.join(tempfile.mkdtemp(prefix="connor-whisper-"), "w.sock")
        self.lock = threading.Lock()          # the server runs one inference at a time anyway
        cmd = ["whisper-server", "-m", model, "-l", lang, "-nt", "-sns", "-nlp", "--host", self.sock]
        if os.path.exists(VAD_MODEL):
            cmd += ["--vad", "-vm", VAD_MODEL]
        self.closed = False                   # killed on purpose: no whisper-cli fallback either
        self.proc = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                     stderr=subprocess.DEVNULL)
        subprocess.Popen(["sh", "-c", f"while kill -0 {os.getpid()} 2>/dev/null && kill -0 {self.proc.pid} "
                                      f"2>/dev/null; do sleep 2; done; kill {self.proc.pid} 2>/dev/null"],
                         stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    def transcribe(self, wav, lang):
        """(text, detected language code or None), or None if the server is not usable."""
        fields = {"response_format": "verbose_json", "language": lang}
        boundary = uuid.uuid4().hex
        body = b"".join(f'--{boundary}\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n'.encode()
                        for k, v in fields.items())
        body += (f'--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="a.wav"\r\n'
                 f"Content-Type: audio/wav\r\n\r\n").encode() + wav + f"\r\n--{boundary}--\r\n".encode()
        deadline = time.time() + 20                  # the model may still be loading
        with self.lock:
            while True:
                if self.proc.poll() is not None:
                    return None
                try:
                    conn = _UnixHTTP(self.sock, timeout=60)
                    conn.request("POST", "/inference", body,
                                 {"Content-Type": f"multipart/form-data; boundary={boundary}"})
                    resp = conn.getresponse()
                    out = json.loads(resp.read() or b"{}")
                    conn.close()
                    break
                except (FileNotFoundError, ConnectionRefusedError):
                    if time.time() > deadline:
                        return None
                    time.sleep(0.1)
                except (OSError, ValueError, http.client.HTTPException):
                    return None
        if resp.status != 200:
            return None
        detected = out.get("detected_language") or out.get("language")
        return " ".join(out.get("text", "").split()), LANG_CODES.get(detected, detected)

    def close(self):
        self.closed = True
        if self.proc.poll() is None:
            self.proc.kill()
            try:
                self.proc.wait(timeout=2)
            except subprocess.TimeoutExpired:
                pass
        shutil.rmtree(os.path.dirname(self.sock), ignore_errors=True)


_servers = {}
_servers_lock = threading.Lock()
_enabled = False          # start_servers() was called: servers may be started when first needed


def start_servers():
    """Allow the whisper servers to start, each the first time it is needed (server()): the phrase one
    (MODEL) and the name-window one (the small, fast WAKE_MODEL, in Spanish). No prompt: prompted with
    "Connor", whisper drops the name whenever words follow it ("Connor, pará" -> "Para"), which hides
    exactly the commands meant for Connor. Without whisper-server, every call falls back to whisper-cli."""
    global _enabled
    _enabled = bool(shutil.which("whisper-server"))


def server(name):
    """The running server for "phrase" or "wake", started now if it is not running; None when there is
    no whisper-server (or no small model, for "wake")."""
    if not _enabled:
        return None
    with _servers_lock:
        srv = _servers.get(name)
        if srv is not None and not srv.closed and srv.proc.poll() is None:
            return srv
        if name == "wake" and not os.path.exists(WAKE_MODEL):
            return None
        _servers[name] = srv = Server(WAKE_MODEL, "es") if name == "wake" else Server(MODEL)
        return srv


def warm(name):
    """Start a server ahead of its first transcription (its model takes a moment to load)."""
    if _enabled and name not in _servers:
        threading.Thread(target=server, args=(name,), daemon=True).start()


def running_servers():
    """Names of the whisper servers alive now."""
    return [n for n, s in list(_servers.items()) if not s.closed and s.proc.poll() is None]


def stop_servers():
    """Kill the whisper servers (they start again when next needed). A transcription in flight gets
    nothing back instead of falling back to whisper-cli."""
    with _servers_lock:
        for srv in _servers.values():
            srv.close()
        _servers.clear()


def _whisper_cli(path, lang):
    """(text, detected language or None)."""
    cmd = ["whisper-cli", "-m", MODEL, "-l", lang, "-nt", "-sns", "-f", path]    # logs (with the detected
                                                                                  # language) go to stderr
    if os.path.exists(VAD_MODEL):
        cmd += ["--vad", "-vm", VAD_MODEL]
    run = subprocess.run(cmd, capture_output=True, text=True)
    text = " ".join(line.strip() for line in run.stdout.splitlines() if line.strip())
    m = DETECTED.search(run.stderr)
    return text, m.group(1) if m else None


def _whisper(pcm, lang, name):
    got = None
    srv = server(name)
    if srv is not None:
        buf = io.BytesIO()
        write_wav(buf, pcm)
        got = srv.transcribe(buf.getvalue(), lang)
        if got is None and srv.closed:        # stopped on purpose (exit, mic taken away)
            return "", None
    if got is not None:
        return got
    fd, path = tempfile.mkstemp(prefix="connor-", suffix=".wav")
    os.close(fd)
    try:
        write_wav(path, pcm)
        return _whisper_cli(path, lang)
    finally:
        os.remove(path)


def transcribe(pcm):
    """Text of a phrase (16 kHz PCM), with the large model."""
    text, detected = _whisper(pcm, LANG, "phrase")
    # Short phrases fool the language guess ("siempre" came back as "Сембре", noise as Turkish):
    # anything but Spanish or English is transcribed again in the conversation's language.
    if LANG == "auto" and text and ((detected and detected not in LANGS) or FOREIGN_SCRIPT.search(text)):
        text, _ = _whisper(pcm, fallback_lang, "phrase")
    return _clean(text)


def transcribe_wake(pcm):
    """Fast transcription of a short window or interruption, listening for Connor's name (unprompted: see
    start_servers())."""
    name = "wake" if not _enabled or os.path.exists(WAKE_MODEL) else "phrase"
    text, _ = _whisper(pcm, "es", name)
    return _clean(text)


def _clean(text):
    text = FILLERS.sub("", text).strip()
    return "" if not text or JUNK.match(text) else text[0].upper() + text[1:]
