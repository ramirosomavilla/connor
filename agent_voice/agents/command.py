import shlex
import subprocess

from .base import Agent


class CommandAgent(Agent):
    """Any CLI: AGENT_VOICE_COMMAND gets each phrase on stdin and prints the reply. Stateless."""

    def __init__(self, command, **kw):
        super().__init__(**kw)
        self.cmd = shlex.split(command)

    def ask(self, text):
        reply = subprocess.run(self.cmd, input=text, capture_output=True, text=True).stdout
        self.show_text(reply)
        return reply
