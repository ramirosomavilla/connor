import shutil

from .. import ui

VOICE_PROMPT = ("The user is talking to you by voice and your replies are read aloud. "
                "Answer in short spoken prose: no tables, no long lists, no code blocks unless asked. "
                "Mention file paths only when needed. The transcription may have errors; infer intent.")

DIM, CYAN, RST = "\033[2m", "\033[36m", "\033[0m"


class Agent:
    """One conversation with a coding agent. Subclasses keep the session across ask() calls."""

    binary = None
    # Called with a tool-permission request; returns ("allow" | "always" | "deny", note).
    # Agents that can ask the user mid-turn (Claude) use it; the others rely on their own approval flags.
    permission_handler = None
    switch_to = None    # session id the agent asked Connor to switch to (Claude only)
    on_narration = None  # called with the short sentences an agent writes between steps (Claude only)

    def __init__(self, resume=None, cont=False, yolo=False):
        self.session = resume
        self.cont = cont
        self.yolo = yolo

    @classmethod
    def available(cls):
        return cls.binary is None or shutil.which(cls.binary) is not None

    def ask(self, text):
        """Send one user turn; return the agent's final reply text."""
        raise NotImplementedError

    def resume_hint(self):
        return None

    def switch(self, session_id):
        raise NotImplementedError

    def close(self):
        pass

    @staticmethod
    def show_tool(name, hint=""):
        ui.status.print(f"{DIM}  · {name} {str(hint)[:100]}{RST}")

    @staticmethod
    def show_text(text):
        if text.strip():
            ui.status.print(f"\n{CYAN}{text.strip()}{RST}\n")
