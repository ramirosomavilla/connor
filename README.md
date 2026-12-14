# Connor

Talk to your coding agent hands-free. The `connor` command keeps the mic open, cuts each phrase when
you pause (keeping a moment of audio before and after, so first and last words are not clipped), transcribes it **locally** with whisper.cpp, sends it to the agent running in the current
folder, and reads the reply aloud. Then it listens again.

Works with **Claude Code**, **OpenAI Codex CLI**, **Gemini CLI**, or **any command** that reads a
prompt on stdin and prints a reply.

## Install

```sh
curl -fsSL https://raw.githubusercontent.com/ramirosomavilla/connor/main/install.sh | sh
```

macOS (with Homebrew) or Linux (apt, dnf or pacman), Python 3.9+. It installs sox and whisper.cpp
(plus espeak-ng on Linux), puts the `connor` command in `~/.local/bin`, and downloads the
speech-to-text model (~550 MB, multilingual). Rerun it, or run `connor update`, to update.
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
```

You can **type at any time** too: paste a command or a link and press Enter (a multi-line paste is
one message). Typing while a reply is read aloud cuts the reading; an empty Enter just cuts it.
Say **"pause"** to stop the mic until Enter, **"stop listening"** to quit. On exit it prints the
command that reopens the same session in the agent's own UI.

While the agent works, the terminal shows a live status line (current step and elapsed time), one
line per finished action (✓ or ✗ with the error), and a summary when the turn ends. Out loud, Connor
says a short "let me check" as soon as it has heard you and reads the one-line progress notes Claude
writes between steps; the final reply waits until they end.

**Interrupt by name.** While Connor talks or the agent works, the mic only listens for its name:
"Connor" makes it stop talking and listen; "Connor, stop" / "Connor, pará" also stops what the
agent is doing (like Esc in Claude Code; the session stays open), and typing `stop` does the same;
"Connor, <anything else>" stops the talking and takes the rest as your next message. While Connor
is talking, a bare "pará" / "basta" / "stop" works too. Connor's own
voice is told apart from yours by comparing what the mic hears with what it is saying, but
headphones make this far more reliable.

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

## Speaker mode for Claude Code

If you type (or use Claude Code's built-in dictation) and only want the replies read aloud, install
the hooks: merge `integrations/claude-code/settings.json` into `~/.claude/settings.json` and copy
`integrations/claude-code/commands/*.md` to `~/.claude/commands/`.

Speaker mode is **off by default and per conversation**. Turn it on with `/speak-on` or by saying
"speaker mode" / "voice on"; off with `/speak-off` or "voice off". Sending a new message stops the
current reading. State lives in `~/.local/state/connor/sessions/<session_id>`.

## Configuration

| Variable | Default | |
|---|---|---|
| `CONNOR_AGENT` | `claude` | default agent |
| `CONNOR_COMMAND` | | default custom command |
| `CONNOR_MODEL` | `~/.local/share/connor/models/ggml-large-v3-turbo-q5_0.bin` | whisper model |
| `CONNOR_LANG` | `auto` | transcription language |
| `CONNOR_SILENCE` | `1.5` | seconds of silence that end a phrase |
| `CONNOR_THRESHOLD` | `1%` | minimum mic level that counts as voice (the bar also rises with the room's noise) |
| `CONNOR_TTS` | macOS `say`, else `espeak-ng` | any TTS command that reads text on stdin |
| `CONNOR_VOICE_ES` / `_EN` | best installed (Premium > Enhanced > `Paulina` / `Samantha`) | macOS voices, picked by detected language |
| `CONNOR_RATE` | `195` | words per minute |
| `CONNOR_ALLOW_SLEEP` | | `1` lets the computer sleep or lock while Connor runs (by default it stays awake: `caffeinate` on macOS, `systemd-inhibit` on Linux) |

## Privacy

Audio never leaves your machine: recording and transcription are local. Only the transcribed text
goes to the agent you chose.

## License

MIT
