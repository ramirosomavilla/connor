"""Connor's face: a blond guy drawn by hand, as half-block pixel art (two pixels per terminal cell).

CONNOR_MASCOT=github uses the user's GitHub avatar instead: it is cropped to the face and shrunk with `sips` to BMPs parsed here (stdlib only), then kept
as small colour grids in ~/.local/share/connor/mascot.json: the first run costs ~0.8 s, later ones
read the cache, refreshed in the background weekly or when the GitHub login changes. Offline, without
sips or without a login, the drawn face is used and nothing is cached, so the next start tries again.
Expressions only touch the free corners and the lower middle of the face, so they work on any avatar;
the drawn face also opens its mouth and dims its lenses. CONNOR_MASCOT=0 turns faces off.
"""
import json
import os
import platform
import re
import shutil
import struct
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request

CACHE = os.path.expanduser("~/.local/share/connor/mascot.json")
SIZES = (16, 10)                 # banner (16 cols x 8 rows) and dock (10 cols x 5 rows)
REFRESH = 7 * 86400
LOGIN = re.compile(r"^[A-Za-z0-9-]{1,39}$")

GREEN, CYAN, AMBER, VIOLET, RED, GREY = ((80, 200, 120), (60, 190, 230), (240, 180, 40), (180, 130, 255),
                                         (240, 80, 80), (130, 130, 130))


def enabled():
    return os.environ.get("CONNOR_MASCOT") != "0"


def avatar():
    """The face is the user's GitHub avatar instead of the drawn one."""
    return os.environ.get("CONNOR_MASCOT") == "github"


def login():
    """The GitHub login whose avatar is the face: CONNOR_GITHUB_USER, gh's account, git's github.user."""
    candidates = [lambda: os.environ.get("CONNOR_GITHUB_USER", "")]
    if shutil.which("gh"):
        candidates.append(lambda: _run(["gh", "api", "user", "--jq", ".login"], 3))
    candidates.append(lambda: _run(["git", "config", "github.user"], 3))
    for get in candidates:
        user = get().strip()
        if LOGIN.match(user):
            return user
    return None


def _run(cmd, timeout):
    try:
        return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout).stdout
    except (OSError, subprocess.SubprocessError):
        return ""


def parse_bmp(data):
    """Rows of (r, g, b) from an uncompressed 24/32-bit BMP (what `sips -s format bmp` writes)."""
    if data[:2] != b"BM":
        raise ValueError("not a BMP")
    offset = struct.unpack_from("<I", data, 10)[0]
    width, height = struct.unpack_from("<ii", data, 18)
    bpp, compression = struct.unpack_from("<HI", data, 28)
    if bpp not in (24, 32) or compression not in (0, 3):
        raise ValueError(f"unsupported BMP ({bpp} bpp, compression {compression})")
    step, stride = bpp // 8, (width * bpp // 8 + 3) & ~3          # rows are padded to 4 bytes
    rows = [[tuple(data[offset + y * stride + x * step + 2 - c] for c in range(3)) for x in range(width)]
            for y in range(abs(height))]                           # pixels are stored BGR
    return rows[::-1] if height > 0 else rows                      # positive height: bottom-up


def vivid(grid, k=1.35):
    """More saturation: shrunk photos turn grey and muddy."""
    return [[tuple(max(0, min(255, int(sum(p) / 3 + (v - sum(p) / 3) * k))) for v in p) for p in row]
            for row in grid]


def circle(grid):
    """Clear the corners (None = terminal background): a round face, and free corners for state badges."""
    c, r = (len(grid) - 1) / 2, len(grid) / 2 + 0.4
    return [[p if (x - c) ** 2 + (y - c) ** 2 <= r * r else None for x, p in enumerate(row)]
            for y, row in enumerate(grid)]


def fetch(user):
    """{size: grid} of the user's avatar cropped to the face, or None (offline, no sips)."""
    if not shutil.which("sips"):
        return None
    tmp = tempfile.mkdtemp(prefix="connor-avatar-")
    src, crop = os.path.join(tmp, "avatar"), os.path.join(tmp, "crop.bmp")
    try:
        req = urllib.request.Request(f"https://github.com/{user}.png?size=128", headers={"User-Agent": "connor"})
        with urllib.request.urlopen(req, timeout=4) as r, open(src, "wb") as f:
            f.write(r.read())
        # 72 % of the 128 px avatar, centred and a bit low: the face, not the background
        _sips(["-c", "92", "92", "--cropOffset", "34", "18", src, "--out", crop])
        grids = {}
        for n in SIZES:
            out = os.path.join(tmp, f"{n}.bmp")
            _sips(["-z", str(n), str(n), crop, "--out", out])
            with open(out, "rb") as f:
                grids[n] = circle(vivid(parse_bmp(f.read())))
        return grids
    except Exception:
        return None
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def _sips(args):
    subprocess.run(["sips", "-s", "format", "bmp"] + args, check=True, capture_output=True, timeout=10)


def _save(user, grids):
    os.makedirs(os.path.dirname(CACHE), exist_ok=True)
    with open(CACHE + ".part", "w") as f:
        json.dump(dict({str(n): g for n, g in grids.items()}, user=user), f)
    os.replace(CACHE + ".part", CACHE)


def _cached():
    try:
        with open(CACHE) as f:
            data = json.load(f)
        return data.get("user"), {n: [[tuple(p) if p else None for p in row] for row in data[str(n)]]
                                  for n in SIZES}
    except (OSError, ValueError, KeyError, TypeError):
        return None, None


def _refresh(user=None):
    user = user or login()
    grids = fetch(user) if user else None
    if grids:
        _save(user, grids)


def ensure():
    """Fetch the face once (first run), or refresh a cached one in the background when it is a week old
    or the login changed. Failures are silent: the hand-drawn face is used."""
    if not avatar():
        return
    user, grids = _cached()
    if grids is None:
        _refresh()
        return

    def check():
        now = login()
        stale = time.time() - os.path.getmtime(CACHE) > REFRESH
        if now and (stale or now != user):
            _refresh(now)
    threading.Thread(target=check, daemon=True).start()


def load():
    """Connor's Face, or None when faces are turned off."""
    if not enabled():
        return None
    _, grids = _cached() if avatar() else (None, None)
    return Face(grids) if grids else Face({n: _from_map(DRAWN[n]) for n in SIZES}, drawn=True)


# The drawn face, a blond guy with a quiff, sunglasses and a half smile: Y/y hair, s skin, G lenses,
# w their shine, m mouth, C shirt. The corners stay free for the state badges.
DRAWN = {16: """
................
.......YYYYYy...
.....YYYYYYYYy..
...YYYYYYYYYYY..
..YYYYYYYYYYYY..
..YYsssssssssY..
..Ysssssssssss..
.GGGGGGGGGGGGGG.
..GwGGGssGwGGG..
..GGGGGssGGGGG..
..ssssssssssss..
..ssssssssssss..
...sssssmmmms...
....ssssssss....
..CCCCssssCCCC..
.CCCCCCCCCCCCC..
""".split(), 10: """
....YYYy..
..YYYYYYy.
.YYYYYYYY.
.YssssssY.
GGGGGGGGGG
.GwGssGwG.
.ssssssss.
..sssmmms.
..CCssCC..
.CCCCCCC..
""".split()}
PALETTE = {".": None, "Y": (250, 206, 84), "y": (255, 232, 150), "s": (247, 204, 172), "G": (22, 22, 28),
           "w": (255, 255, 255), "m": (120, 60, 60), "C": (90, 110, 250), "b": (22, 22, 28),
           "o": (60, 20, 30), "t": (200, 80, 90)}


def _from_map(rows):
    return [[PALETTE[c] for c in row] for row in rows]


class Face:
    """The face at each size; `drawn` when it is the hand-drawn one (eyes and mouth at known places)."""

    def __init__(self, grids, drawn=False):
        self.grids, self.drawn = grids, drawn

    def lines(self, size, state="", tick=0):
        """Terminal lines (size cols x size/2 rows) of the face as it looks in `state` at `tick`."""
        if self.drawn:
            rows = DRAWN[size]
            if state == "speaking" and (tick // 3) % 2:           # open mouth: dark inside, red below
                rows = [r.replace("m", "o") for r in rows]
                y = max(i for i, r in enumerate(rows) if "o" in r)
                rows[y + 1] = "".join("t" if a == "o" and b != "." else b for a, b in zip(rows[y], rows[y + 1]))
            elif state == "paused":                               # the lenses lose their shine
                rows = [r.replace("w", "b") for r in rows]
            return render(frame(_from_map(rows), state, tick, jaw=False))
        return render(frame(self.grids[size], state, tick))


def frame(grid, state, tick, jaw=True):
    """The face in a state, with changes that need no landmarks; tick counts 120 ms dock frames."""
    n = len(grid)
    g = [row[:] for row in grid]
    if state == "speaking" and jaw and (tick // 3) % 2:
        my = int(n * 0.72)                    # jaw drop: the middle 40 % of columns shift down a pixel
        for x in range(int(n * 0.3), n - int(n * 0.3)):
            col = [g[y][x] for y in range(n)]
            for y in range(n - 1, my, -1):
                g[y][x] = col[y - 1] if col[y] is not None else None
            g[my][x] = None if col[my] is None else tuple(int(v * 0.3) for v in col[my])
    elif state == "paused":
        g = [[None if p is None else (sum(p) // 6 + 20,) * 3 for p in row] for row in g]
    elif state in ("thinking", "working", "transcribing"):        # thought dots, one by one, top right
        for x, y in [(n - 1, 2), (n - 2, 1), (n - 1, 0)][: (tick // 3) % 4]:
            g[y][x] = AMBER
    elif state in ("hearing", "listening") and (state == "hearing" or (tick // 8) % 2):
        for x, y in [(n - 1, n - 3), (n - 1, n - 2), (n - 2, n - 1)]:   # sound, bottom right
            g[y][x] = CYAN if state == "hearing" else GREEN
    elif state == "asking" and (tick // 4) % 2:
        for x, y in [(n - 1, 0), (n - 1, 1), (n - 2, 0)]:
            g[y][x] = RED
    return g


def render(grid):
    """Half-block lines: the top pixel is the foreground of "▀", the bottom one its background;
    None pixels show the terminal's own background."""
    lines = []
    for y in range(0, len(grid) - 1, 2):
        cells = []
        for top, bot in zip(grid[y], grid[y + 1]):
            if top and bot:
                cells.append(f"\033[0;{sgr(top)};{sgr(bot, 48)}m▀")
            elif top or bot:
                cells.append(f"\033[0;{sgr(top or bot)}m{'▀' if top else '▄'}")
            else:
                cells.append("\033[0m ")
        lines.append("".join(cells) + "\033[0m")
    return lines


_truecolor = None


def truecolor():
    global _truecolor
    if _truecolor is None:
        term = os.environ.get("TERM_PROGRAM", "")
        _truecolor = (os.environ.get("COLORTERM") in ("truecolor", "24bit")
                      or term in ("iTerm.app", "vscode", "WezTerm", "ghostty", "Orca")
                      or (term == "Apple_Terminal" and sys.platform == "darwin"
                          and int((platform.mac_ver()[0] or "0").split(".")[0]) >= 26))
    return _truecolor


def sgr(rgb, ground=38):
    """SGR parameters for a colour (38 foreground, 48 background), 24-bit or the nearest of 256."""
    if truecolor():
        return "%d;2;%d;%d;%d" % ((ground,) + tuple(rgb))
    r, g, b = (round(v / 255 * 5) for v in rgb)
    return f"{ground};5;{16 + 36 * r + 6 * g + b}"
