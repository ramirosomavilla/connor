import json
import subprocess

from .base import VOICE_PROMPT, Agent


class ClaudeAgent(Agent):
    """Claude Code: one persistent `claude -p` process speaking stream-json."""

    binary = "claude"

    def __init__(self, **kw):
        super().__init__(**kw)
        cmd = ["claude", "-p", "--input-format", "stream-json", "--output-format", "stream-json",
               "--verbose", "--append-system-prompt", VOICE_PROMPT]
        if self.yolo:
            cmd += ["--permission-mode", "bypassPermissions"]
        if self.cont:
            cmd.append("--continue")
        if self.session:
            cmd += ["--resume", self.session]
        self.p = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, bufsize=1)

    def ask(self, text):
        msg = {"type": "user", "message": {"role": "user", "content": text}}
        self.p.stdin.write(json.dumps(msg) + "\n")
        self.p.stdin.flush()
        for line in self.p.stdout:
            try:
                ev = json.loads(line)
            except ValueError:
                continue
            self.session = ev.get("session_id") or self.session
            if ev.get("type") == "assistant":
                for block in ev["message"].get("content", []):
                    if block.get("type") == "tool_use":
                        inp = block.get("input", {})
                        self.show_tool(block["name"], inp.get("command") or inp.get("file_path")
                                       or inp.get("pattern") or inp.get("description") or "")
                    elif block.get("type") == "text":
                        self.show_text(block["text"])
            elif ev.get("type") == "result":
                return ev.get("result") or ""
        raise RuntimeError("claude exited")

    def resume_hint(self):
        return self.session and f"claude --resume {self.session}"

    def close(self):
        try:
            self.p.stdin.close()
            self.p.wait(timeout=10)
        except Exception:
            self.p.kill()
