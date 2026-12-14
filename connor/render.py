"""Markdown to terminal: what Connor shows instead of reading aloud.

Covers what agents actually write: headings, paragraphs, bullet/numbered/task lists, quotes, rules,
fenced code (framed, with its language), tables (box-drawn, fitted to the terminal width, cells
wrapped) and inline bold/italic/code/links. ```mermaid blocks go to diagram.render. Not a full
CommonMark parser: anything unrecognized prints as plain text, so nothing is ever lost.
"""
import re

from . import diagram, ui
from .ui import ANSI, BOLD, CYAN, DIM, GRN, RST, YEL, vis


def _sgr(code):
    return f"\033[{code}m" if ui.TTY else ""


ITAL, UND, MAG, BLUE = _sgr(3), _sgr(4), _sgr(35), _sgr(34)

FENCE = re.compile(r"^(\s*)(```+|~~~+)\s*([\w+#.-]*)")
HEADING = re.compile(r"^(#{1,6})\s+(.*?)\s*#*\s*$")
ITEM = re.compile(r"^(\s*)([-*+•]|\d+[.)])\s+(\[[ xX]\]\s+)?(.*)$")
RULE = re.compile(r"^\s*([-*_])(\s*\1){2,}\s*$")
TABLE_SEP = re.compile(r"^\s*\|?\s*:?-{2,}:?\s*(\|\s*:?-{2,}:?\s*)*\|?\s*$")


def width():
    """The terminal's width, capped: longer lines are hard to read."""
    return min(ui._width(), 120)


def inline(text):
    """Bold, italic, inline code and links; code spans are protected from the other rules."""
    spans = []

    def keep(s):
        spans.append(s)
        return f"\0{len(spans) - 1}\0"

    text = re.sub(r"`([^`]+)`", lambda m: keep(f"{YEL}{m.group(1)}{RST}"), text)
    text = re.sub(r"\[([^\]]+)\]\((\S+?)\)", lambda m: keep(_link(m.group(1), m.group(2))), text)
    text = re.sub(r"(?<![\w/])(https?://[^\s)>\]]*[^\s)>\].,;:!?])",          # a final "." ends the sentence
                  lambda m: keep(_link(m.group(1), m.group(1))), text)
    text = re.sub(r"\*\*(.+?)\*\*|__(.+?)__", lambda m: f"{BOLD}{m.group(1) or m.group(2)}{RST}", text)
    text = re.sub(r"(?<![\w*])\*(?!\s)(.+?)(?<!\s)\*(?!\*)|(?<!\w)_(?!\s)(.+?)(?<!\s)_(?!\w)",
                  lambda m: f"{ITAL}{m.group(1) or m.group(2)}{RST}", text)
    text = re.sub(r"~~(.+?)~~", lambda m: f"{DIM}{m.group(1)}{RST}", text)
    return re.sub(r"\0(\d+)\0", lambda m: spans[int(m.group(1))], text)


def _link(label, url):
    """A clickable OSC 8 hyperlink where supported; the URL stays visible when it differs from the label."""
    shown = f"{UND}{BLUE}{label}{RST}"
    if ui.TTY:
        shown = f"\033]8;;{url}\033\\{shown}\033]8;;\033\\"
    return shown if label == url else f"{shown} {DIM}({url}){RST}"


def wrap(text, cols, first="", rest=""):
    """Word-wrap styled text to `cols` display columns, with prefixes for the first and later lines.
    Words longer than a line (paths, URLs) are cut."""
    out, line, start = [], first, vis(first)
    for word in text.split():
        for piece in _chop(word, cols - vis(rest or first)):
            w = vis(piece)
            if vis(line) > start and vis(line) + 1 + w > cols:
                out.append(line)
                line, start = rest, vis(rest)
            line += (" " if vis(line) > start else "") + piece
    out.append(line)
    return out


def _chop(word, n):
    """Split a styled word into pieces of at most n display columns, keeping its ANSI codes."""
    if n < 1 or vis(word) <= n:
        return [word]
    pieces, cur, w = [], "", 0
    for tok in re.split(f"({ANSI.pattern})", word):
        if not tok:
            continue
        if ANSI.fullmatch(tok):
            cur += tok
            continue
        for ch in tok:
            cw = vis(ch)
            if w + cw > n:
                pieces.append(cur)
                cur, w = "", 0
            cur += ch
            w += cw
    return pieces + [cur]


def render(md, cols=None):
    """The markdown as a list of terminal lines."""
    cols = cols or width()
    lines = md.replace("\t", "    ").splitlines()
    out, para, i = [], [], 0

    def flush():
        if para:
            out.extend(wrap(inline(" ".join(para)), cols))
            para.clear()

    while i < len(lines):
        line = lines[i]
        fence = FENCE.match(line)
        if fence:
            flush()
            mark, lang = fence.group(2), fence.group(3).lower()
            body = []
            i += 1
            while i < len(lines) and not lines[i].strip().startswith(mark[:3]):
                body.append(lines[i])
                i += 1
            i += 1
            out.extend(diagram.render("\n".join(body), cols) if lang == "mermaid" else code_block(body, lang, cols))
            out.append("")
            continue
        if "|" in line and i + 1 < len(lines) and TABLE_SEP.match(lines[i + 1]):
            flush()
            rows = [line]
            i += 2
            while i < len(lines) and "|" in lines[i] and lines[i].strip():
                rows.append(lines[i])
                i += 1
            out.extend(table(rows, cols))
            out.append("")
            continue
        h = HEADING.match(line)
        if h:
            flush()
            if out and out[-1] != "":
                out.append("")
            out.extend(heading(len(h.group(1)), h.group(2), cols))
        elif RULE.match(line):
            flush()
            out.append(f"{DIM}{'─' * min(cols, 60)}{RST}")
        elif ITEM.match(line):
            flush()
            indent, mark, task, body = ITEM.match(line).groups()
            while i + 1 < len(lines) and lines[i + 1].startswith(" " * (len(indent) + 2)) \
                    and lines[i + 1].strip() and not ITEM.match(lines[i + 1]) and not FENCE.match(lines[i + 1]):
                i += 1
                body += " " + lines[i].strip()
            level = len(indent) // 2
            if task:
                bullet = f"{GRN}☑{RST}" if "x" in task.lower() else "☐"
            elif mark[0].isdigit():
                bullet = f"{CYAN}{mark}{RST}"
            else:
                bullet = f"{CYAN}{'•◦▪'[min(level, 2)]}{RST}"
            pad = "  " * level
            out.extend(wrap(inline(body), cols, f"{pad}{bullet} ", pad + " " * (vis(bullet) + 1)))
        elif line.lstrip().startswith(">"):
            flush()
            quote = []
            while i < len(lines) and lines[i].lstrip().startswith(">"):
                quote.append(lines[i].lstrip()[1:].strip())
                i += 1
            out.extend(wrap(f"{ITAL}{inline(' '.join(quote))}{RST}", cols, f"{DIM}▎{RST} ", f"{DIM}▎{RST} "))
            continue
        elif not line.strip():
            flush()
            if out and out[-1] != "":
                out.append("")
        else:
            para.append(line.strip())
        i += 1
    flush()
    while out and out[-1] == "":
        out.pop()
    return out


def heading(level, text, cols):
    text = inline(text)
    if level == 1:
        return [f"{BOLD}{CYAN}{text}{RST}", f"{CYAN}{'═' * min(vis(text), cols)}{RST}"]
    if level == 2:
        return [f"{BOLD}{text}{RST}", f"{DIM}{'─' * min(vis(text), cols)}{RST}"]
    return [f"{BOLD}{MAG}{text}{RST}"]


def code_block(body, lang, cols):
    """A rule above (with the language) and below; the lines themselves are only indented and never
    wrapped by us, so selecting and copying a command copies exactly the command."""
    while body and not body[-1].strip():
        body.pop()
    rule = min(cols, 60)
    label = f" {lang} " if lang else ""
    top = f"{DIM}╭─{RST}{BOLD}{label}{RST}{DIM}{'─' * max(2, rule - vis(label) - 2)}{RST}"
    return [top] + [f"  {YEL}{l}{RST}" for l in body] + [f"{DIM}╰{'─' * (rule - 1)}{RST}"]


def _cells(row):
    row = row.strip()
    if row.startswith("|"):
        row = row[1:]
    if row.endswith("|") and not row.endswith("\\|"):
        row = row[:-1]
    return [c.strip().replace("\\|", "|") for c in re.split(r"(?<!\\)\|", row)]


def table(rows, cols):
    """Box-drawn table. Columns shrink (widest first) to fit the terminal; cells wrap inside them."""
    cells = [[inline(c) for c in _cells(r)] for r in rows]
    n = max(len(r) for r in cells)
    cells = [r + [""] * (n - len(r)) for r in cells]
    want = [max(vis(r[c]) for r in cells) for c in range(n)]
    room = cols - (3 * n + 1)
    widths = want[:]
    while sum(widths) > room and max(widths) > 6:
        widths[widths.index(max(widths))] -= 1
    if sum(widths) > room:
        return [f"  {r}" for r in rows]           # too many columns for this terminal: show the source
    def line(l, m, r):
        return DIM + l + m.join("─" * (w + 2) for w in widths) + r + RST
    roomy = any(vis(c) > widths[j] for r in cells[1:] for j, c in enumerate(r))   # wrapped cells: rule rows
    out = [line("┌", "┬", "┐")]
    for k, row in enumerate(cells):
        wrapped = [wrap(c, widths[j]) if c else [""] for j, c in enumerate(row)]
        for h in range(max(len(w) for w in wrapped)):
            parts = []
            for j, w in enumerate(wrapped):
                text = w[h] if h < len(w) else ""
                text = f"{BOLD}{text}{RST}" if k == 0 else text
                parts.append(" " + text + " " * (widths[j] - vis(text)) + " ")
            out.append(f"{DIM}│{RST}" + f"{DIM}│{RST}".join(parts) + f"{DIM}│{RST}")
        if k == 0 or (k < len(cells) - 1 and roomy):
            out.append(line("├", "┼", "┤"))
    out.append(line("└", "┴", "┘"))
    return out


def show(reply):
    """Print a reply: Connor's spoken line, then the rendered detail."""
    cols = width()
    lines = [f"{CYAN}{line}{RST}" for line in wrap(reply.said, cols)] if reply.said else []
    if reply.detail:
        try:
            detail = render(reply.detail, cols)
        except Exception:                 # a renderer bug must never cost the user the reply
            detail = reply.detail.splitlines()
        lines += ([""] if lines else []) + detail
    return "\n".join(lines)
