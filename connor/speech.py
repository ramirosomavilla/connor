"""Text-to-speech: turn an agent's markdown reply into speakable prose and read it aloud."""
import os
import re
import shutil
import subprocess
import sys

ES = {"que", "el", "la", "los", "las", "de", "en", "es", "un", "una", "para", "con", "por", "no", "lo", "se", "del", "y", "está", "hay"}
EN = {"the", "is", "are", "to", "of", "and", "in", "it", "that", "for", "with", "this", "you", "on", "be", "not", "a"}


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


def stop():
    for proc in ("say", "espeak-ng", "espeak"):
        subprocess.run(["pkill", "-x", proc], stderr=subprocess.DEVNULL)


speaking_text = ""        # what Connor is saying right now (lets the mic tell its own echo from the user)
_current = None


def is_talking():
    return _current is not None and _current.poll() is None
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


def _command(lang):
    """TTS command that reads text on stdin. CONNOR_TTS overrides it (e.g. "piper ...")."""
    custom = os.environ.get("CONNOR_TTS")
    if custom:
        return custom.split()
    rate = os.environ.get("CONNOR_RATE", "195")
    if sys.platform == "darwin" and shutil.which("say"):
        voice = os.environ.get(f"CONNOR_VOICE_{lang.upper()}") or _best_voice(lang)
        return ["say", "-v", voice, "-r", rate]
    for exe in ("espeak-ng", "espeak"):
        if shutil.which(exe):
            return [exe, "-v", lang, "-s", rate, "--stdin"]
    return None


def speak(text, wait=False):
    """Read text aloud. Returns the TTS process (None if nothing to say); waits for it if wait=True."""
    text = to_speakable(text or "")
    if not text:
        return None
    cmd = _command(language(text))
    if not cmd:
        print("connor: no TTS engine found (install espeak-ng or set CONNOR_TTS)", file=sys.stderr)
        return None
    global speaking_text
    speaking_text = text
    if cmd[0] == "say":                                   # "…" becomes a real pause, like a person
        text = re.sub(r"\s*(…|\.\.\.)\s*", " [[slnc 350]] ", text)
    stop()
    global _current
    proc = _current = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL,
                            stderr=subprocess.DEVNULL, start_new_session=not wait)
    proc.stdin.write(text.encode("utf-8"))
    proc.stdin.close()
    if wait:
        proc.wait()
    return proc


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
        """Say the final reply once the current aside is over. Returns the TTS process."""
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
