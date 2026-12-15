"""Find past Claude Code sessions by topic.

  connor sessions [keywords...]   best matches (or the most recent ones), one block per session

Reads the transcripts Claude Code keeps in ~/.claude/projects/<folder>/<session-id>.jsonl.
"""
import glob
import json
import os
import re
import sys
import time
import unicodedata

ROOT = os.path.join(os.path.expanduser(os.environ.get("CLAUDE_CONFIG_DIR", "~/.claude")), "projects")
UUID = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")
STOP = {"the", "and", "where", "about", "session", "sesion", "sesiones", "that", "with", "talked", "hablamos",
        "donde", "que", "del", "las", "los", "una", "uno", "para", "con", "por", "sobre", "volvamos", "volver",
        "claude", "code", "resumime", "resume", "back", "habiamos", "estabamos"}


def _norm(text):
    text = unicodedata.normalize("NFKD", text.lower())
    return "".join(c for c in text if not unicodedata.combining(c))


def _files():
    return [f for f in glob.glob(os.path.join(ROOT, "*", "*.jsonl")) if UUID.match(os.path.basename(f)[:-6])]


def _scan(path):
    """Session id, folder, title, user prompts and last activity of one transcript."""
    info = {"id": os.path.basename(path)[:-6], "mtime": os.path.getmtime(path), "cwd": None,
            "title": None, "prompts": []}
    ai_title = custom_title = None
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            for line in f:
                if '"custom-title"' in line or '"ai-title"' in line:
                    try:
                        e = json.loads(line)
                    except ValueError:
                        continue
                    custom_title = e.get("customTitle") or custom_title
                    ai_title = e.get("aiTitle") or ai_title
                elif '"type":"user"' in line and '"content":"' in line:
                    try:
                        e = json.loads(line)
                    except ValueError:
                        continue
                    content = (e.get("message") or {}).get("content")
                    if e.get("type") != "user" or e.get("isMeta") or not isinstance(content, str):
                        continue
                    info["cwd"] = info["cwd"] or e.get("cwd")
                    if not content.startswith(("<", "[Connor]")):   # skip command wrappers and Connor's own turns
                        info["prompts"].append(content.split("\n\n[Connor]")[0])   # drop Connor's reminder
    except OSError:
        return None
    info["title"] = custom_title or ai_title
    return info


def cwd_of(session_id):
    """Folder a session ran in, or None."""
    for path in glob.glob(os.path.join(ROOT, "*", f"{session_id}.jsonl")):
        info = _scan(path)
        if info and info["cwd"]:
            return info["cwd"]
    return None


def search(query="", limit=5, exclude=None):
    words = [w for w in re.findall(r"[a-z0-9][a-z0-9_-]{2,}", _norm(query)) if w not in STOP]
    found = []
    for path in _files():
        info = _scan(path)
        if not info or not info["prompts"] or info["id"] == exclude:
            continue
        title, body = _norm(info["title"] or ""), _norm("\n".join(info["prompts"]))
        score = sum(5 * title.count(w) + min(body.count(w), 5) for w in words)
        if words and not score:
            continue
        found.append((score, info["mtime"], info))
    found.sort(key=lambda x: (x[0], x[1]), reverse=True)
    return [info for _, _, info in found[:limit]]


def resolve(ref, exclude=None):
    """A session id as given, or the best match for a topic."""
    if UUID.match(ref):
        return ref
    hits = search(ref, limit=1, exclude=exclude)
    return hits[0]["id"] if hits else None


def _clip(text, n):
    text = " ".join(text.split())
    return text if len(text) <= n else text[: n - 1] + "…"


def main(argv):
    hits = search(" ".join(argv), exclude=os.environ.get("CONNOR_SESSION_ID"))
    if not hits:
        print("no matching sessions")
        return
    for s in hits:
        when = time.strftime("%Y-%m-%d %H:%M", time.localtime(s["mtime"]))
        print(f"{s['id']}  {when}  {s['cwd'] or '?'}")
        if s["title"]:
            print(f"    title: {_clip(s['title'], 100)}")
        print(f"    first: {_clip(s['prompts'][0], 160)}")
        if len(s["prompts"]) > 1:
            print(f"    last:  {_clip(s['prompts'][-1], 160)}")


if __name__ == "__main__":
    main(sys.argv[1:])
