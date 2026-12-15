"""Several Connors at once: a registry of running instances and one shared choice of who has the mic.

Each running Connor writes ~/.local/state/connor/instances/<pid>.json (who it is, where it runs,
what it is doing) and refreshes it on every state change and every few seconds. One file,
~/.local/state/connor/control.json, says which instance has the mic and how fast each one talks:

    {"active_pid": 4242, "speed": {"default": 1.0, "4242": 1.5}, "updated": 1765000000.0}

Only the instance with the mic listens and talks aloud; the others stay quiet (typing still works)
until they get it. A new instance takes the mic when it starts. `active_pid` 0 means nobody has it;
a missing or dead `active_pid` falls back to the most recently started live instance.
Every write is atomic (temp file + rename), so readers (the Orca plugin, other instances) never see
half a file.

  connor instances [--json]           list running instances
  connor focus <pid|session|project>  give that instance the mic ("none" mutes all)
  connor speed <0.5|1|1.5> [<pid>]    reply speed, for one instance or (no pid) for all
"""
import atexit
import contextlib
import json
import os
import sys
import tempfile
import threading
import time

STATES = ("listening", "hearing", "working", "speaking", "paused", "asking")
HEARTBEAT = 3.0          # seconds between refreshes of this instance's file
STALE_AFTER = 30.0       # a file not refreshed for this long belongs to a dead or reused pid
MIN_SPEED, MAX_SPEED = 0.25, 3.0

_me = None               # this process's record once register() ran
_lock = threading.Lock()
_beat = None


def state_dir():
    return os.path.expanduser(os.environ.get("CONNOR_STATE_DIR") or "~/.local/state/connor")


def _instances_dir():
    return os.path.join(state_dir(), "instances")


def _control_path():
    return os.path.join(state_dir(), "control.json")


def _write_json(path, data):
    """Write atomically: readers see the old file or the new one, never a partial one."""
    folder = os.path.dirname(path)
    os.makedirs(folder, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".tmp-", suffix=".json", dir=folder)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=1)
        os.replace(tmp, path)
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(tmp)
        raise


def _read_json(path):
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else None
    except (OSError, ValueError):
        return None


@contextlib.contextmanager
def _control_lock():
    """Serialize read-modify-write of control.json between Connor processes."""
    os.makedirs(state_dir(), exist_ok=True)
    try:
        import fcntl
    except ImportError:              # not on Windows; the atomic rename still keeps the file whole
        yield
        return
    with open(os.path.join(state_dir(), ".control.lock"), "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(lock, fcntl.LOCK_UN)


def alive(pid):
    try:
        os.kill(int(pid), 0)
    except ProcessLookupError:
        return False
    except PermissionError:          # exists, owned by someone else
        return True
    except (OSError, ValueError, TypeError):
        return False
    return True


# ---------------------------------------------------------------- control.json

def read_control():
    data = _read_json(_control_path()) or {}
    speed = data.get("speed") if isinstance(data.get("speed"), dict) else {}
    return {"active_pid": data.get("active_pid"), "speed": speed, "updated": data.get("updated")}


def _change_control(fn):
    with _control_lock():
        control = read_control()
        fn(control)
        control["updated"] = time.time()
        _write_json(_control_path(), control)
    _mic_cache.clear()
    _holder[0] = 0.0
    return control


def _mic_owner(control, live):
    """Pid that has the mic: the chosen one if it is alive, 0 if all are muted, else the newest."""
    active = control.get("active_pid")
    if active == 0:
        return 0
    pids = {r["pid"] for r in live}
    if active in pids:
        return active
    newest = max(live, key=lambda r: r.get("started") or 0, default=None)
    return newest["pid"] if newest else None


def _speed_of(control, pid):
    speeds = control.get("speed") or {}
    value = speeds.get(str(pid), speeds.get("default", 1.0))
    try:
        return min(MAX_SPEED, max(MIN_SPEED, float(value)))
    except (TypeError, ValueError):
        return 1.0


# ---------------------------------------------------------------- registry

def _path(pid):
    return os.path.join(_instances_dir(), f"{pid}.json")


def _project(cwd):
    return os.path.basename(os.path.normpath(cwd)) if cwd else ""


def _orca_env():
    """Where this instance runs inside Orca, so the plugin can jump to its terminal."""
    keys = {"terminal": "ORCA_TERMINAL_HANDLE", "workspace": "ORCA_WORKSPACE_ID", "pane": "ORCA_PANE_KEY"}
    found = {k: os.environ[v] for k, v in keys.items() if os.environ.get(v)}
    return found or None


def live_instances(clean=True):
    """Records of running instances, newest first. Removes files of dead or silent pids."""
    found = []
    try:
        names = os.listdir(_instances_dir())
    except OSError:
        return found
    now = time.time()
    for name in names:
        if not name.endswith(".json") or name.startswith("."):
            continue
        path = os.path.join(_instances_dir(), name)
        rec = _read_json(path)
        stale = (not rec or not isinstance(rec.get("pid"), int) or not alive(rec["pid"])
                 or now - (rec.get("updated") or 0) > STALE_AFTER)
        if stale:
            if clean and (not rec or rec.get("pid") != os.getpid()):
                with contextlib.suppress(OSError):
                    os.unlink(path)
            continue
        found.append(rec)
    found.sort(key=lambda r: r.get("started") or 0, reverse=True)
    return found


def list_instances(clean=True):
    """Live instances, each with `has_mic` and `speed` resolved from control.json."""
    live = live_instances(clean)
    control = read_control()
    owner = _mic_owner(control, live)
    for rec in live:
        rec["has_mic"] = rec["pid"] == owner
        rec["speed"] = _speed_of(control, rec["pid"])
    return live


def _save():
    with _lock:
        if _me is None:
            return
        _me["updated"] = time.time()
        _write_json(_path(_me["pid"]), _me)


def _heartbeat():
    while _me is not None:
        time.sleep(HEARTBEAT)
        with contextlib.suppress(Exception):
            _save()


def register(agent="claude", session=None, cwd=None, take_mic=True):
    """Announce this process as a running Connor. Takes the mic unless take_mic=False.
    Starts a background refresh and removes the file at exit. Returns the record."""
    global _me, _beat
    now = time.time()
    cwd = os.path.abspath(cwd or os.getcwd())
    with _lock:
        _me = {"pid": os.getpid(), "session": session, "agent": agent, "cwd": cwd,
               "project": _project(cwd), "state": "listening", "step": "", "state_since": now,
               "started": now, "updated": now, "orca": _orca_env()}
    _save()

    def start(c):
        speeds = c["speed"] = dict(c.get("speed") or {})
        if "last" in speeds:                  # a restarted Connor keeps the speed last chosen for one
            speeds[str(os.getpid())] = speeds["last"]
        if take_mic:
            c["active_pid"] = os.getpid()
    _change_control(start)
    live_instances()                          # sweep files left by crashed instances
    if _beat is None:
        atexit.register(unregister)
    if _beat is None or not _beat.is_alive():
        _beat = threading.Thread(target=_heartbeat, name="connor-instances", daemon=True)
        _beat.start()
    return dict(_me)


def update(**fields):
    """Change fields of this instance's record (e.g. session=..., cwd=... after a switch)."""
    if _me is None:
        return
    with _lock:
        if "cwd" in fields and fields["cwd"]:
            fields["cwd"] = os.path.abspath(fields["cwd"])
            fields.setdefault("project", _project(fields["cwd"]))
        _me.update({k: v for k, v in fields.items() if k not in ("pid", "started")})
    _save()


def set_state(state, step=None):
    """Record what this instance is doing now: one of STATES, plus an optional step text."""
    if _me is None:
        return
    with _lock:
        if state != _me.get("state"):
            _me["state"], _me["state_since"] = state, time.time()
        if step is not None or state != "working":
            _me["step"] = (step or "")[:200]
    _save()


def unregister():
    global _me
    if _me is None:
        return
    pid = _me["pid"]
    with _lock:
        _me = None
    with contextlib.suppress(OSError):
        os.unlink(_path(pid))
    with contextlib.suppress(OSError):
        if read_control().get("active_pid") == pid:      # hand the mic to the newest one left
            _change_control(lambda c: c.update(active_pid=None))


_mic_cache = {}          # pid -> (checked_at, answer): the mic thread asks on every audio frame
MIC_CACHE = 0.5


def has_mic(pid=None):
    """Whether this instance (or pid) may listen and talk aloud. True when not registered.
    Cheap to call often: the answer is cached for half a second."""
    mine = _me["pid"] if _me else None
    pid = pid or mine
    if pid is None:
        return True
    if pid == mine:                  # same answer as holder(), which the dock shows
        return holder()[0] == pid
    hit = _mic_cache.get(pid)
    if hit and time.time() - hit[0] < MIC_CACHE:
        return hit[1]
    live = live_instances(clean=False)
    if _me is not None and pid == _me["pid"] and not any(r["pid"] == pid for r in live):
        live.append(dict(_me))
    answer = _mic_owner(read_control(), live) == pid
    _mic_cache[pid] = (time.time(), answer)
    return answer


_holder = [0.0, None, ""]     # checked_at, pid with the mic, its project


def holder():
    """(pid, project) of the instance that has the mic: (0, "") when every Connor is muted, (None, "")
    when none runs. Cached like has_mic(): the terminal dock asks on every frame."""
    now = time.time()
    if now - _holder[0] < MIC_CACHE:
        return _holder[1], _holder[2]
    live = live_instances(clean=False)
    if _me is not None and not any(r["pid"] == _me["pid"] for r in live):
        live.append(dict(_me))
    pid = _mic_owner(read_control(), live)
    project = next((r.get("project") or "" for r in live if r["pid"] == pid), "")
    _holder[:] = [now, pid, project]
    return pid, project


def me():
    """This process's pid once registered, else None."""
    return _me["pid"] if _me else None


def speed(pid=None):
    """Reply speed multiplier for this instance (or pid): 1.0 normal, 0.5 slow, 1.5 fast."""
    pid = pid or (_me["pid"] if _me else None)
    return _speed_of(read_control(), pid)


def rate(base):
    """Words per minute for the TTS: `base` (CONNOR_RATE) times this instance's speed."""
    return str(max(60, int(round(float(base) * speed()))))


# ---------------------------------------------------------------- control commands

def resolve(ref, live=None):
    """Pid of the instance a reference names: pid, session id (or its prefix), or project name."""
    live = list_instances() if live is None else live
    ref = str(ref).strip()
    if ref.isdigit() and any(r["pid"] == int(ref) for r in live):
        return int(ref)
    low = ref.lower()
    for test in (lambda r: (r.get("session") or "") == ref,
                 lambda r: len(ref) >= 4 and (r.get("session") or "").startswith(ref),
                 lambda r: (r.get("project") or "").lower() == low):
        hits = [r["pid"] for r in live if test(r)]
        if hits:
            return hits[0]
    return None


def focus(ref):
    """Give the mic to one instance (pid, session or project); None/"none" mutes all. Returns the pid."""
    if ref is None or str(ref).lower() in ("none", "0", "nadie", "off"):
        _change_control(lambda c: c.update(active_pid=0))
        return 0
    pid = resolve(ref)
    if pid is None:
        raise LookupError(f"no running Connor matches {ref!r}")
    _change_control(lambda c: c.update(active_pid=pid))
    return pid


def parse_speed(value):
    value = float(str(value).strip().lower().rstrip("x"))
    if not MIN_SPEED <= value <= MAX_SPEED:
        raise ValueError(f"speed must be between {MIN_SPEED} and {MAX_SPEED}")
    return value


def set_speed(value, ref=None):
    """Set the reply speed of one instance, or the default for all (which clears per-instance ones)."""
    value = parse_speed(value)
    pid = None
    if ref is not None:
        pid = resolve(ref)
        if pid is None:
            raise LookupError(f"no running Connor matches {ref!r}")

    def change(c):
        speeds = dict(c.get("speed") or {})
        if pid is None:
            speeds = {"default": value}
        else:
            speeds[str(pid)] = speeds["last"] = value
        live = {str(r["pid"]) for r in live_instances(clean=False)}
        c["speed"] = {k: v for k, v in speeds.items() if k in ("default", "last") or k in live}
    _change_control(change)
    return pid, value


# ---------------------------------------------------------------- CLI

LABELS = {"listening": "listening", "hearing": "hearing you", "working": "working",
          "speaking": "speaking", "paused": "paused", "asking": "asking you"}


def cmd_instances(argv):
    """`connor instances [--json]`"""
    live = list_instances()
    if "--json" in argv:
        control = read_control()
        print(json.dumps({"instances": live, "active_pid": _mic_owner(control, live),
                          "speed": control.get("speed") or {}}, ensure_ascii=False, indent=1))
        return 0
    if not live:
        print("no Connor running")
        return 0
    for r in live:
        mic = "* mic" if r["has_mic"] else "     "
        session = (r.get("session") or "-")[:8]
        state = LABELS.get(r.get("state"), r.get("state") or "?")
        step = f" · {r['step']}" if r.get("step") else ""
        print(f"{mic}  {r['pid']:>6}  {r.get('project') or '?':<20} {session:<8}  {r.get('agent') or '?':<7}"
              f" {state} · {r['speed']:g}x{step}")
    return 0


def cmd_focus(argv):
    """`connor focus <pid|session|project|none>`"""
    if not argv:
        print("usage: connor focus <pid|session|project|none>", file=sys.stderr)
        return 2
    try:
        pid = focus(argv[0])
    except LookupError as e:
        print(f"connor: {e}", file=sys.stderr)
        return 1
    print("mic muted for every Connor" if pid == 0 else f"mic → {pid}")
    return 0


def cmd_speed(argv):
    """`connor speed <0.5|1|1.5> [<pid|session|project>]`"""
    if not argv:
        print("usage: connor speed <0.5|1|1.5> [<pid|session|project>]", file=sys.stderr)
        return 2
    try:
        pid, value = set_speed(argv[0], argv[1] if len(argv) > 1 else None)
    except (LookupError, ValueError) as e:
        print(f"connor: {e}", file=sys.stderr)
        return 1
    print(f"speed {value:g}x for " + (str(pid) if pid else "every Connor"))
    return 0


COMMANDS = {"instances": cmd_instances, "focus": cmd_focus, "speed": cmd_speed}


def main(argv):
    """Dispatch `instances|focus|speed ...` (argv without the program name). Returns an exit code."""
    if not argv or argv[0] not in COMMANDS:
        print(__doc__.strip().split("\n\n")[-1], file=sys.stderr)
        return 2
    return COMMANDS[argv[0]](argv[1:])


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
