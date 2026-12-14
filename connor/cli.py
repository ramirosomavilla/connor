"""connor: talk to a coding agent hands-free.

Listens on the mic, cuts each phrase after a pause, transcribes it locally (whisper.cpp),
sends it to the agent in the current folder, reads a short spoken answer aloud (the details, tables
and diagrams are shown in the terminal), and listens again.
You can also type (or paste commands and links) at any time. Say "pausa"/"pause" to stop the mic
until Enter; "terminar"/"stop listening" to quit. Claude Code's permission prompts are asked aloud:
answer yes, no or always, by voice or keyboard. Ask it to go back to an earlier session by topic.
While it talks or works, say "Connor" to make it stop talking and listen, or "Connor, pará" /
"Connor, stop" (or press Esc, or type "stop") to also stop what the agent is doing. While it talks,
a bare "pará" / "esperá" also cuts it, and any key cuts the reading. Tab (or /vista) switches between
Connor's view and the raw Claude session. With several Connors running, only the one with the mic
listens and talks; /mic takes it.
"""
import atexit
import argparse
import os
import re
import signal
import sys
import threading
import time

from . import awake, bootstrap, instances, listen, mascot, render, reply, speech, ui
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


def permission_prompt(inputs, lang):
    """Ask the user (voice or keyboard) whether Claude may run a tool."""
    def handler(req):
        try:
            return _ask(req)
        finally:
            ui.presence.asking = False

    def _ask(req):
        tool = req.get("display_name") or req.get("tool_name") or "a tool"
        inp = req.get("input") or {}
        detail = inp.get("command") or inp.get("file_path") or inp.get("url") or inp.get("pattern") or ""
        what = req.get("description") or inp.get("description") or ""
        ui.presence.question = f"{tool}: {detail}" if detail else tool
        ui.presence.asking = True
        ui.dock.print(f"\n{RED}? Claude wants to use {tool}{RST} {detail}\n  {DIM}{what}{RST}\n"
              f"  {BOLD}yes / no / always{RST} — say it or type it; anything else is passed to Claude as a no")
        with_what, bare = ASK[lang[0]]
        proc = speech.speak(with_what.format(tool=tool, what=what) if what else bare.format(tool=tool))
        kind, text = inputs.next(after=proc)
        if kind == "voice":
            you(text)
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


def you(text):
    """What the user said, in both views."""
    ui.dock.log(f"{BOLD}you:{RST} {text}", f"{BOLD}>{RST} {text}")


def follow_instance():
    """Publish this Connor's state to the instance registry (the dock's own state, folded onto the
    registry's names) and react to the mic moving to another Connor: stop talking, kill whisper."""
    last, had = None, True
    while True:
        time.sleep(0.2)
        try:
            has = instances.has_mic()
            pid, project = instances.holder()
            p = ui.presence
            if project and project == p.project and pid != os.getpid():
                project = f"{project} (pid {pid})"
            p.muted, p.holder = not has, project if pid else ""
            if had and not has:
                speech.stop()
                listen.stop_servers()
            had = has
            now = p.published(speech.is_talking())
            if now and now != last:
                instances.set_state(*now)
                last = now
        except Exception:                 # the registry is a side show: never kill Connor over it
            pass


def take_mic():
    try:
        instances.focus(os.getpid())
        ui.dock.print(f"{DIM}🎙  el micrófono es de este Connor{RST}")
    except LookupError as e:
        ui.dock.print(f"{DIM}connor: {e}{RST}")


def keep_company(voice, lang):
    """During a long turn with nothing said, drop a short "still on it" now and then (fewer as it goes)."""
    quiet_since, said = time.time(), 0
    while True:
        time.sleep(1)
        busy = ui.presence.busy
        if not busy or ui.presence.asking or voice.busy():
            quiet_since = time.time()
            if not busy:
                said = 0
            continue
        if said < 3 and time.time() - quiet_since > 20 + 15 * said:
            voice.still(lang[0])
            said += 1
            quiet_since = time.time()


def present(text, lang):
    """Print an agent's reply (the spoken part, then the rendered detail) and return what to read aloud."""
    r = reply.split(text)
    shown = render.show(r)
    if shown or (text or "").strip():
        ui.dock.log(shown or None, ui.claude_text(text) if (text or "").strip() else None)
    return reply.to_say(r, speech.language(r.spoken) if r.spoken else lang, speech._pick)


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
    listen.start_servers()                # lazily: each whisper-server starts when first needed
    atexit.register(listen.stop_servers)
    speech.prepare()
    for sig in (signal.SIGTERM, signal.SIGHUP):               # run the cleanup below: the dock shrinks,
        signal.signal(sig, lambda *_: sys.exit(0))            # whisper and the registry entry go away
    full_cwd = getattr(agent, "cwd", None) or os.getcwd()
    instances.register(agent="command" if command else args.agent, session=agent.session, cwd=full_cwd)
    ui.presence.project = os.path.basename(os.path.normpath(full_cwd))
    home, cwd = os.path.expanduser("~"), full_cwd
    if cwd == home or cwd.startswith(home + os.sep):
        cwd = "~" + cwd[len(home):]
    ui.dock.setup(mascot.load(), [                            # the terminal's scroll region until closed
        f"{BOLD}connor{RST} · {command or args.agent} · {cwd}", "",
        "Hablá o escribí cuando quieras.",
        f"{DIM}«pausa» pausa el mic · «stop listening»/Ctrl+C sale{RST}",
        f"{DIM}Para interrumpirlo: «Connor» o cualquier tecla.{RST}",
        f"{DIM}Para frenar al agente: «Connor, pará» o Esc.{RST}",
        f"{DIM}Tab: vista Connor / Claude · /mic toma el micrófono{RST}"])
    inputs = Inputs()
    lang = ["es" if listen.LANG == "es" else "en"]       # language of the last thing the user said
    agent.permission_handler = permission_prompt(inputs, lang)
    voice = speech.Speaker()
    agent.on_narration = voice.aside

    def on_wake(cmd, rest):
        speech.stop()
        if cmd == "stop":
            if ui.presence.busy and not ui.presence.asking:
                if agent.interrupt():
                    ui.presence.stopping = True
                else:
                    ui.dock.print(f"{DIM}this agent cannot be stopped mid-turn{RST}")
        elif cmd == "say":
            if ui.presence.busy:
                ui.dock.print(f"{DIM}↳ next: {rest}{RST}")
            inputs.inject(rest)

    def on_key(key):
        if key == "esc":                  # like Esc in Claude Code: cut everything
            on_wake("stop", "")
        elif key == "tab":                # switch the view; the reading goes on
            ui.dock.toggle_view()
        else:                             # typing: stop reading aloud at the first keystroke
            speech.stop()

    def on_command(cmd):
        if cmd == "mic":
            take_mic()
        else:
            ui.dock.toggle_view()

    inputs.on_wake = on_wake
    inputs.on_key = on_key
    inputs.on_command = on_command
    inputs.watch(True)
    threading.Thread(target=keep_company, args=(voice, lang), daemon=True).start()
    threading.Thread(target=follow_instance, daemon=True).start()
    reading = None
    try:
        while True:
            kind, text = inputs.next(after=reading)
            reading = None
            if kind == "voice":
                you(text)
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
            ui.presence.busy, ui.presence.since = True, time.time()
            try:
                answer = agent.ask(text)
                if agent.switch_to:
                    voice.reply(present(answer, lang[0]), wait=True)
                    target = agent.switch_to
                    ui.dock.print(f"{DIM}↪ switching to session {target}…{RST}")
                    answer = agent.switch(target)
                    ui.dock.print(f"{DIM}↪ now in session {target} · {agent.cwd}{RST}")
            finally:
                ui.presence.busy = ui.presence.stopping = False
                where = getattr(agent, "cwd", None) or os.getcwd()
                instances.update(session=agent.session, cwd=where)
                ui.presence.project = os.path.basename(os.path.normpath(where))
            reading = voice.reply(present(answer, lang[0]))
    except KeyboardInterrupt:
        pass
    finally:
        ui.dock.close()
        speech.stop()
        inputs.close()
        listen.stop_servers()
        instances.unregister()
        agent.close()
        hint = agent.resume_hint()
        if hint:
            print(f"\n{DIM}session saved — continue it with: {hint}{RST}")
        sys.stdout.flush()
        os._exit(0)     # the keyboard thread is blocked reading stdin; don't wait for it


def main():
    if len(sys.argv) > 1 and sys.argv[1] in instances.COMMANDS:
        return sys.exit(instances.main(sys.argv[1:]))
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
                                        "`connor instances`, `connor focus <pid|session|project>`, "
                                        "`connor speed <0.5|1|1.5> [<pid>]` (several Connors at once), "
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
