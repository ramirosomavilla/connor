"""agent-voice: talk to a coding agent hands-free.

Listens on the mic, cuts each phrase after a pause, transcribes it locally (whisper.cpp),
sends it to the agent in the current folder, reads the reply aloud, and listens again.
Say "pausa"/"pause" to stop listening until Enter; "terminar"/"stop listening" to quit.
"""
import argparse
import os
import re
import shutil
import sys
import tempfile

from . import listen, speech
from .agents import AGENTS, CommandAgent

BOLD, DIM, YEL, RST = "\033[1m", "\033[2m", "\033[33m", "\033[0m"
QUIT = r"(terminar|terminá|salir|chau \w+|stop listening|goodbye|exit)"
PAUSE = r"(pausa|pausá|pausar|pause)"


def converse(args):
    missing = [t for t in ("rec", "whisper-cli") if not shutil.which(t)]
    if missing:
        sys.exit(f"missing {', '.join(missing)}: install sox and whisper-cpp (see README)")
    if not os.path.exists(listen.MODEL):
        sys.exit(f"missing whisper model: {listen.MODEL} (see README, or set AGENT_VOICE_MODEL)")

    opts = dict(resume=args.resume, cont=args.cont, yolo=args.yolo)
    command = args.command or os.environ.get("AGENT_VOICE_COMMAND")
    if command:
        agent = CommandAgent(command, **opts)
    else:
        cls = AGENTS[args.agent]
        if not cls.available():
            sys.exit(f"`{cls.binary}` is not on PATH")
        agent = cls(**opts)

    wav = os.path.join(tempfile.mkdtemp(prefix="agent-voice-"), "utt.wav")
    print(f"{BOLD}agent-voice{RST} · {command or args.agent} · {os.getcwd()}\n"
          f"Talk whenever you want. \"pause\" to pause, \"stop listening\" to quit, Ctrl+C to cut.\n")
    try:
        while True:
            print(f"{YEL}● listening…{RST}", end="\r", flush=True)
            listen.record(wav)
            print(" " * 30, end="\r")
            text = listen.transcribe(wav)
            if not text:
                continue
            print(f"{BOLD}you:{RST} {text}")
            said = text.lower().strip(" .!?¡¿")
            if re.fullmatch(QUIT, said):
                break
            if re.fullmatch(PAUSE, said):
                input(f"{DIM}paused — Enter to resume{RST}")
                continue
            speech.speak(agent.ask(text), wait=True)
    except KeyboardInterrupt:
        pass
    finally:
        speech.stop()
        agent.close()
        hint = agent.resume_hint()
        if hint:
            print(f"\n{DIM}session saved — continue it with: {hint}{RST}")


def main():
    if len(sys.argv) > 1 and sys.argv[1] == "hook":
        from . import hooks
        return hooks.main(sys.argv[2] if len(sys.argv) > 2 else "")
    if len(sys.argv) > 1 and sys.argv[1] == "say":
        return speech.speak(" ".join(sys.argv[2:]) or sys.stdin.read(), wait=True)

    ap = argparse.ArgumentParser(prog="agent-voice", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter,
                                 epilog="other commands: `agent-voice say <text>`, "
                                        "`agent-voice hook prompt|stop` (Claude Code speaker mode)")
    ap.add_argument("-a", "--agent", choices=sorted(AGENTS), default=os.environ.get("AGENT_VOICE_AGENT", "claude"))
    ap.add_argument("--command", help="any CLI that reads the phrase on stdin and prints the reply")
    ap.add_argument("-c", "--continue", dest="cont", action="store_true", help="continue the last session here")
    ap.add_argument("-r", "--resume", help="resume a session id")
    ap.add_argument("--yolo", action="store_true", help="let the agent run tools without asking")
    converse(ap.parse_args())


if __name__ == "__main__":
    main()
