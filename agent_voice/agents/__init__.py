from .claude import ClaudeAgent
from .codex import CodexAgent
from .command import CommandAgent
from .gemini import GeminiAgent

AGENTS = {"claude": ClaudeAgent, "codex": CodexAgent, "gemini": GeminiAgent}
