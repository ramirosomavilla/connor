"""Terminal progress: a live status line (spinner, current step, elapsed time) plus one line per
finished tool call, the agent's plan when it keeps one, and a summary at the end of each turn."""
import contextlib
import itertools
import os
import shutil
import sys
import threading
import time

TTY = sys.stdout.isatty()
BOLD, DIM, CYAN, GRN, RED, YEL, RST = (("\033[1m", "\033[2m", "\033[36m", "\033[32m", "\033[31m", "\033[33m", "\033[0m")
                                       if TTY else ("",) * 7)
FRAMES = "⠋⠙⠹⠸⠼⠴⠦⠧⠇⠏"


def clip(text, n):
    text = " ".join(str(text).split())
    return text if len(text) <= n else text[: max(1, n - 1)] + "…"


def _width():
    cols = shutil.get_terminal_size((100, 20)).columns
    return cols if cols >= 40 else 100


class Status:
    """One status line redrawn in place; anything printed through it goes above the line."""

    def __init__(self):
        self.lock = threading.RLock()
        self.active = self.drawn = False
        self.held = 0
        self.label = ""
        self.t0 = 0.0
        if TTY:
            threading.Thread(target=self._spin, daemon=True).start()

    def _clear(self):
        if self.drawn:
            sys.stdout.write("\r\033[2K")
            self.drawn = False

    def _spin(self):
        for frame in itertools.cycle(FRAMES):
            time.sleep(0.1)
            with self.lock:
                if self.active and not self.held:
                    secs = int(time.time() - self.t0)
                    label = clip(self.label, _width() - 12)
                    sys.stdout.write(f"\r\033[2K{YEL}{frame}{RST} {label} {DIM}· {secs}s{RST}")
                    sys.stdout.flush()
                    self.drawn = True

    def print(self, text=""):
        with self.lock:
            self._clear()
            print(text, flush=True)

    def start(self, label):
        with self.lock:
            self.active, self.label, self.t0 = True, label, time.time()

    def set(self, label):
        self.label = label

    def stop(self):
        with self.lock:
            self.active = False
            self._clear()
            sys.stdout.flush()

    @contextlib.contextmanager
    def hold(self):
        """Hide the line while the user is asked something."""
        with self.lock:
            self.held += 1
            self._clear()
            sys.stdout.flush()
        try:
            yield
        finally:
            with self.lock:
                self.held -= 1


status = Status()


class Turn:
    """Progress of one agent turn."""

    def __init__(self, cwd=None):
        self.cwd = cwd or os.getcwd()
        self.t0 = time.time()
        self.tools = {}         # tool_use_id -> (label, start)
        self.steps = 0
        self.errors = 0
        self.stopped = False
        status.start("thinking")

    def _rel(self, path):
        if not path:
            return ""
        try:
            rel = os.path.relpath(path, self.cwd)
            return path if rel.startswith("..") else rel
        except ValueError:
            return path

    def describe(self, name, inp):
        inp = inp or {}
        path = self._rel(inp.get("file_path") or inp.get("notebook_path") or "")
        if name == "Read":
            return f"Read {path}"
        if name in ("Edit", "MultiEdit", "NotebookEdit"):
            return f"Edit {path}"
        if name == "Write":
            return f"Write {path}"
        if name == "Bash":
            return f"$ {inp.get('command', '')}"
        if name == "Grep":
            where = self._rel(inp.get("path") or "")
            return f"Search \"{inp.get('pattern', '')}\"" + (f" in {where}" if where else "")
        if name == "Glob":
            return f"Find {inp.get('pattern', '')}"
        if name == "WebFetch":
            return f"Fetch {inp.get('url', '')}"
        if name == "WebSearch":
            return f"Web search \"{inp.get('query', '')}\""
        if name in ("Agent", "Task"):
            return f"Agent: {inp.get('description', '')}"
        if name.startswith("mcp__"):
            parts = name.split("__")
            return f"{parts[1]}: {parts[-1]}" if len(parts) > 2 else name
        hint = inp.get("description") or inp.get("command") or inp.get("pattern") or path
        return f"{name} {hint}".strip()

    def plan(self, todos):
        status.print(f"  {BOLD}plan{RST}")
        mark = {"completed": f"{GRN}✓{RST}", "in_progress": f"{YEL}▸{RST}"}
        for t in todos:
            status.print(f"    {mark.get(t.get('status'), DIM + '○' + RST)} {t.get('content', '')}")
            if t.get("status") == "in_progress":
                status.set(t.get("activeForm") or t.get("content", ""))

    def tool_start(self, tool_id, name, inp):
        if name == "TodoWrite" and isinstance((inp or {}).get("todos"), list):
            self.plan(inp["todos"])
            self.tools[tool_id] = (None, time.time())
            return
        label = self.describe(name, inp)
        self.tools[tool_id] = (label, time.time())
        status.set(label)

    def tool_end(self, tool_id, ok, content):
        label, start = self.tools.pop(tool_id, (None, time.time()))
        if label is None:                       # plan updates are shown when they start
            return
        self.steps += 1
        secs = time.time() - start
        took = f" {DIM}{secs:.1f}s{RST}" if secs >= 1 else ""
        width = _width() - 16
        if ok:
            status.print(f"  {GRN}✓{RST} {clip(label, width)}{took}")
        else:
            self.errors += 1
            status.print(f"  {RED}✗{RST} {clip(label, width)}{took}\n    {RED}{clip(_first_line(content), width)}{RST}")
        if not self.tools:
            status.set("thinking")

    def text(self, text):
        if text.strip():
            status.print(f"\n{CYAN}{text.strip()}{RST}\n")

    def end(self):
        status.stop()
        secs = int(time.time() - self.t0)
        parts = [f"{secs}s"]
        if self.steps:
            parts.append(f"{self.steps} step{'s' if self.steps != 1 else ''}")
        if self.errors:
            parts.append(f"{self.errors} failed")
        if self.stopped:
            status.print(f"{RED}⏹ stopped{RST} {DIM}· {' · '.join(parts)}{RST}")
        else:
            status.print(f"{DIM}— done · {' · '.join(parts)}{RST}")


def _first_line(content):
    if isinstance(content, list):
        content = " ".join(c.get("text", "") for c in content if isinstance(c, dict))
    lines = [l.strip() for l in str(content or "").splitlines() if l.strip()]
    if not lines:
        return "failed"
    if lines[0].startswith("Exit code") and len(lines) > 1:    # Bash: show the error, not just the code
        return f"{lines[0]}: {lines[1]}"
    return lines[0]
