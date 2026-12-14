"""Speech-to-text: record one phrase from the mic (sox) and transcribe it locally (whisper.cpp)."""
import os
import re
import subprocess

SILENCE_SECS = os.environ.get("CONNOR_SILENCE", "1.5")   # pause that ends a phrase
THRESHOLD = os.environ.get("CONNOR_THRESHOLD", "3%")     # mic level that counts as voice
LANG = os.environ.get("CONNOR_LANG", "auto")
DEFAULT_MODEL = os.path.expanduser("~/.local/share/connor/models/ggml-large-v3-turbo-q5_0.bin")
MODEL = os.environ.get("CONNOR_MODEL", DEFAULT_MODEL)

# Whisper hallucinates these on silence or noise.
JUNK = re.compile(r"^\W*(\[.*\]|\(.*\)|gracias\.?|thank you\.?|subt[ií]tulos.*|amara.*|you\.?|\.+)\W*$", re.I)


def start_recording(path):
    """Record one phrase: starts on voice, exits after SILENCE_SECS of silence. Returns the process."""
    return subprocess.Popen(["rec", "-q", "-V1", "-c", "1", "-r", "16000", "-b", "16", path,
                             "silence", "1", "0.15", THRESHOLD, "1", SILENCE_SECS, THRESHOLD],
                            stdin=subprocess.DEVNULL)


def transcribe(path):
    out = subprocess.run(["whisper-cli", "-m", MODEL, "-l", LANG, "-nt", "-np", "-f", path],
                         capture_output=True, text=True).stdout
    text = " ".join(line.strip() for line in out.splitlines() if line.strip())
    return "" if JUNK.match(text) else text
