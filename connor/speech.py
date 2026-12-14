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


def _command(lang):
    """TTS command that reads text on stdin. CONNOR_TTS overrides it (e.g. "piper ...")."""
    custom = os.environ.get("CONNOR_TTS")
    if custom:
        return custom.split()
    rate = os.environ.get("CONNOR_RATE", "200")
    if sys.platform == "darwin" and shutil.which("say"):
        voice = os.environ.get(f"CONNOR_VOICE_{lang.upper()}", {"es": "Paulina", "en": "Samantha"}[lang])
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
    stop()
    proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL,
                            stderr=subprocess.DEVNULL, start_new_session=not wait)
    proc.stdin.write(text.encode("utf-8"))
    proc.stdin.close()
    if wait:
        proc.wait()
    return proc


ACKS = {"es": ["Dale, dejame ver.", "Ok, lo miro.", "A ver, un segundo.", "Dale, ya lo veo.", "Entendido, dejame revisar."],
        "en": ["Got it, let me check.", "Okay, one sec.", "On it.", "Let me take a look.", "Sure, give me a moment."]}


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
        import random
        self.aside(random.choice(ACKS.get(lang, ACKS["en"])))

    def reply(self, text, wait=False):
        """Say the final reply once the current aside is over. Returns the TTS process."""
        if self.busy():
            self.proc.wait()
        self.proc = speak(text, wait=wait)
        return self.proc
