# Connor

Talk to your coding agent hands-free. The `connor` command keeps the mic open, cuts each phrase when
you pause (keeping a moment of audio before and after, so first and last words are not clipped), transcribes it **locally** with whisper.cpp, sends it to the agent running in the current
folder, reads a short spoken answer aloud and shows the details in the terminal. Then it listens again.

Works with **Claude Code**, **OpenAI Codex CLI**, **Gemini CLI**, or **any command** that reads a
prompt on stdin and prints a reply.

## Install

```sh
curl -fsSL https://raw.githubusercontent.com/ramirosomavilla/connor/main/install.sh | sh
```

macOS (with Homebrew) or Linux (apt, dnf or pacman), Python 3.9+. It installs sox and whisper.cpp
(plus espeak-ng on Linux), puts the `connor` command in `~/.local/bin`, and downloads the
speech-to-text models: a large multilingual one for what you say (~550 MB) and a small, fast one that
listens for its name while Connor talks or works (~190 MB). Rerun it, or run `connor update`, to update.
On macOS, allow your terminal to use the microphone the first time.

## Use

```sh
connor                      # Claude Code (default)
connor -a codex             # OpenAI Codex CLI
connor -a gemini            # Gemini CLI
connor --command "ollama run llama3"   # any CLI: phrase on stdin, reply on stdout
connor -c                   # continue the last session in this folder
connor -r <session-id>      # resume a session
connor -r "pricing refactor"  # Claude: resume the past session that best matches a topic
connor --ask                # ask before each sensitive action (default: the agent runs tools freely)
connor sessions [keywords]  # list past Claude Code sessions (best matches, or the most recent)
connor instances            # the Connors running now (see "Several Connors at once")
```

You can **type at any time** too: paste a command or a link and press Enter (a multi-line paste is
one message). The first key you press cuts the reading; an empty Enter just cuts it.
Say **"pause"** to stop the mic until Enter, **"stop listening"** to quit. On exit it prints the
command that reopens the same session in the agent's own UI. **Tab** (as the first key of a line) or
`/vista` switches the view, and `/mic` takes the mic from another Connor; neither is sent to the agent.

The bottom of the terminal shows whose turn it is (VOS / CONNOR), what Connor is doing (te escucho,
transcribiendo, pensando, trabajando + current step + time, hablando, esperando tu respuesta, pausado)
and Connor's face: your GitHub avatar as pixel art, cached in `~/.local/share/connor/mascot.json`
(the login comes from `CONNOR_GITHUB_USER`, else `gh`, else `git config github.user`; offline, a
drawn face), plus the project this Connor works in and the current view. When another Connor has the
mic it says so in red ("🔇 el micrófono lo tiene <project> · escribí /mic para tomarlo"). You type
on the row below it. On terminals under 24 rows or 70 columns the dock is a
single line with no face. Above it scroll the conversation, one line per finished action (✓ or ✗
with the error) and a summary when the turn ends. If Connor is killed and the terminal stops
scrolling right, run `reset`. Out loud, Connor says a short "let me check" as soon as it has heard
you and reads the one-line progress notes Claude writes between steps.

**What Connor says and what it shows.** The agent opens each reply with a short spoken part inside a
`<say>` tag and writes the rest as markdown for the screen. Connor reads only the spoken part, cut at
a sentence to about 45 words (~15 s), and adds "te dejo el detalle en pantalla" when there is real
detail (code, a table, a list, a diagram or a long text). The terminal shows the spoken part in full,
then the detail: headings, lists, framed code (never wrapped, so a copied command is exact), tables
drawn with boxes and fitted to the window, and clickable links. Flows and sequences come as mermaid
diagrams, drawn in the terminal with box characters; each one also gets a "ver en el navegador" link to
a page under `~/.cache/connor/diagrams` (it needs internet to load mermaid), and a diagram that does
not fit, or of another kind, opens there directly. Say "contame más" for the next part. A reply with
no `<say>` tag (Codex and Gemini after the first turn, `--command`) is summarised: Connor reads the first
sentences of its first plain paragraph and shows the whole reply. The `<say>` tags stay in the session,
so `claude --resume` shows them.

**Two views.** Tab switches the terminal between the **Connor view** (above: the spoken part, the
rendered detail and diagrams, one line per finished tool) and the **Claude view**: the raw session as
Claude Code shows it, with every text block unrendered (`<say>` tags included), every tool call with
its full input (up to 200 lines) and each tool result (its first 12 lines). Both are kept for every
entry, so switching clears the screen and redraws the last ~400 rows of the conversation in the
chosen view; the dock says which view is on.

**Interrupt.** While Connor talks or the agent works, only what is meant for Connor counts:

- **"Connor"** makes it stop talking and listen; **"Connor, pará"** / **"Connor, stop"** also stops
  what the agent is doing (like Esc in Claude Code; the session stays open); **"Connor, <anything
  else>"** stops the talking and takes the rest as your next message.
- While Connor is talking, a bare **"pará"**, **"basta"**, **"esperá"** or **"stop"** works too.
- **Esc** cuts the reading and stops the agent's turn; **any other key** cuts the reading as you start
  typing. An Esc in the middle of a line is the line editor's, not a cut. Typing `stop` also stops the
  agent.

Talking over Connor cuts it within about half a second: Connor renders its speech to audio before
playing it, so it knows exactly what its own voice sounds like and can tell when the mic hears more
than that, and above the room's steady noise (a fan, music). It pauses at once, transcribes what you
said and then stops, takes your message, or (if it was only its own echo or a noise) resumes a moment
before where it paused; after two false starts in one sentence it reads the rest of it through. When
"Connor, …" is heard while the agent works, Connor records you until you pause and sends the whole
message. Anything said over it that is not addressed to Connor (someone else in the room, another app)
is shown but not sent. A phrase that repeats a whole line Connor said in the last seconds is never sent
either.
How loud the speakers are matters: near full volume Connor's voice reaches the mic as loud as yours,
and some interruptions are missed (the name is still heard every second, and the keyboard always
works). Headphones, or a lower volume, make it far more reliable. While Connor is idle and listening,
any voice the mic hears is taken as yours, including another app talking.

**Sounds like a person.** Acks and "still on it" lines come with interjections and real pauses
("Mmm… dale, dejame ver"), the agent is asked to talk colloquially in your language (Spanish in Cordobés, from Córdoba, Argentina),
and your own hesitations ("eh… mmm,") are dropped from the transcript. Connor picks the best
installed voice (Premium, then Enhanced): download one in System Settings → Accessibility →
Spoken Content → System Voice → Manage Voices for a much more natural sound.

With Claude Code:

- **Permission prompts** (only with `--ask` or `CONNOR_ASK=1`; by default Claude runs in
  bypass-permissions mode) are asked aloud and printed: answer **yes**, **no** or **always**, by voice
  or keyboard. Anything else counts as a no and is passed to Claude as your reason ("no, show me
  the diff first"). "Always" saves the rule Claude Code suggests, like its own "don't ask again".
- **Switch sessions by voice**: "let's go back to the session where we talked about X". Claude
  finds it with `connor sessions`, Connor reopens it in the folder it ran in, and Claude recaps
  where you left off.

| Agent | How the session is kept |
|---|---|
| `claude` | one persistent `claude -p --input-format stream-json` process |
| `codex` | `codex exec --json`, then `codex exec resume <thread_id>` each turn |
| `gemini` | `gemini -p`, then `--resume latest` each turn |
| `--command` | stateless: each phrase is a separate call |

To add an agent, subclass `Agent` in `connor/agents/` (one `ask(text) -> reply` method) and
register it in `AGENTS`.

## Several Connors at once

You can run one Connor per project at the same time. Only one of them has the **mic**: it listens
and talks aloud. The others drop every mic frame (no phrase, name window or barge-in reaches
whisper), kill their whisper servers, close the mic after 10 s and print replies without reading
them; typing into them still works. A newly started Connor takes the mic; when the one with the mic
exits, the most recently started one left gets it. Typing `/mic` in a Connor's terminal takes the mic
back for it.

```sh
connor instances [--json]            # running Connors: pid, project, session, state, speed, who has the mic
connor focus <pid|session|project>   # give it the mic ("connor focus none" mutes all)
connor speed <0.5|1|1.5> [<pid>]     # reply speed for one Connor, or for all
```

Each running Connor keeps `~/.local/state/connor/instances/<pid>.json` up to date (state:
listening, hearing, working, speaking, paused or asking, the dock's own state folded onto these;
current step; speed), and `~/.local/state/connor/control.json` holds who has the mic and the speeds.
Speed multiplies `CONNOR_RATE`.

### Orca plugin

[Orca](https://github.com/stablyai/orca) users get a sidebar panel with every running Connor, its
live state and which one has the mic, plus buttons to hand over the mic, set its speed and jump to
its terminal; a status bar item shows who has the mic (click it to pass the mic on). Install it from
a clone of this repo and approve the access Orca lists (it reads your workspaces to find a Connor's
terminal):

```sh
orca plugin install ./integrations/orca
```

## Resources

The two whisper-server processes (large model for phrases, small one for the name windows) start the
first time each is needed: the phrase one when you start talking, the small one when there is voice
while Connor talks or the agent works. They are killed when Connor exits (also on Ctrl+C, SIGTERM or
a closed terminal; if Connor is killed outright, a watchdog stops them within 2 s) and when another
Connor takes the mic. Name windows are only transcribed while Connor talks or the agent works, and
only when the window holds voice louder than the room's noise: an idle, paused or quiet Connor runs
no whisper at all.

## Speaker mode for Claude Code

If you type (or use Claude Code's built-in dictation) and only want the replies read aloud, install
the hooks: merge `integrations/claude-code/settings.json` into `~/.claude/settings.json` and copy
`integrations/claude-code/commands/*.md` to `~/.claude/commands/`.

Speaker mode is **off by default and per conversation**. Turn it on with `/speak-on` or by saying
"speaker mode" / "voice on"; off with `/speak-off` or "voice off". Sending a new message stops the
current reading. Only a summary is read: the first two sentences of the reply's first plain paragraph
(you are looking at the rest). State lives in `~/.local/state/connor/sessions/<session_id>`.

## Configuration

| Variable | Default | |
|---|---|---|
| `CONNOR_AGENT` | `claude` | default agent |
| `CONNOR_COMMAND` | | default custom command |
| `CONNOR_MODEL` | `~/.local/share/connor/models/ggml-large-v3-turbo-q5_0.bin` | whisper model |
| `CONNOR_LANG` | `auto` | transcription language |
| `CONNOR_SILENCE` | `1.5` | seconds of silence that end a phrase |
| `CONNOR_THRESHOLD` | `1%` | minimum mic level that counts as voice (the bar also rises with the room's noise) |
| `CONNOR_TTS` | macOS `say`, else `espeak-ng` | any TTS command that reads text on stdin (then only "Connor…" interrupts it, not a bare "pará" over its voice) |
| `CONNOR_VOICE_ES` / `_EN` | best installed (Premium > Enhanced > `Paulina` / `Samantha`) | macOS voices, picked by detected language |
| `CONNOR_RATE` | `195` | words per minute (times this Connor's speed, see `connor speed`) |
| `CONNOR_STATE_DIR` | `~/.local/state/connor` | where running Connors register and who has the mic is kept |
| `CONNOR_GITHUB_USER` | `gh`'s login, else `git config github.user` | GitHub user whose avatar is Connor's face |
| `CONNOR_MASCOT` | | `0` turns the face off (the dock is one line) |
| `CONNOR_ALLOW_SLEEP` | | `1` lets the computer sleep or lock while Connor runs (by default it stays awake: `caffeinate` on macOS, `systemd-inhibit` on Linux) |

## Privacy

Audio never leaves your machine: recording and transcription are local. Only the transcribed text
goes to the agent you chose. To draw Connor's face, your GitHub avatar is downloaded from its public
URL (`github.com/<login>.png`) once a week. Each time you talk over Connor, the decision (your voice or its echo) and
the transcript are appended to `~/.local/state/connor/bargein.log`, to tune the detector.

## License

MIT
