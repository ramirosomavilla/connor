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
    """TTS command that reads text on stdin. AGENT_VOICE_TTS overrides it (e.g. "piper ...")."""
    custom = os.environ.get("AGENT_VOICE_TTS")
    if custom:
        return custom.split()
    rate = os.environ.get("AGENT_VOICE_RATE", "200")
    if sys.platform == "darwin" and shutil.which("say"):
        voice = os.environ.get(f"AGENT_VOICE_VOICE_{lang.upper()}", {"es": "Paulina", "en": "Samantha"}[lang])
        return ["say", "-v", voice, "-r", rate]
    for exe in ("espeak-ng", "espeak"):
        if shutil.which(exe):
            return [exe, "-v", lang, "-s", rate, "--stdin"]
    return None


def speak(text, wait=False):
    text = to_speakable(text or "")
    if not text:
        return
    cmd = _command(language(text))
    if not cmd:
        print("agent-voice: no TTS engine found (install espeak-ng or set AGENT_VOICE_TTS)", file=sys.stderr)
        return
    stop()
    proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL,
                            stderr=subprocess.DEVNULL, start_new_session=not wait)
    proc.stdin.write(text.encode("utf-8"))
    proc.stdin.close()
    if wait:
        proc.wait()
