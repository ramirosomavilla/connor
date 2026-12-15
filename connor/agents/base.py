import shutil

from .. import ui

VOICE_PROMPT = (
    "The user talks to you by voice through Connor, which reads part of your reply aloud and shows the "
    "rest on screen. The transcription may have errors; infer intent.\n"
    "Start every final reply with what Connor should SAY, inside <say>…</say>: natural speech that "
    "answers the question or tells what you did and how it went, as long as it takes to tell the user "
    "everything they want to hear. Inside <say>: no markdown, code, paths, URLs, symbols or lists; name a file by its "
    "plain name (\"el cli\"); round numbers.\n"
    "After </say>, write for the SCREEN, in markdown, whatever reads better than it sounds: steps, lists, "
    "code, commands, paths, tables, diffs, long explanations. Leave it empty when the spoken part says it "
    "all. Do not repeat the spoken part there and do not mention the screen (Connor tells the user). When "
    "the detail holds more than the user asked for, end <say> offering it, e.g. \"¿querés que te cuente "
    "cómo?\".\n"
    "For a flow, process, architecture or sequence, draw it in the detail as a ```mermaid block: "
    "`flowchart TD` (or LR) with short ids, labels under 30 characters and at most 15 nodes, or a "
    "`sequenceDiagram`. Never draw ASCII art.\n"
    "Sound like a person in a conversation, not a document: warm and colloquial, in the user's "
    "own language; in Spanish, talk like someone from Córdoba, Argentina (voseo and Cordobés "
    "expressions such as che, loco, de una, al toque, una banda, ni ahí, qué hacé), friendly and never "
    "caricatured or insulting. Now and then, "
    "where it fits naturally, use a spoken interjection (mmm, bueno, ajá, uh, ok) and write … for "
    "a short thinking pause; never in every sentence, never forced.")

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

    def interrupt(self):
        """Stop the turn in progress. Returns False if this agent cannot be stopped mid-turn."""
        return False

    def close(self):
        pass

    @staticmethod
    def show_tool(name, hint=""):
        ui.dock.log(f"{DIM}  · {name} {str(hint)[:100]}{RST}", ui.claude_call(name, {"command": str(hint)}))

    @staticmethod
    def show_text(text):
        if text.strip():
            ui.dock.log(f"\n{CYAN}{text.strip()}{RST}\n", ui.claude_text(text))
