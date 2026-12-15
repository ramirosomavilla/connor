"""Claude Code hooks for "speaker mode": read replies aloud in chats where you turn it on.

  connor hook prompt   UserPromptSubmit: stops speech; toggles speaker mode for the session
  connor hook stop     Stop: reads the last reply's spoken summary aloud if the session has speaker mode on

On:  /speak-on, "speaker mode", "modo speaker", "voice on", "activá la voz"
Off: /speak-off, "speaker mode off", "apagá el modo speaker", "voice off", "apagá la voz"
"""
import json
import os
import re
import sys
import time

from . import reply, speech

STATE = os.path.expanduser(os.environ.get("CONNOR_STATE", "~/.local/state/connor/sessions"))

OFF = (r"/speak-off\b|\bvo(z|ice)\s+off\b|\bspeaker\s+mode\s+off\b|\bmodo\s+speaker\s+off\b"
       r"|\b(desactiv\w*|apag\w*)\s+(la\s+)?voz\b"
       r"|\b(desactiv\w*|apag\w*|sac\w*|sal\w*\s+del?)\s+(el\s+)?modo\s+speaker\b"
       r"|\b(turn\w*\s+off|disable\w*)\s+(the\s+)?(speaker\s+mode|voice)\b")
ON = (r"/speak-on\b|\bvo(z|ice)\s+on\b|\bmodo\s+speaker\b|\bspeaker\s+mode\b"
      r"|\b(activ\w*|prend\w*)\s+(la\s+)?voz\b")


def _read():
    try:
        return json.load(sys.stdin)
    except Exception:
        return {}


def _flag(session):
    return os.path.join(STATE, session)


def on_prompt():
    speech.stop_all()
    payload = _read()
    session, prompt = payload.get("session_id"), (payload.get("prompt") or "").lower()
    if not session:
        return
    os.makedirs(STATE, exist_ok=True)
    for name in os.listdir(STATE):                      # forget sessions idle for a week
        p = os.path.join(STATE, name)
        try:
            if time.time() - os.path.getmtime(p) > 7 * 86400:
                os.remove(p)
        except OSError:
            pass
    if re.search(OFF, prompt):
        if os.path.exists(_flag(session)):
            os.remove(_flag(session))
        msg = "Reading replies aloud is now OFF for this session."
    elif re.search(ON, prompt):
        open(_flag(session), "w").close()
        msg = ("Reading replies aloud is now ON for this session (text-to-speech hook). "
               "Only the first two sentences of the first plain-prose paragraph are read: open each reply "
               "with one that answers the question.")
    else:
        return
    print(json.dumps({"hookSpecificOutput": {"hookEventName": "UserPromptSubmit", "additionalContext": msg}}))


def _last_reply(transcript):
    text = None
    try:
        with open(transcript, encoding="utf-8") as f:
            for line in f:
                try:
                    entry = json.loads(line)
                except ValueError:
                    continue
                if entry.get("type") != "assistant":
                    continue
                content = (entry.get("message") or {}).get("content") or []
                parts = [content] if isinstance(content, str) else \
                    [c.get("text", "") for c in content if isinstance(c, dict) and c.get("type") == "text"]
                joined = "\n".join(p for p in parts if p.strip())
                text = joined or text
    except OSError:
        return None
    return text


def on_stop():
    payload = _read()
    session = payload.get("session_id")
    if not session or not os.path.exists(_flag(session)):
        return
    text = payload.get("last_assistant_message") or ""
    if not text and payload.get("transcript_path"):
        text = _last_reply(payload["transcript_path"]) or ""
    speech.speak_detached(reply.split(text, whole=False).spoken)     # no pointer: the user is looking at the reply


def main(event):
    try:
        {"prompt": on_prompt, "stop": on_stop}[event]()
    except Exception:
        pass        # a hook must never break the agent
