import json
import subprocess

from .base import VOICE_PROMPT, Agent


class GeminiAgent(Agent):
    """Gemini CLI: one headless `gemini -p` per turn; later turns resume the latest session in this folder."""

    binary = "gemini"

    def __init__(self, **kw):
        super().__init__(**kw)
        self.turns = 0

    def ask(self, text):
        first = self.turns == 0 and not self.cont and not self.session
        cmd = ["gemini", "-o", "json", "-p", f"{VOICE_PROMPT}\n\n{text}" if first else text]
        if not first:
            cmd += ["--resume", self.session or "latest"]
        if self.yolo:
            cmd += ["--approval-mode", "yolo"]
        res = subprocess.run(cmd, capture_output=True, text=True, stdin=subprocess.DEVNULL)
        if res.returncode:
            raise RuntimeError(f"gemini failed: {res.stderr.strip()[-500:]}")
        out = res.stdout
        self.turns += 1
        try:
            reply = json.loads(out).get("response", "")
        except ValueError:
            reply = out
        self.show_text(reply)
        return reply
