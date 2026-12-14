"""connor: talk to a coding agent hands-free.

Listens on the mic, cuts each phrase after a pause, transcribes it locally (whisper.cpp),
sends it to the agent in the current folder, reads the reply aloud, and listens again.
You can also type (or paste commands and links) at any time. Say "pausa"/"pause" to stop the mic
until Enter; "terminar"/"stop listening" to quit. Claude Code's permission prompts are asked aloud:
answer yes, no or always, by voice or keyboard. Ask it to go back to an earlier session by topic.
While it talks or works, say "Connor" to make it stop talking and listen, or "Connor, pará" /
"Connor, stop" (or type "stop") to also stop what the agent is doing.
"""
import argparse
import os
import re
import sys
import threading
import time

from . import awake, bootstrap, listen, speech, ui
from .inputs import Inputs
from .agents import AGENTS, CommandAgent

BOLD, DIM, RED, RST = "\033[1m", "\033[2m", "\033[31m", "\033[0m"
QUIT = r"(terminar|terminá|salir|chau \w+|stop listening|goodbye|exit)"
PAUSE = r"(pausa|pausá|pausar|pause)"


YES = r"(s[ií]|sip|dale|ok|okay|okey|yes|yeah|yep|y|sure|go ahead|adelante|hacelo|hazlo|permitir|permit[ií]|aprob\w*|allow)"
ALWAYS = r"(siempre|always)"
NO = r"(no|nop|nope|n|deny|neg\w*|cancel\w*|par[aá])"

ASK = {"es": ("Claude quiere usar {tool}: {what}. ¿Lo permito? Decí sí, no, o siempre.",
              "Claude quiere usar {tool}. ¿Lo permito? Decí sí, no, o siempre."),
       "en": ("Claude wants to use {tool}: {what}. Allow it? Say yes, no, or always.",
              "Claude wants to use {tool}. Allow it? Say yes, no, or always.")}


def permission_prompt(inputs, lang, state):
    """Ask the user (voice or keyboard) whether Claude may run a tool."""
    def handler(req):
        state["asking"] = True
        try:
            return _ask(req)
        finally:
            state["asking"] = False

    def _ask(req):
        tool = req.get("display_name") or req.get("tool_name") or "a tool"
        inp = req.get("input") or {}
        detail = inp.get("command") or inp.get("file_path") or inp.get("url") or inp.get("pattern") or ""
        what = req.get("description") or inp.get("description") or ""
        ui.status.print(f"\n{RED}? Claude wants to use {tool}{RST} {detail}\n  {DIM}{what}{RST}\n"
              f"  {BOLD}yes / no / always{RST} — say it or type it; anything else is passed to Claude as a no")
        with_what, bare = ASK[lang[0]]
        proc = speech.speak(with_what.format(tool=tool, what=what) if what else bare.format(tool=tool))
        kind, text = inputs.next(after=proc)
        if kind == "voice":
            print(f"{BOLD}you:{RST} {text}")
        said = text.lower().strip(" .!?¡¿")
        note = f"The user did not allow it and said: {text}"
        if re.match(NO + r"\b", said):
            return "deny", None if re.fullmatch(NO, said) else note
        if re.search(ALWAYS, said):
            return "always", None
        if re.match(YES + r"\b", said):
            return "allow", None
        return "deny", note
    return handler


def keep_company(state, voice, lang):
    """During a long turn with nothing said, drop a short "still on it" now and then (fewer as it goes)."""
    quiet_since, said = time.time(), 0
    while True:
        time.sleep(1)
        if not state["busy"] or state["asking"] or voice.busy():
            quiet_since = time.time()
            if not state["busy"]:
                said = 0
            continue
        if said < 3 and time.time() - quiet_since > 20 + 15 * said:
            voice.still(lang[0])
            said += 1
            quiet_since = time.time()


def converse(args):
    bootstrap.ensure_ready()

    opts = dict(resume=args.resume, cont=args.cont, yolo=args.yolo)
    command = args.command or os.environ.get("CONNOR_COMMAND")
    if command:
        agent = CommandAgent(command, **opts)
    else:
        cls = AGENTS[args.agent]
        if not cls.available():
            sys.exit(f"`{cls.binary}` is not on PATH")
        agent = cls(**opts)

    awake.keep_awake()
    inputs = Inputs()
    lang = ["es" if listen.LANG == "es" else "en"]       # language of the last thing the user said
    state = {"busy": False, "asking": False}
    agent.permission_handler = permission_prompt(inputs, lang, state)
    voice = speech.Speaker()
    agent.on_narration = voice.aside

    def on_wake(cmd, rest):
        speech.stop()
        if cmd == "stop":
            if state["busy"] and not state["asking"]:
                if agent.interrupt():
                    ui.status.set("stopping")
                else:
                    ui.status.print(f"{DIM}this agent cannot be stopped mid-turn{RST}")
        elif cmd == "say":
            if state["busy"]:
                ui.status.print(f"{DIM}↳ next: {rest}{RST}")
            inputs.inject(rest)

    inputs.on_wake = on_wake
    inputs.watch(True)
    threading.Thread(target=keep_company, args=(state, voice, lang), daemon=True).start()
    if sys.stdout.isatty():
        print("\033[H\033[2J\033[3J", end="", flush=True)      # start on a clean screen
    print(f"{BOLD}connor{RST} · {command or args.agent} · {getattr(agent, 'cwd', os.getcwd())}\n"
          f"Talk or type whenever you want. \"pause\" to pause the mic, \"stop listening\" to quit, Ctrl+C to cut.\n"
          f"While it talks or works: \"Connor\" to interrupt, \"Connor, pará\" (or type stop) to stop the agent.\n")
    reading = None
    try:
        while True:
            kind, text = inputs.next(after=reading)
            reading = None
            if kind == "voice":
                print(f"{BOLD}you:{RST} {text}")
            lang[0] = speech.language(text)
            listen.fallback_lang = lang[0]
            said = text.lower().strip(" .!?¡¿")
            if re.fullmatch(QUIT, said):
                break
            if re.fullmatch(PAUSE, said):
                inputs.pause()
                continue
            if kind == "voice":
                voice.ack(lang[0])
            state["busy"] = True
            try:
                reply = agent.ask(text)
                if agent.switch_to:
                    voice.reply(reply, wait=True)
                    target = agent.switch_to
                    ui.status.print(f"{DIM}↪ switching to session {target}…{RST}")
                    reply = agent.switch(target)
                    ui.status.print(f"{DIM}↪ now in session {target} · {agent.cwd}{RST}")
            finally:
                state["busy"] = False
            reading = voice.reply(reply)
    except KeyboardInterrupt:
        pass
    finally:
        speech.stop()
        agent.close()
        hint = agent.resume_hint()
        if hint:
            print(f"\n{DIM}session saved — continue it with: {hint}{RST}")
        sys.stdout.flush()
        os._exit(0)     # the keyboard thread is blocked reading stdin; don't wait for it


def main():
    if len(sys.argv) > 1 and sys.argv[1] == "hook":
        from . import hooks
        return hooks.main(sys.argv[2] if len(sys.argv) > 2 else "")
    if len(sys.argv) > 1 and sys.argv[1] in ("setup", "update"):
        return getattr(bootstrap, sys.argv[1])()
    if len(sys.argv) > 1 and sys.argv[1] == "sessions":
        from . import sessions
        return sessions.main(sys.argv[2:])
    if len(sys.argv) > 1 and sys.argv[1] == "say":
        return speech.speak(" ".join(sys.argv[2:]) or sys.stdin.read(), wait=True)

    ap = argparse.ArgumentParser(prog="connor", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter,
                                 epilog="other commands: `connor setup`, `connor update`, `connor say <text>`, "
                                        "`connor sessions [keywords]` (find a past Claude Code session), "
                                        "`connor hook prompt|stop` (Claude Code speaker mode)")
    ap.add_argument("-a", "--agent", choices=sorted(AGENTS), default=os.environ.get("CONNOR_AGENT", "claude"))
    ap.add_argument("--command", help="any CLI that reads the phrase on stdin and prints the reply")
    ap.add_argument("-c", "--continue", dest="cont", action="store_true", help="continue the last session here")
    ap.add_argument("-r", "--resume", help="resume a session: its id, or (Claude) a topic to search for")
    ap.add_argument("--ask", action="store_true",
                    help="ask before each sensitive action (by default the agent runs tools without asking)")
    ap.add_argument("--yolo", action="store_true", help=argparse.SUPPRESS)     # the default now; kept for old scripts
    args = ap.parse_args()
    args.yolo = not args.ask and os.environ.get("CONNOR_ASK") != "1"
    converse(args)


if __name__ == "__main__":
    main()
