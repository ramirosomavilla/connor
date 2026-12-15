"""First-run setup: check the tools Connor needs, download the speech-to-text models and fetch its face."""
import os
import shutil
import subprocess
import sys
import urllib.request

from . import listen, mascot

MODEL_URL = "https://huggingface.co/ggerganov/whisper.cpp/resolve/main/" + os.path.basename(listen.DEFAULT_MODEL)
APP_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
INSTALL_URL = "https://raw.githubusercontent.com/ramirosomavilla/connor/main/install.sh"


def missing_tools():
    return [t for t in ("rec", "whisper-cli") if not shutil.which(t)]


def download_model():
    if os.path.exists(listen.MODEL):
        return True
    if listen.MODEL != listen.DEFAULT_MODEL:
        print(f"connor: CONNOR_MODEL points to a missing file: {listen.MODEL}", file=sys.stderr)
        return False
    os.makedirs(os.path.dirname(listen.MODEL), exist_ok=True)
    tmp = listen.MODEL + ".part"
    print(f"connor: downloading the speech-to-text model (~550 MB, once) to {listen.MODEL}")

    shown = [-1]

    def progress(blocks, size, total):
        pct = min(100, blocks * size * 100 // total) if total > 0 else -1
        if pct != shown[0]:
            shown[0] = pct
            print(f"\r  {pct}%", end="", flush=True)

    try:
        urllib.request.urlretrieve(MODEL_URL, tmp, progress)
    except Exception as e:  # network errors, interrupted download
        print(f"\nconnor: model download failed: {e}", file=sys.stderr)
        return False
    print()
    os.replace(tmp, listen.MODEL)
    return True


VAD_URL = "https://huggingface.co/ggml-org/whisper-vad/resolve/main/" + os.path.basename(listen.VAD_MODEL)
WAKE_URL = "https://huggingface.co/ggerganov/whisper.cpp/resolve/main/" + os.path.basename(listen.WAKE_MODEL)


def download_optional(url, path, what):
    """A model Connor can run without (it falls back to the large one, or to no voice detector)."""
    if os.path.exists(path):
        return
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        urllib.request.urlretrieve(url, path + ".part")
        os.replace(path + ".part", path)
    except Exception as e:
        print(f"connor: {what} download failed ({e}); continuing without it", file=sys.stderr)


def ensure_ready():
    """Exit with an install hint unless the tools and the model are present; fetch what is optional."""
    missing = missing_tools()
    if missing:
        sys.exit(f"connor: missing {', '.join(missing)}. Install everything with:\n"
                 f"  curl -fsSL {INSTALL_URL} | sh")
    if not download_model():
        sys.exit(1)
    # Without the voice detector whisper may invent text from noise.
    download_optional(VAD_URL, listen.VAD_MODEL, "voice-detector")
    if not os.path.exists(listen.WAKE_MODEL):
        print("connor: downloading the small model that listens for its name (~190 MB, once)")
        download_optional(WAKE_URL, listen.WAKE_MODEL, "small model")
    mascot.ensure()             # with CONNOR_MASCOT=github, the avatar face: fetched once (~1 s) and cached


def setup():
    ensure_ready()
    print("connor: ready")


def update():
    if not os.path.isdir(os.path.join(APP_DIR, ".git")):
        sys.exit(f"connor: {APP_DIR} is not a git checkout; reinstall with:\n  curl -fsSL {INSTALL_URL} | sh")
    subprocess.run(["git", "-C", APP_DIR, "pull", "--ff-only"], check=True)
