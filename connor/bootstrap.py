"""First-run setup: check the tools Connor needs and download the speech-to-text model."""
import os
import shutil
import subprocess
import sys
import urllib.request

from . import listen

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


def download_vad():
    """The small voice-detector model (~1 MB). Optional: without it whisper may invent text from noise."""
    if os.path.exists(listen.VAD_MODEL):
        return
    try:
        os.makedirs(os.path.dirname(listen.VAD_MODEL), exist_ok=True)
        urllib.request.urlretrieve(VAD_URL, listen.VAD_MODEL + ".part")
        os.replace(listen.VAD_MODEL + ".part", listen.VAD_MODEL)
    except Exception as e:
        print(f"connor: voice-detector download failed ({e}); continuing without it", file=sys.stderr)


def ensure_ready():
    """Exit with an install hint unless the tools and the model are present."""
    missing = missing_tools()
    if missing:
        sys.exit(f"connor: missing {', '.join(missing)}. Install everything with:\n"
                 f"  curl -fsSL {INSTALL_URL} | sh")
    if not download_model():
        sys.exit(1)
    download_vad()


def setup():
    ensure_ready()
    print("connor: ready")


def update():
    if not os.path.isdir(os.path.join(APP_DIR, ".git")):
        sys.exit(f"connor: {APP_DIR} is not a git checkout; reinstall with:\n  curl -fsSL {INSTALL_URL} | sh")
    subprocess.run(["git", "-C", APP_DIR, "pull", "--ff-only"], check=True)
