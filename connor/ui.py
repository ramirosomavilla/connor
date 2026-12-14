"""Terminal: a fixed dock at the bottom that always shows whose turn it is and what Connor is doing,
and above it the conversation, one line per finished tool call, the agent's plan and a turn summary.

The screen is split with a scroll region (DECSTBM): output scrolls in the top rows; the last rows
never scroll. They hold the dock (Connor's face and a bar in the state's colour) and the input row,
where typed text is edited. Each frame (120 ms) the dock works out the state from `presence`, whose
flags are set by their owners (cli, inputs, Turn) instead of being switched on and off from many
places. Everything printed while the dock is up must go through dock.print: it writes into the scroll
region and puts the cursor back where the line editor left it, so half-typed text survives. Each frame
and each print is one os.write, because the line editor's echo does not take our lock.
Without a terminal there is no dock: lines are printed as they come.

Two views of the same conversation, switched with Tab (or /vista): the Connor view (the spoken part,
rendered detail and diagrams, one line per finished tool) and the Claude view (the raw session as
Claude Code shows it: every text block unrendered, every tool call with its full input, tool results
cut to RESULT_LINES). Every entry is kept in both forms (dock.log), so switching redraws the recent
conversation in the other view.
"""
import atexit
import collections
import json
import math
import os
import re
import shutil
import sys
import threading
import time
import unicodedata

from . import mascot, speech

TTY = sys.stdout.isatty()
BOLD, DIM, CYAN, GRN, RED, YEL, RST = (("\033[1m", "\033[2m", "\033[36m", "\033[32m", "\033[31m", "\033[33m", "\033[0m")
                                       if TTY else ("",) * 7)
FRAMES = "⠋⠙⠹⠸⠼⠴⠦⠧⠇⠏"
METER = " ▁▂▃▄▅▆▇█"
ANSI = re.compile(r"\033\[[0-9;]*m|\033\]8;;[^\033]*\033\\")
PROMPT = "› "


def clip(text, n):
    text = " ".join(str(text).split())
    return text if len(text) <= n else text[: max(1, n - 1)] + "…"


def fit(text, n):
    """text cut to n display columns with "…", keeping its ANSI codes (a styled line stays styled)."""
    if vis(text) <= n:
        return text
    out, width = "", 0
    for part in re.split(f"({ANSI.pattern})", text):
        if ANSI.fullmatch(part):
            out += part
            continue
        for ch in part:
            if width + vis(ch) > n - 1:
                return out + "…" + RST
            out, width = out + ch, width + vis(ch)
    return out


def _width():
    cols = shutil.get_terminal_size((100, 20)).columns
    return cols if cols >= 40 else 100


def vis(text):
    """Display width: ANSI codes take none, wide (CJK, most emoji) characters take two."""
    n = 0
    for ch in ANSI.sub("", text):
        if unicodedata.combining(ch) or ch in "​‍️":
            continue
        n += 2 if unicodedata.east_asian_width(ch) in "WF" else 1
    return n


class Presence:
    """What is going on, as flags set by whoever owns each one; the dock reads them every frame."""

    def __init__(self):
        self.paused = False         # inputs: the mic is off until Enter
        self.asking = False         # cli: a permission prompt waits for the user
        self.question = ""          #   what it asks ("Bash: rm -rf build/")
        self.stopping = False       # cli: an interrupt was sent; until the turn ends
        self.busy = False           # cli: the agent is on a turn
        self.since = 0.0            #   when the turn started (thinking and working share this clock)
        self.step, self.steps = "", 0    # Turn: the tool running now, tools finished
        self.hearing = False        # inputs: a phrase is being recorded
        self.level = 0.0            #   its loudness, as a multiple of the voice threshold
        self.transcribing = False   # inputs: phrases heard and not transcribed yet
        self.waiting = False        # inputs: next() is waiting for the user
        self.muted = False          # cli: another Connor has the mic (instances.py)
        self.holder = ""            #   the project of the Connor that has it ('' if all are muted)
        self.project = ""           # cli: the folder this Connor works in
        self.note = ""              # Turn: the agent's last progress line in this turn

    def state(self, speaking):
        """The first state that holds, or None (a moment between two: the last one stays on screen).
        A paused mic ranks below the turn and the speech, which still happen when the user types."""
        if self.asking:
            return "asking"
        if self.stopping and self.busy:
            return "stopping"
        if self.busy:
            return "working" if self.step else "thinking"
        if speaking:
            return "speaking"
        if self.muted:
            return "muted"
        if self.paused:
            return "paused"
        if self.transcribing:
            return "transcribing"
        if self.hearing:
            return "hearing"
        return "listening" if self.waiting else None

    def published(self, speaking):
        """(state, step) for the registry other tools read (instances.STATES): the dock's state folded
        onto listening | hearing | working | speaking | paused | asking; None between two states."""
        state = self.state(speaking)
        if state is None:
            return None
        step = (self.step or self.note) if state in BUSY else ""
        return INSTANCE_STATE[state], step


presence = Presence()

TO_CUT = "«Connor» para hablarle · «Connor, pará», Esc o escribí stop para cortar"
# state: (whose turn, colour, icon (None: spinner), title, hint, short hint for the one-row dock)
STATES = {
    "listening": ("VOS", mascot.GREEN, "●", "tu turno",
                  "hablá o escribí · «pausa» · «stop listening» para salir", "hablá o escribí"),
    "hearing": ("VOS", mascot.CYAN, None, "te escucho", "seguí hablando; corto cuando hagas una pausa", ""),
    "transcribing": ("CONNOR", mascot.CYAN, None, "transcribiendo", "", ""),
    "thinking": ("CONNOR", mascot.AMBER, None, "pensando", TO_CUT, "«Connor, pará» corta"),
    "working": ("CONNOR", mascot.AMBER, None, "trabajando", TO_CUT, "«Connor, pará» corta"),
    "speaking": ("CONNOR", mascot.VIOLET, "♪", "hablando", "«Connor», «pará» o cualquier tecla para cortarlo",
                 "«pará» o una tecla corta"),
    "asking": ("VOS", mascot.RED, "?", "esperando tu respuesta", "decí o escribí: sí / no / siempre",
               "sí / no / siempre"),
    "stopping": ("CONNOR", mascot.RED, "⏹", "parando", "", ""),
    "paused": ("—", mascot.GREY, "⏸", "pausado", "Enter para retomar el mic, o escribí", "Enter retoma el mic"),
    "muted": ("VOS", mascot.GREY, "·", "sin micrófono", "escribí, o /mic para tomar el micrófono", "/mic toma el mic"),
}
BUSY = ("thinking", "working", "stopping")
# The dock's states as the instance registry (instances.STATES) and the Orca plugin name them.
INSTANCE_STATE = {"listening": "listening", "hearing": "hearing", "transcribing": "hearing",
                  "thinking": "working", "working": "working", "stopping": "working", "speaking": "speaking",
                  "asking": "asking", "paused": "paused", "muted": "listening"}
VIEWS = {"connor": "Connor", "claude": "Claude"}
HISTORY = 2000              # entries kept for redrawing in the other view
REDRAW_ROWS = 400           # screen rows of recent history redrawn when the view changes
RESULT_LINES = 12           # Claude view: lines of a tool result shown
INPUT_LINES = 200           # Claude view: lines of a tool call's input shown
LINE_CHARS = 2000           # Claude view: longest single line kept


def _rows(text, cols):
    """Screen rows that text takes, with wrapping."""
    return sum(max(1, -(-vis(line) // cols)) for line in str(text).split("\n"))


class Dock:
    """The bottom of the screen: face + state bar (6 rows), or one bar row on small terminals, without
    a face, or with CONNOR_MASCOT=0; then the input row."""

    def __init__(self):
        self.lock = threading.RLock()
        self.on = False
        self.face = None
        self.cols = self.rows = self.height = self.face_w = 0
        self.next_row = 1           # where the next line goes while the scroll region is not full yet
        self.state, self.state_t0, self.tick = "listening", time.time(), 0
        self.view = "connor"
        self.history = collections.deque(maxlen=HISTORY)    # (connor text or None, claude text or None)

    def setup(self, face, banner):
        """Clear the screen, print the banner (with the big face beside it) and put up the dock."""
        if not TTY:
            print("\n".join(banner) + "\n", flush=True)
            return
        with self.lock:
            self.face = face
            self._layout()
            big = 16                          # the banner's face: 16 columns, then 2 of gap
            lines = [fit(line, self.cols - (big + 2 if self.face_w else 0)) for line in banner]
            if self.face_w:                   # lines fit beside the face: a wrapped one would split it
                pic = face.lines(big)
                lines = [f"{p}  {t}" for p, t in zip(pic, lines + [""] * (len(pic) - len(lines)))]
            sys.stdout.flush()
            used = _rows("\n".join(lines), self.cols) + 1
            out = "\033[H\033[2J\033[3J" + "\r\n".join(lines) + "\r\n"
            top = self.rows - self.height
            if used > top:                    # a tiny terminal: scroll the banner above the dock
                out += "\r\n" * self.height
                used = top
            self.next_row = used + 1
            self._write(out + self._region())
            self.on = True
        atexit.register(self.close)
        threading.Thread(target=self._loop, daemon=True).start()

    def _layout(self):
        self.cols, self.rows = shutil.get_terminal_size((100, 30))
        full = self.face is not None and self.rows >= 24 and self.cols >= 70
        self.face_w, self.height = (10, 6) if full else (0, 2)

    def _region(self):
        return f"\033[1;{self.rows - self.height}r\033[{self.rows};1H"     # DECSTBM homes the cursor

    @staticmethod
    def _write(text):
        data = text.encode("utf-8", "replace")
        while data:
            data = data[os.write(1, data):]

    def print(self, text=""):
        """A line (or several) in the scrolling part, the same in both views; the cursor goes back to the
        input row as it was."""
        self.log(text, text)

    def log(self, connor=None, claude=None):
        """An entry of the conversation in its Connor-view and Claude-view forms (None: not shown in that
        view). The current view's form is printed now; both are kept for switching views."""
        with self.lock:
            self.history.append((connor, claude))
            text = connor if self.view == "connor" else claude
            if text is None:
                return
            if not self.on:
                print(text, flush=True)
                return
            self._write(f"\0337{self._place(text)}\0338")

    def _place(self, text):
        """Escape codes that write text at the bottom of the scrolling part (call with the lock held)."""
        top = self.rows - self.height
        body = f"{text}".replace("\n", "\r\n") + "\033[0m"
        if self.next_row <= top:              # still room below the banner: no blank gap above the text
            where = f"\033[{self.next_row};1H"
            self.next_row += _rows(text, self.cols)
        else:
            where = f"\033[{top};1H\r\n"
        return where + body

    def toggle_view(self):
        """Switch between the Connor and the Claude view and redraw the recent conversation in it."""
        with self.lock:
            self.view = "claude" if self.view == "connor" else "connor"
            other = "connor" if self.view == "claude" else "claude"
            col = 0 if self.view == "connor" else 1
            shown, rows = [], 0
            for entry in reversed(self.history):
                text = entry[col]
                if text is None:
                    continue
                shown.append(text)
                rows += _rows(text, self.cols or 100)
                if rows >= REDRAW_ROWS:
                    break
            header = (f"{DIM}── vista {VIEWS[self.view]} · Tab (o /vista) vuelve a la vista "
                      f"{VIEWS[other]} ──{RST}")
            if not self.on:
                print("\n" + header, flush=True)
                for text in reversed(shown):
                    print(text, flush=True)
                return
            top = self.rows - self.height
            out = "\0337" + "".join(f"\033[{r};1H\033[2K" for r in range(1, top + 1)) + "\033[3J"
            self.next_row = 1
            out += self._place(header)
            for text in reversed(shown):
                out += self._place(text)
            self._write(out + "\0338")

    def prompt(self, typed=""):
        """Draw the input prompt and what is typed so far (the first key of a line is read before input()
        draws its own)."""
        if not self.on:
            print(typed, end="", flush=True)
            return
        with self.lock:
            self._write(f"\r\033[2K{PROMPT}{typed}")

    def clear_input(self):
        """Empty the input row (after Enter, or before input() draws its prompt)."""
        if self.on:
            with self.lock:
                self._write("\r\033[2K")

    def close(self):
        """Give the whole screen back and leave the cursor below the conversation."""
        with self.lock:
            if not self.on:
                return
            self.on = False
            top = self.rows - self.height
            rows = "".join(f"\033[{r};1H\033[2K" for r in range(top + 1, self.rows + 1))
            self._write(f"\0337\033[r\0338{rows}\033[{min(self.next_row, top + 1)};1H")

    def _loop(self):
        while True:
            time.sleep(0.12)
            with self.lock:
                if not self.on:
                    return
                try:
                    if shutil.get_terminal_size((100, 30)) != (self.cols, self.rows):
                        self._resize()
                    self.tick += 1
                    self._write(self._frame())
                except Exception:             # a bad frame must not kill the dock
                    pass

    def _resize(self):
        old_top = self.rows - self.height
        self._layout()
        top = self.rows - self.height
        stale = "".join(f"\033[{r};1H\033[2K" for r in range(old_top + 1, min(self.rows, top) + 1))
        self.next_row = top + 1
        self._write(stale + self._region())

    def _frame(self):
        p = presence
        talking = speech.is_talking()
        state = p.state(talking) or self.state
        now = time.time()
        if state != self.state:
            self.state, self.state_t0 = state, now
        whose, colour, icon, title, hint, short = STATES[state]
        view = f"vista {VIEWS[self.view]} · Tab cambia"
        if p.muted:
            mic = (f"🔇 el micrófono lo tiene {p.holder}" if p.holder else "🔇 todos los Connor están en silencio")
            mic += " · escribí /mic para tomarlo"
        else:
            mic = ""
        if state == "hearing":
            icon = METER[max(1, min(8, int(math.log2(max(p.level, 1)) * 2) + 1))]
        icon = icon or FRAMES[self.tick % len(FRAMES)]
        if state == "working" and p.steps:
            title += f" · {p.steps} paso{'s' if p.steps != 1 else ''}"
        if state in BUSY and talking:
            title += " ♪"
        detail = {"working": p.step, "speaking": speech.speaking_text(), "asking": p.question}.get(state, "")
        secs = int(now - (p.since if state in BUSY else self.state_t0))
        clock = "" if state in ("listening", "paused") else f"{secs // 60}:{secs % 60:02d}"
        fg = f"\033[0;{mascot.sgr(colour)}m"
        chip = f"\033[0;1;{mascot.sgr((0, 0, 0))};{mascot.sgr(colour, 48)}m {whose} \033[0m"
        bar = f"{fg}┃\033[0m "
        top = self.rows - self.height
        if not self.face_w:
            room = self.cols - vis(whose) - 6
            if p.muted:
                short = f"🔇 mic: {p.holder or 'nadie'} · /mic"
            body = clip(" · ".join(s for s in (f"{icon} {title}", detail, clock, short, p.project,
                                                f"{VIEWS[self.view]} ⇥") if s), room)
            return f"\0337\033[{top + 1};1H\033[2K{bar}{chip} {fg}{body}\033[0m\0338"
        room = self.cols - self.face_w - 4
        head = f"{chip} {fg}{icon} \033[1m{title}\033[0m" + (f"  \033[2m{clock}\033[0m" if clock else "")
        where = f"connor · {p.project}" if p.project else "connor"
        text = [head, f"{fg}{clip(detail, room)}\033[0m" if detail else "",
                f"{mascot_fg(mascot.RED)}{clip(mic, room - 1)}\033[0m" if mic else "",
                f"\033[2m{clip(f'{where} · {view}', room)}\033[0m",
                f"\033[2m{clip(hint, room)}\033[0m" if hint else ""]
        face = self.face.lines(10, "paused" if state == "muted" else state, self.tick)
        rows = (f"\033[{top + 1 + i};1H\033[2K{face[i]} {bar}{text[i]}" for i in range(self.height - 1))
        return f"\0337{''.join(rows)}\0338"


dock = Dock()


def mascot_fg(colour):
    return f"\033[0;{mascot.sgr(colour)}m"


def claude_text(text):
    """An assistant text block as Claude Code shows it: raw markdown (<say> tags included)."""
    lines = (text or "").strip().splitlines() or [""]
    return "\n".join(f"⏺ {line}" if i == 0 else f"  {line}" for i, line in enumerate(lines))


def _clip_lines(lines, most):
    lines = [l if len(l) <= LINE_CHARS else l[:LINE_CHARS] + "…" for l in lines]
    if len(lines) > most:
        lines = lines[:most] + [f"{DIM}… +{len(lines) - most} lines{RST}"]
    return lines


def claude_call(name, inp):
    """A tool call as the Claude view shows it: the tool, its main argument, then every input field."""
    inp = inp if isinstance(inp, dict) else {"input": inp}
    main_key = next((k for k in ("command", "file_path", "notebook_path", "pattern", "url", "query",
                                 "description", "prompt") if isinstance(inp.get(k), str)), None)
    head = f"{BOLD}⏺ {name}{RST}" + (f"({inp[main_key]})" if main_key and "\n" not in inp[main_key] else "")
    lines = []
    for key, value in inp.items():
        if key == main_key and "\n" not in value:
            continue
        if not isinstance(value, str):
            value = json.dumps(value, ensure_ascii=False, indent=1)
        first, *rest = value.splitlines() or [""]
        lines.append(f"{DIM}{key}:{RST} {first}")
        lines += [f"  {line}" for line in rest]
    return "\n".join([head] + [f"  {line}" for line in _clip_lines(lines, INPUT_LINES)])


def claude_result(ok, content):
    """A tool result as the Claude view shows it: the output, cut to RESULT_LINES."""
    if isinstance(content, list):
        content = "\n".join(c.get("text", "") if c.get("type", "text") == "text" else f"[{c.get('type')}]"
                            for c in content if isinstance(c, dict))
    lines = _clip_lines(str(content or "").rstrip().splitlines() or ["(no output)"], RESULT_LINES)
    colour = "" if ok else RED
    return "\n".join(f"  {DIM}⎿{RST}  {colour}{line}{RST}" if i == 0 else f"     {colour}{line}{RST}"
                     for i, line in enumerate(lines))


class Turn:
    """Progress of one agent turn."""

    def __init__(self, cwd=None):
        self.cwd = cwd or os.getcwd()
        self.t0 = presence.since = time.time()
        self.tools = {}         # tool_use_id -> (label, start)
        self.steps = 0
        self.errors = 0
        self.stopped = False
        presence.step, presence.steps, presence.note = "", 0, ""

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
        mark = {"completed": f"{GRN}✓{RST}", "in_progress": f"{YEL}▸{RST}"}
        lines = [f"  {BOLD}plan{RST}"]
        for t in todos:
            lines.append(f"    {mark.get(t.get('status'), DIM + '○' + RST)} {t.get('content', '')}")
            if t.get("status") == "in_progress":
                presence.step = t.get("activeForm") or t.get("content", "")
        return "\n".join(lines)

    def tool_start(self, tool_id, name, inp):
        raw = claude_call(name, inp)
        if name == "TodoWrite" and isinstance((inp or {}).get("todos"), list):
            dock.log(self.plan(inp["todos"]), raw)
            self.tools[tool_id] = (None, time.time())
            return
        dock.log(None, raw)
        label = self.describe(name, inp)
        self.tools[tool_id] = (label, time.time())
        presence.step = label

    def tool_end(self, tool_id, ok, content):
        label, start = self.tools.pop(tool_id, (None, time.time()))
        raw = claude_result(ok, content)
        if label is None:                       # plan updates are shown when they start
            dock.log(None, raw)
            return
        self.steps = presence.steps = self.steps + 1
        secs = time.time() - start
        took = f" {DIM}{secs:.1f}s{RST}" if secs >= 1 else ""
        width = _width() - 16
        if ok:
            dock.log(f"  {GRN}✓{RST} {clip(label, width)}{took}", raw)
        else:
            self.errors += 1
            dock.log(f"  {RED}✗{RST} {clip(label, width)}{took}\n    {RED}{clip(_first_line(content), width)}{RST}",
                     raw)
        if not self.tools:
            presence.step = ""

    def text(self, text, raw=None):
        """A progress line (Connor view) from the agent's text block `raw` (Claude view; text if None)."""
        raw = text if raw is None else raw
        if text.strip():
            presence.note = text.strip()
        if text.strip() or raw.strip():
            dock.log(f"\n{CYAN}{text.strip()}{RST}\n" if text.strip() else None,
                     claude_text(raw) if raw.strip() else None)

    def end(self):
        presence.step = ""
        secs = int(time.time() - self.t0)
        parts = [f"{secs}s"]
        if self.steps:
            parts.append(f"{self.steps} step{'s' if self.steps != 1 else ''}")
        if self.errors:
            parts.append(f"{self.errors} failed")
        if self.stopped:
            dock.print(f"{RED}⏹ stopped{RST} {DIM}· {' · '.join(parts)}{RST}")
        else:
            dock.print(f"{DIM}— done · {' · '.join(parts)}{RST}")


def _first_line(content):
    if isinstance(content, list):
        content = " ".join(c.get("text", "") for c in content if isinstance(c, dict))
    lines = [l.strip() for l in str(content or "").splitlines() if l.strip()]
    if not lines:
        return "failed"
    if lines[0].startswith("Exit code") and len(lines) > 1:    # Bash: show the error, not just the code
        return f"{lines[0]}: {lines[1]}"
    return lines[0]
