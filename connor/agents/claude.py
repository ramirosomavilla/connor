import json
import os
import re
import subprocess
import threading
import uuid

from .. import sessions, ui
from ..reply import SAY_TAG
from .base import VOICE_PROMPT, Agent

APP_DIR = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
SESSIONS_CMD = "python3 -m connor sessions"
SWITCH = re.compile(r"^\s*CONNOR_RESUME[:\s]+([0-9a-f-]{36})\s*$", re.M | re.I)

PROMPT = VOICE_PROMPT + (
    " When a task takes several steps, write one short plain sentence (no <say>) before each group of "
    "tool calls saying what you are about to do (\"Let me look at the config.\"); it is read aloud as progress."
    " If the user asks to go back to, resume or switch to another Claude Code session (an earlier "
    f"conversation), find it by running `{SESSIONS_CMD} <topic keywords>`: it lists past sessions with "
    "id, date, folder, title, first and last prompt (run it with no keywords for the most recent ones; "
    "try other keywords if nothing fits). If two sessions are equally plausible, ask which one. When "
    "sure, answer with one short sentence naming it and put `CONNOR_RESUME <session-id>` alone on the "
    "last line: Connor then reopens that session.")

BRIEF = ("[Connor] The user just switched back to this session by voice. In a few spoken sentences, "
         "summarize where we left off and what was pending, then ask how to continue.")


class ClaudeAgent(Agent):
    """Claude Code: one persistent `claude -p` process speaking stream-json.

    Tool permission prompts arrive as stdio control requests and go to permission_handler.
    Text is only known to be narration once a tool call follows it; then it is printed and read aloud.
    The final reply is returned raw (with its <say> tag) for Connor to split, show and say.
    """

    binary = "claude"

    def __init__(self, cwd=None, **kw):
        super().__init__(**kw)
        self.cwd = cwd or os.getcwd()
        self._wlock = threading.Lock()      # interrupt() writes from another thread
        self.interrupted = False
        if self.session:
            self.session = sessions.resolve(self.session) or self.session
            self.cwd = sessions.cwd_of(self.session) or self.cwd
        self._start()

    def _start(self):
        cmd = ["claude", "-p", "--input-format", "stream-json", "--output-format", "stream-json",
               "--verbose", "--append-system-prompt", PROMPT,
               "--allowedTools", f"Bash({SESSIONS_CMD} *)"]
        cmd += ["--permission-mode", "bypassPermissions"] if self.yolo else ["--permission-prompt-tool", "stdio"]
        # A resumed session may not take the appended system prompt: the first turn repeats it.
        self._remind = bool(self.session or self.cont)
        if self.session:
            cmd += ["--resume", self.session]
        elif self.cont:
            cmd.append("--continue")
        else:
            self.session = str(uuid.uuid4())
            cmd += ["--session-id", self.session]
        env = dict(os.environ, CONNOR_SESSION_ID=self.session or "")
        env["PYTHONPATH"] = APP_DIR + (os.pathsep + env["PYTHONPATH"] if env.get("PYTHONPATH") else "")
        self.p = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, bufsize=1,
                                  cwd=self.cwd, env=env)

    def _send(self, obj):
        with self._wlock:
            self.p.stdin.write(json.dumps(obj) + "\n")
            self.p.stdin.flush()

    def interrupt(self):
        """Stop the running turn (like Esc in Claude Code); the session stays open."""
        self.interrupted = True
        self._send({"type": "control_request", "request_id": f"connor-stop-{uuid.uuid4().hex[:8]}",
                    "request": {"subtype": "interrupt"}})
        return True

    def _control(self, ev):
        req = ev.get("request") or {}
        rid = ev.get("request_id")
        if req.get("subtype") != "can_use_tool":
            self._send({"type": "control_response", "response": {
                "subtype": "error", "request_id": rid, "error": f"connor does not handle {req.get('subtype')}"}})
            return
        decision, note = self.permission_handler(req) if self.permission_handler else ("deny", None)
        if decision in ("allow", "always"):
            answer = {"behavior": "allow", "updatedInput": req.get("input") or {}}
            if decision == "always" and req.get("permission_suggestions"):
                answer["updatedPermissions"] = req["permission_suggestions"]
        else:
            answer = {"behavior": "deny", "message": note or "The user denied this action."}
        self._send({"type": "control_response",
                    "response": {"subtype": "success", "request_id": rid, "response": answer}})

    def ask(self, text):
        self.interrupted = False
        if self._remind:
            text, self._remind = f"{text}\n\n[Connor] {PROMPT}", False
        self._send({"type": "user", "message": {"role": "user", "content": text}})
        turn = ui.Turn(self.cwd)
        pending = ""            # text not yet followed by a tool call: narration, or the final reply
        try:
            for line in self.p.stdout:
                try:
                    ev = json.loads(line)
                except ValueError:
                    continue
                self.session = ev.get("session_id") or self.session
                kind = ev.get("type")
                if kind == "control_request":
                    self._control(ev)
                elif kind == "assistant":
                    for block in ev["message"].get("content", []):
                        if block.get("type") == "text":
                            pending = f"{pending}\n\n{block['text']}".strip()
                        elif block.get("type") == "tool_use":
                            note = SAY_TAG.sub("", SWITCH.sub("", pending)).strip()
                            turn.text(note, raw=pending)
                            if note and self.on_narration:
                                self.on_narration(note)
                            pending = ""
                            turn.tool_start(block.get("id"), block["name"], block.get("input"))
                elif kind == "user":
                    content = (ev.get("message") or {}).get("content")
                    for block in content if isinstance(content, list) else []:
                        if isinstance(block, dict) and block.get("type") == "tool_result":
                            turn.tool_end(block.get("tool_use_id"), not block.get("is_error"), block.get("content"))
                elif kind == "result":
                    if self.interrupted:
                        turn.stopped = True
                        cut = SAY_TAG.sub("", SWITCH.sub("", pending)).strip()
                        if cut or pending:
                            ui.dock.log(f"{ui.DIM}{cut}{ui.RST}" if cut else None,
                                        ui.claude_text(pending) if pending else None)
                        return ""
                    reply = ev.get("result") or pending
                    m = SWITCH.search(reply)
                    if m:
                        self.switch_to = m.group(1)
                    return SWITCH.sub("", reply).strip()
            raise RuntimeError("claude exited")
        finally:
            turn.end()

    def switch(self, session_id):
        """Reopen another session (in the folder it ran in) and return its spoken recap."""
        self.close()
        self.switch_to = None
        self.session, self.cont = session_id, False
        self.cwd = sessions.cwd_of(session_id) or self.cwd
        self._start()
        return self.ask(BRIEF)

    def resume_hint(self):
        if not self.session:
            return None
        here = os.path.realpath(os.getcwd()) == os.path.realpath(self.cwd)
        return f"claude --resume {self.session}" if here else f"cd {self.cwd} && claude --resume {self.session}"

    def close(self):
        try:
            self.p.stdin.close()
            self.p.wait(timeout=10)
        except Exception:
            self.p.kill()
