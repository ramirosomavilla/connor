"""Keep the computer awake (no sleep, no screen lock) while Connor runs. CONNOR_ALLOW_SLEEP=1 turns it off."""
import os
import shutil
import subprocess
import sys


def keep_awake():
    """Start a helper that holds the machine awake until this process exits. Returns it, or None."""
    if os.environ.get("CONNOR_ALLOW_SLEEP") == "1":
        return None
    pid = str(os.getpid())
    quiet = dict(stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    if sys.platform == "darwin" and shutil.which("caffeinate"):
        # -d display (so the screen does not lock), -i idle sleep, -m disk, -s system sleep on AC;
        # -w ends it when Connor exits, even if Connor crashes.
        return subprocess.Popen(["caffeinate", "-dims", "-w", pid], **quiet)
    if shutil.which("systemd-inhibit"):
        return subprocess.Popen(["systemd-inhibit", "--what=idle:sleep", "--who=connor", "--why=listening",
                                 "sh", "-c", f"while kill -0 {pid} 2>/dev/null; do sleep 5; done"], **quiet)
    return None
