import json
import subprocess

from .base import VOICE_PROMPT, Agent


class CodexAgent(Agent):
    """OpenAI Codex CLI: one `codex exec --json` per turn, chained with `codex exec resume <thread>`.

    An agent message followed by anything else is narration, printed when that next item arrives; the
    last one is the reply, returned for Connor to show and say."""

    binary = "codex"

    def ask(self, text):
        prompt = text if self.session else f"{VOICE_PROMPT}\n\n{text}"
        cmd = ["codex", "exec"]
        if self.session:
            cmd += ["resume", self.session]
        elif self.cont:
            cmd += ["resume", "--last"]
        cmd += ["--json", "--skip-git-repo-check"]
        if self.yolo:
            cmd.append("--dangerously-bypass-approvals-and-sandbox")
        cmd.append(prompt)

        reply = ""
        p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stdin=subprocess.DEVNULL, text=True)
        for line in p.stdout:
            try:
                ev = json.loads(line)
            except ValueError:
                continue
            if ev.get("type") == "thread.started":
                self.session = ev.get("thread_id") or self.session
            item = ev.get("item") or {}
            if ev.get("type") == "item.completed":
                if item.get("type") == "agent_message":
                    self.show_text(reply)
                    reply = item.get("text", "")
                elif item.get("type") == "command_execution":
                    self.show_text(reply)
                    reply = ""
                    self.show_tool("shell", item.get("command", ""))
        p.wait()
        return reply

    def resume_hint(self):
        return self.session and f"codex resume {self.session}"
