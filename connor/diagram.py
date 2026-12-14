"""Mermaid diagrams in the terminal.

Agents are asked to draw flows as ```mermaid blocks (never hand-made ASCII art, which they misalign).
Connor draws the two kinds that read well in a terminal with box-drawing characters: flowcharts
(top-down, layered: longest-path layers, barycenter ordering, one routing track per fan-out) and
sequence diagrams (one lifeline per participant). Anything else, or anything too wide for the
terminal, is written to a local HTML page that renders it with mermaid.js and opened in the browser.
Every diagram also gets a clickable link to that page. Pages older than a week are deleted.
"""
import hashlib
import html
import os
import re
import subprocess
import sys
import time

from .ui import DIM, RST, TTY

CACHE = os.path.expanduser("~/.cache/connor/diagrams")
MAX_NODES = 24          # bigger flowcharts go to the browser


class Unsupported(Exception):
    """The diagram cannot be drawn well in the terminal."""


class TooWide(Unsupported):
    """It could be drawn, but not in this many columns."""


def render(src, cols):
    """Terminal lines for a mermaid block: the drawing (or a note that it opened in the browser) and a link."""
    path = save_html(src)
    link = f"{DIM}↗ {_osc8('file://' + path, 'ver en el navegador')}{RST}"
    kind = (src.strip().split() or [""])[0]
    draw = {"flowchart": flowchart, "graph": flowchart, "sequenceDiagram": sequence}.get(kind)
    for wrap in (24, 18, 12):                   # narrower text until it fits the terminal
        try:
            if draw:
                return draw(src, cols, wrap) + [link]
        except TooWide:
            continue
        except Exception:                       # Unsupported, or a source the parser misreads
            break
    open_page(path)
    return [f"{DIM}(diagrama abierto en el navegador){RST}", link]


def save_html(src):
    """A standalone page that renders the diagram with mermaid.js (from its CDN); same source, same file."""
    os.makedirs(CACHE, exist_ok=True)
    for name in os.listdir(CACHE):
        old = os.path.join(CACHE, name)
        try:
            if time.time() - os.path.getmtime(old) > 7 * 86400:
                os.remove(old)
        except OSError:
            pass
    path = os.path.join(CACHE, hashlib.sha1(src.encode()).hexdigest()[:12] + ".html")
    with open(path, "w", encoding="utf-8") as f:
        f.write(PAGE.replace("{SRC}", html.escape(src)))
    return path


def open_page(path):
    opener = "open" if sys.platform == "darwin" else "xdg-open"
    try:
        subprocess.Popen([opener, path], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                         stderr=subprocess.DEVNULL)
    except OSError:                             # no opener (a headless Linux box): the link is still shown
        pass


def _osc8(url, text):
    return f"\033]8;;{url}\033\\{text}\033]8;;\033\\" if TTY else f"{text}: {url}"


PAGE = """<!doctype html>
<html><head><meta charset="utf-8"><title>Connor · diagrama</title>
<style>
  body { margin: 0; padding: 2rem; font: 15px -apple-system, system-ui, sans-serif; }
  @media (prefers-color-scheme: dark) { body { background: #1e1e1e; color: #ddd; } }
  .mermaid { display: flex; justify-content: center; }
</style></head>
<body><pre class="mermaid">{SRC}</pre>
<script type="module">
  import mermaid from "https://cdn.jsdelivr.net/npm/mermaid@11/dist/mermaid.esm.min.mjs";
  const dark = matchMedia("(prefers-color-scheme: dark)").matches;
  mermaid.initialize({ startOnLoad: true, theme: dark ? "dark" : "default", securityLevel: "strict" });
</script></body></html>
"""

# ---------------------------------------------------------------- flowchart: parsing

SHAPES = [("([", "])", "round"), ("[[", "]]", "rect"), ("[(", ")]", "rect"), ("((", "))", "round"),
          ("{{", "}}", "decision"), ("[/", "/]", "rect"), ("[\\", "\\]", "rect"), ("[", "]", "rect"),
          ("(", ")", "round"), ("{", "}", "decision"), (">", "]", "rect")]
NODE = re.compile(r"\s*([\w]+)")
LINK = re.compile(r"\s*(?:--\s*([^-|>][^>]*?)\s*-->|==\s*([^=|>][^>]*?)\s*==>|-\.\s*([^.|>][^>]*?)\s*\.->"
                  r"|<?(-{2,}|={2,}|-\.+-)(>|x|o)?)\s*(?:\|([^|]*)\|)?")
SKIP = re.compile(r"^\s*(%%|classDef|class |style |linkStyle|click |subgraph|end\s*$|direction )")


def parse_flowchart(src):
    """(nodes {id: [label, shape]}, edges [(a, b, label, arrow)]) for the common mermaid flowchart subset."""
    nodes, edges = {}, []
    body = src.strip().split("\n", 1)[1] if "\n" in src.strip() else ""
    for stmt in re.split(r"[;\n]", body):
        if not stmt.strip() or SKIP.match(stmt):
            continue
        pos, prev, link = 0, None, None
        while pos < len(stmt.rstrip()):
            group, pos = _node_group(stmt, pos, nodes)
            if prev and link:
                for a in prev:
                    for b in group:
                        edges.append((a, b, link[0], link[1]))
            prev = group
            m = LINK.match(stmt, pos)
            if not m or m.end() == pos:
                if stmt[pos:].strip():
                    raise Unsupported(stmt)
                break
            label = next((g for g in (m.group(1), m.group(2), m.group(3), m.group(6)) if g), "")
            arrow = m.group(5) == ">" or bool(m.group(1) or m.group(2) or m.group(3))
            link, pos = (_unquote(label), arrow), m.end()
    if not nodes:
        raise Unsupported("empty")
    return nodes, edges


def _node_group(stmt, pos, nodes):
    """Parse `A[label] & B` starting at pos; returns ([ids], new pos)."""
    ids = []
    while True:
        m = NODE.match(stmt, pos)
        if not m:
            raise Unsupported(stmt)
        nid, pos = m.group(1), m.end()
        node = nodes.setdefault(nid, [nid, "rect"])
        for op, cl, shape in SHAPES:
            if stmt.startswith(op, pos):
                end = stmt.find(cl, pos + len(op))
                if end < 0:
                    raise Unsupported(stmt)
                node[:] = [_unquote(stmt[pos + len(op):end]), shape]
                pos = end + len(cl)
                break
        ids.append(nid)
        amp = re.match(r"\s*&", stmt[pos:])
        if not amp:
            return ids, pos
        pos += amp.end()


def _unquote(label):
    label = label.strip()
    if len(label) > 1 and label[0] == label[-1] == '"':
        label = label[1:-1]
    return re.sub(r"<br\s*/?>", " ", label).replace("&quot;", '"')


# ---------------------------------------------------------------- flowchart: layout and drawing

BORDERS = {"rect": "┌┐└┘─│", "round": "╭╮╰╯─│", "decision": "╔╗╚╝═║"}
GLYPH = {frozenset("ud"): "│", frozenset("lr"): "─", frozenset("dr"): "┌", frozenset("dl"): "┐",
         frozenset("ur"): "└", frozenset("ul"): "┘", frozenset("udr"): "├", frozenset("udl"): "┤",
         frozenset("lrd"): "┬", frozenset("lru"): "┴", frozenset("udlr"): "┼", frozenset("u"): "│",
         frozenset("d"): "│", frozenset("l"): "─", frozenset("r"): "─"}


def flowchart(src, cols, wrap):
    nodes, edges = parse_flowchart(src)
    if len(nodes) > MAX_NODES:
        raise Unsupported("too many nodes")
    order = list(nodes)
    forward, back = _break_cycles(order, edges)
    layer = _layers(order, forward)
    # Long edges get one invisible pass-through node per layer they cross.
    succ, n_dummy = [], 0
    for a, b, label, arrow in forward:
        prev = a
        for l in range(layer[a] + 1, layer[b]):
            d = f"\0{n_dummy}"
            n_dummy += 1
            layer[d] = l
            succ.append((prev, d, "", False))
            prev = d
        succ.append((prev, b, label, arrow))
    rows = [[] for _ in range(max(layer.values()) + 1)]
    for n in order + [d for d in layer if d.startswith("\0")]:
        rows[layer[n]].append(n)
    _order_rows(rows, succ)

    boxes = {n: _box_lines(*nodes[n], wrap) for n in order}
    size = {n: (len(boxes[n][0]), len(boxes[n])) if n in boxes else (1, 1) for n in layer}
    x = _place(rows, succ, size)
    total = max(x[n] + size[n][0] for n in layer)
    if total > cols:
        raise TooWide()

    grid, dirs = {}, {}
    top, row_top = 0, []
    for r, row in enumerate(rows):
        height = max(size[n][1] for n in row)
        row_top.append(top)
        for n in row:
            if n in boxes:
                for i, line in enumerate(boxes[n]):
                    for j, ch in enumerate(line):
                        grid[(top + i, x[n] + j)] = ch
            else:
                for i in range(height):
                    _mark(dirs, top + i, x[n], "ud")
        out_edges = [e for e in succ if layer[e[0]] == r]
        tracks = _tracks(out_edges, x, size)
        n_tracks = max(tracks.values(), default=-1) + 1
        labelled = any(e[2] for e in out_edges)
        base = top + height                 # first row under this layer
        gap = (n_tracks + 1 if n_tracks else 1) + labelled + 1     # exit row (+ tracks), label row, arrow row
        for a, b, label, arrow in out_edges:
            ax, bx = x[a] + size[a][0] // 2, x[b] + size[b][0] // 2
            end = base + gap
            for yy in range(top + size[a][1], base):     # shorter box than its row: extend down
                _mark(dirs, yy, ax, "ud")
            if (a, b) in tracks:
                t = base + 1 + tracks[(a, b)]
                for yy in range(base, t):
                    _mark(dirs, yy, ax, "ud")
                _mark(dirs, t, ax, "u")
                for xx in range(min(ax, bx), max(ax, bx) + 1):
                    _mark(dirs, t, xx, ("r" if xx < max(ax, bx) else "") + ("l" if xx > min(ax, bx) else ""))
                _mark(dirs, t, bx, "d")
                start = t + 1
            else:
                start = base
            for yy in range(start, end):
                _mark(dirs, yy, bx, "ud")
            if arrow and b in boxes:
                grid[(end - 1, bx)] = "▼"
            if label:
                _label(grid, dirs, end - 2, bx, label)
        top = base + gap
    lines = _paint(grid, dirs)
    for a, b, label, _ in back:
        lines.append(f"{DIM}↺ {nodes[a][0]} → {nodes[b][0]}" + (f" ({label})" if label else "") + RST)
    return lines


def _break_cycles(order, edges):
    """Split edges into a DAG and the back edges that close loops (drawn as notes)."""
    out = {n: [] for n in order}
    for e in edges:
        out[e[0]].append(e)
    state, back = {}, set()

    def visit(n):
        state[n] = 1
        for e in out[n]:
            if state.get(e[1]) == 1:
                back.add(e)
            elif e[1] not in state:
                visit(e[1])
        state[n] = 2

    for n in order:
        if n not in state:
            visit(n)
    return [e for e in edges if e not in back], [e for e in edges if e in back]


def _layers(order, edges):
    layer = {n: 0 for n in order}
    for _ in order:                                     # longest path; DAG, so |V| passes suffice
        for a, b, _, _ in edges:
            layer[b] = max(layer[b], layer[a] + 1)
    return layer


def _order_rows(rows, edges):
    """Barycenter sweeps: put each node under the average position of its parents (then children)."""
    for _ in range(4):
        for r in range(1, len(rows)):
            _sort_by(rows[r], rows[r - 1], [(b, a) for a, b, *_ in edges])
        for r in range(len(rows) - 2, -1, -1):
            _sort_by(rows[r], rows[r + 1], [(a, b) for a, b, *_ in edges])


def _sort_by(row, other, links):
    """Order `row` by the mean position of each node's links into `other` (stable for unlinked nodes)."""
    pos = {n: i for i, n in enumerate(other)}
    here = {n: i for i, n in enumerate(row)}
    row.sort(key=lambda n: _mean([pos[m] for k, m in links if k == n and m in pos], here[n]))


def _mean(values, default):
    return sum(values) / len(values) if values else default


def _place(rows, edges, size, gap=3):
    """x of each node. Rows go left to right in their barycenter order; each node sits under the mean
    center of its parents, then (going back up) each parent over the mean center of its children."""
    x = {}
    center = lambda n: x[n] + size[n][0] // 2
    up = {}
    for a, b, *_ in edges:
        up.setdefault(b, []).append(a)
    down = {}
    for a, b, *_ in edges:
        down.setdefault(a, []).append(b)
    for sweep in range(4):
        links = up if sweep % 2 == 0 else down
        for row in (rows if sweep % 2 == 0 else rows[::-1]):
            right = None
            for n in row:
                anchors = [center(m) for m in links.get(n, []) if m in x]
                want = round(_mean(anchors, 0)) - size[n][0] // 2 if anchors else x.get(n, right or 0)
                x[n] = want if right is None else max(want, right)
                right = x[n] + size[n][0] + gap
    shift = -min(x.values())
    return {n: v + shift for n, v in x.items()}


def _tracks(edges, x, size):
    """Routing row for each edge that moves sideways (straight ones need none); edges from different
    parents whose spans overlap get different rows, so crossings never look like joins."""
    spans = {}
    for a, b, *_ in edges:
        ax, bx = x[a] + size[a][0] // 2, x[b] + size[b][0] // 2
        if ax != bx:
            spans[(a, b)] = (min(ax, bx), max(ax, bx), a)
    used, tracks = [], {}
    for key, (lo, hi, src) in sorted(spans.items(), key=lambda kv: kv[1][:2]):
        for t, taken in enumerate(used):
            if all(hi < l - 1 or lo > h + 1 or s == src for l, h, s in taken):
                taken.append((lo, hi, src))
                tracks[key] = t
                break
        else:
            used.append([(lo, hi, src)])
            tracks[key] = len(used) - 1
    return tracks


def _box_lines(label, shape, wrap):
    lines = _wrap(label, wrap)
    w = max(len(l) for l in lines) + 2
    tl, tr, bl, br, h, v = BORDERS[shape]
    return [tl + h * w + tr] + [f"{v} {l.center(w - 2)} {v}" for l in lines] + [bl + h * w + br]


def _mark(dirs, y, x, d):
    dirs.setdefault((y, x), set()).update(d)


def _label(grid, dirs, y, x, label):
    text = f" {label} "
    if all((y, x + 1 + i) not in grid and (y, x + 1 + i) not in dirs for i in range(len(text))):
        for i, ch in enumerate(text):
            grid[(y, x + 1 + i)] = ch


def _paint(grid, dirs):
    cells = dict(grid)
    for pos, d in dirs.items():
        if pos not in cells:
            cells[pos] = GLYPH.get(frozenset(d), "┼")
    h = max(y for y, _ in cells) + 1
    out = []
    for y in range(h):
        row = [cells.get((y, xx), " ") for xx in range(max((xx for yy, xx in cells if yy == y), default=-1) + 1)]
        line = "".join(row).rstrip()
        out.append(_tint(line))
    return out


def _tint(line):
    """Connectors dim, box text normal."""
    if not TTY:
        return line
    return re.sub(r"([│─┌┐└┘├┤┬┴┼▼]+)", lambda m: f"{DIM}{m.group(1)}{RST}", line)


# ---------------------------------------------------------------- sequence diagrams

MSG = re.compile(r"^\s*([\w]+)\s*(-{1,2}>>|-{1,2}>|-{1,2}x|-{1,2}\))\s*([+-]?)([\w]+)\s*:\s*(.*)$")
PART = re.compile(r"^\s*(participant|actor)\s+([\w]+)(?:\s+as\s+(.+))?$")
NOTE = re.compile(r"^\s*note\s+(?:over|left of|right of)\s+([\w]+)(?:\s*,\s*[\w]+)?\s*:\s*(.*)$", re.I)
BLOCK = re.compile(r"^\s*(loop|alt|else|opt|par|and|critical|break|rect)\b\s*(.*)$")


def sequence(src, cols, wrap):
    parts, labels, steps = [], {}, []
    for line in src.strip().splitlines()[1:]:
        line = line.strip()
        if not line or line.startswith("%%"):
            continue
        p, m, n, b = PART.match(line), MSG.match(line), NOTE.match(line), BLOCK.match(line)
        if p:
            parts.append(p.group(2)) if p.group(2) not in parts else None
            labels[p.group(2)] = (p.group(3) or p.group(2)).strip()
        elif m:
            for who in (m.group(1), m.group(4)):
                if who not in parts:
                    parts.append(who)
            steps.append(("msg", m.group(1), m.group(4), m.group(5).strip(), m.group(2).startswith("--")))
        elif n:
            steps.append(("note", n.group(1), None, n.group(2).strip(), False))
        elif b and b.group(1) != "rect":
            steps.append(("block", None, None, f"{b.group(1)} {b.group(2)}".strip(), False))
        elif re.match(r"^(end|autonumber|activate|deactivate|title)\b", line):
            continue
        else:
            raise Unsupported(line)
    if not parts:
        raise Unsupported("empty")
    names = [_wrap(labels.get(p, p), wrap) for p in parts]          # header lines per participant
    span = [_longest(n) for n in names]
    col = {p: i for i, p in enumerate(parts)}
    # Gaps between neighbouring lifelines: wide enough for the headers and every message text.
    gaps = [max((span[i] + span[i + 1]) // 2 + 6, 10) for i in range(len(parts) - 1)]
    steps = [(k, a, b, _wrap(text, wrap + 6), d) for k, a, b, text, d in steps]
    tail = 0                                    # room right of the last lifeline (self messages, notes)
    for kind, a, b, text, _ in steps:
        if kind != "block" and (kind == "note" or a == b):
            i = col[a]
            if i < len(gaps):
                gaps[i] = max(gaps[i], _longest(text) + 5)
            else:
                tail = max(tail, _longest(text) + 4)
        elif kind == "msg":
            i, j = sorted((col[a], col[b]))
            need = _longest(text) + 4 - sum(gaps[i:j])
            if need > 0:
                gaps[j - 1] += need
    xs = [span[0] // 2 + 2]
    for g in gaps:
        xs.append(xs[-1] + g)
    width = xs[-1] + max(span[-1] // 2 + 3, tail)
    if width > cols:
        raise TooWide()

    def blank():
        row = [" "] * width
        for xx in xs:
            row[xx] = "│"
        return row

    def put(row, at, text):
        for k, ch in enumerate(text):
            if 0 <= at + k < len(row):
                row[at + k] = ch

    out = []
    height = max(len(n) for n in names)
    for k in range(height + 2):                     # header boxes, then the lifelines start
        row = [" "] * width
        for i, name in enumerate(names):
            w = span[i] + 2
            left = xs[i] - w // 2 - 1
            if k == 0:
                text = "┌" + "─" * w + "┐"
            elif k == height + 1:
                text = "└" + "─" * (xs[i] - left - 1) + "┬" + "─" * (w - xs[i] + left) + "┘"
            else:
                text = "│ " + (name[k - 1] if k - 1 < len(name) else "").center(w - 2) + " │"
            put(row, left, text)
        out.append(row)
    for kind, a, b, text, dashed in steps:
        if kind == "block":
            row = [" "] * width
            head = " ".join(text)
            put(row, 0, f"┄┄ {head} " + "┄" * max(0, width - len(head) - 4))
            out.append(row)
            continue
        x0 = xs[col[a]]
        for t in text:
            row = blank()
            put(row, x0 + 2 if kind != "msg" or a == b else min(x0, xs[col[b]]) + 2, f"[{t}]" if kind == "note" else t)
            out.append(row)
        if kind == "note":
            continue
        if a == b:
            r2, r3 = blank(), blank()
            put(r2, x0, "├──┐")
            put(r3, x0, "│◀─┘")
            out += [r2, r3]
        else:
            x1 = xs[col[b]]
            lo, hi = min(x0, x1), max(x0, x1)
            r2 = blank()
            line = ("╌" if dashed else "─") * (hi - lo - 1)
            line = line[:-1] + "▶" if x1 > x0 else "◀" + line[1:]
            put(r2, lo + 1, line)
            out.append(r2)
    out.append(blank())
    return [_tint("".join(r).rstrip()) for r in out]


def _wrap(text, n):
    lines, cur = [], ""
    for w in text.split():
        if cur and len(cur) + 1 + len(w) > n:
            lines.append(cur)
            cur = w
        else:
            cur = f"{cur} {w}".strip()
    return lines + [cur] if cur or not lines else lines


def _longest(lines):
    return max(len(l) for l in lines)
