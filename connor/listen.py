"""Speech-to-text: keep the mic open, cut phrases with a small voice detector, transcribe them locally.

The mic stream never stops between phrases, so nothing said while a phrase is being transcribed is
lost. Each phrase keeps PRE_ROLL seconds of audio from before the voice was detected (the first
syllable is quieter than the threshold) and TAIL seconds after it fades (soft word endings).
The threshold follows the room's noise floor.
"""
import array
import collections
import math
import os
import re
import subprocess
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
JUNK = re.compile(r"^\W*(\[.*\]|\(.*\)|gracias\.?|thank you\.?|thanks for watching.*|subt[ií]tulos.*|amara.*|"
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
    """Feed 30 ms frames; get back a phrase's PCM when it ends. on_start() fires when voice begins."""

    def __init__(self, on_start=None, silence=None):
        self.on_start = on_start
        self.silence = SILENCE_SECS if silence is None else silence
        self.floor = None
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
                if self.on_start:
                    self.on_start()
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
        return pcm if voiced >= _frames(MIN_SPEECH) else b""


def write_wav(path, pcm):
    with wave.open(path, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(RATE)
        w.writeframes(pcm)


fallback_lang = "es"      # language of the conversation so far; cli keeps it updated
FOREIGN_SCRIPT = re.compile(r"[\u0370-\u03ff\u0400-\u04ff\u0590-\u06ff\u0900-\u0dff\u3040-\u30ff\u3400-\u9fff\uac00-\ud7af]")
DETECTED = re.compile(r"auto-detected language: (\w+)")


def _whisper(path, lang, prompt):
    """(text, detected language or None)."""
    cmd = ["whisper-cli", "-m", MODEL, "-l", lang, "-nt", "-sns", "-f", path]    # logs (with the detected
                                                                                  # language) go to stderr
    if os.path.exists(VAD_MODEL):
        cmd += ["--vad", "-vm", VAD_MODEL]
    if prompt:
        cmd += ["--prompt", prompt]
    run = subprocess.run(cmd, capture_output=True, text=True)
    text = " ".join(line.strip() for line in run.stdout.splitlines() if line.strip())
    m = DETECTED.search(run.stderr)
    return text, m.group(1) if m else None


def transcribe(path, prompt=None):
    text, detected = _whisper(path, LANG, prompt)
    # Short phrases fool the language guess ("siempre" came back as "Сембре", noise as Turkish):
    # anything but Spanish or English is transcribed again in the conversation's language.
    if LANG == "auto" and text and ((detected and detected not in LANGS) or FOREIGN_SCRIPT.search(text)):
        text, _ = _whisper(path, fallback_lang, prompt)
    text = FILLERS.sub("", text).strip()
    return "" if not text or JUNK.match(text) else text[0].upper() + text[1:]
