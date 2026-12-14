# ralphi-coworker

Talk to your coding agent hands-free. The `agent-voice` command listens on the mic, cuts each phrase when you
pause, transcribes it **locally** with whisper.cpp, sends it to the agent running in the current
folder, and reads the reply aloud. Then it listens again.

Works with **Claude Code**, **OpenAI Codex CLI**, **Gemini CLI**, or **any command** that reads a
prompt on stdin and prints a reply.

## Install

```sh
brew install sox whisper-cpp          # Linux: apt install sox espeak-ng, build whisper.cpp
pipx install git+https://github.com/ramirosomavilla/ralphi-coworker

# speech-to-text model (~550 MB, multilingual)
mkdir -p ~/.local/share/agent-voice/models
curl -L -o ~/.local/share/agent-voice/models/ggml-large-v3-turbo-q5_0.bin \
  https://huggingface.co/ggerganov/whisper.cpp/resolve/main/ggml-large-v3-turbo-q5_0.bin
```

## Use

```sh
agent-voice                      # Claude Code (default)
agent-voice -a codex             # OpenAI Codex CLI
agent-voice -a gemini            # Gemini CLI
agent-voice --command "ollama run llama3"   # any CLI: phrase on stdin, reply on stdout
agent-voice -c                   # continue the last session in this folder
agent-voice -r <session-id>      # resume a session
agent-voice --yolo               # let the agent run tools without asking
```

Say **"pause"** to stop listening until Enter, **"stop listening"** to quit. On exit it prints the
command that reopens the same session in the agent's own UI.

| Agent | How the session is kept |
|---|---|
| `claude` | one persistent `claude -p --input-format stream-json` process |
| `codex` | `codex exec --json`, then `codex exec resume <thread_id>` each turn |
| `gemini` | `gemini -p`, then `--resume latest` each turn |
| `--command` | stateless: each phrase is a separate call |

To add an agent, subclass `Agent` in `agent_voice/agents/` (one `ask(text) -> reply` method) and
register it in `AGENTS`.

## Speaker mode for Claude Code

If you type (or use Claude Code's built-in dictation) and only want the replies read aloud, install
the hooks: merge `integrations/claude-code/settings.json` into `~/.claude/settings.json` and copy
`integrations/claude-code/commands/*.md` to `~/.claude/commands/`.

Speaker mode is **off by default and per conversation**. Turn it on with `/speak-on` or by saying
"speaker mode" / "voice on"; off with `/speak-off` or "voice off". Sending a new message stops the
current reading. State lives in `~/.local/state/agent-voice/sessions/<session_id>`.

## Configuration

| Variable | Default | |
|---|---|---|
| `AGENT_VOICE_AGENT` | `claude` | default agent |
| `AGENT_VOICE_COMMAND` | | default custom command |
| `AGENT_VOICE_MODEL` | `~/.local/share/agent-voice/models/ggml-large-v3-turbo-q5_0.bin` | whisper model |
| `AGENT_VOICE_LANG` | `auto` | transcription language |
| `AGENT_VOICE_SILENCE` | `1.5` | seconds of silence that end a phrase |
| `AGENT_VOICE_THRESHOLD` | `3%` | mic level that counts as voice |
| `AGENT_VOICE_TTS` | macOS `say`, else `espeak-ng` | any TTS command that reads text on stdin |
| `AGENT_VOICE_VOICE_ES` / `_EN` | `Paulina` / `Samantha` | macOS voices, picked by detected language |
| `AGENT_VOICE_RATE` | `200` | words per minute |

## Privacy

Audio never leaves your machine: recording and transcription are local. Only the transcribed text
goes to the agent you chose.

## License

MIT
