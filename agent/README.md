# Eurus Agent

Eurus is a local-first personal voice assistant. This folder is the **agent**: a Python
service built on [LiveKit Agents](https://github.com/livekit/agents) that listens, thinks and
speaks, runs tools, remembers, and drives coding agents (Claude Code, OpenCode…) over
[ACP](https://agentclientprotocol.com).

```
 ┌──────────────┐  audio + RPC   ┌─────────────────────────────────────────────┐
 │ Eurus Desktop│◄──────────────►│ Eurus Agent (this repo)                     │
 │ (macOS app)  │    LiveKit     │  STT ─► LLM ─► TTS     tools · memory · MCP │
 └──────────────┘     room       │  Whisper  Haiku  Phonon   flows · recall    │
        ▲                        │                                             │
        └──── ~/.eurus/acp.sock ─┤  ACP host ─► Claude Code / OpenCode / …     │
                                 └─────────────────────────────────────────────┘
```

Clients: the macOS app in [`../desktop`](../desktop) and
[eurus-app](https://github.com/dbeimer/eurus-app) (iOS, experimental). The agent also runs alone in
the terminal.

> Status: early, single-maintainer project. `main` holds the first stable cut; work in
> progress (speaker verification, extra STT/TTS/LLM backends, more skills and flows) lives on
> the `develop` branch.

## Features

- **Voice pipeline**: local Whisper STT (MLX), any fast LLM (Claude Haiku by default), local
  Phonon TTS, Smart Turn end-of-turn detection, barge-in.
- **Wake word** ("Eurus"), optional: `pipeline.wake_word.enabled: false` turns it off.
- **Code agents** over ACP: start, talk to and approve sessions of Claude Code, OpenCode and other
  ACP agents by voice, with per-session git worktrees.
- **Flows**: multi-step, multi-agent recipes defined in `FLOW.md` files (`eurus/flows/`).
- **Memory and recall**: what matters is always loaded; the rest, and every past conversation, is
  found by meaning with a local model ([docs/memory.md](docs/memory.md)), together with the
  notes of your Obsidian vault ([docs/notes.md](docs/notes.md)). Project cards, and
  resuming the last conversation.
- **Skills and MCP**: `SKILL.md` folders and any MCP server as tools.

## Requirements

- macOS on Apple Silicon (MLX Whisper and the terminal hosts are macOS-only for now).
- Python 3.12 and [uv](https://docs.astral.sh/uv/).
- A LiveKit server: `brew install livekit && livekit-server --dev` is enough locally
  (key `devkey`, secret `secret`), or a LiveKit Cloud project.
- An API key for the LLM (Anthropic by default; OpenAI, OpenRouter or local Ollama also work).
- A Hugging Face token with access to the Phonon model for the default TTS
  (see [docs/phonon-tts.md](docs/phonon-tts.md)).

## Quick start

```bash
git clone https://github.com/dbeimer/eurus && cd eurus/agent
uv sync                       # installs the local voice stack too
cp .env.example .env          # fill EURUS_ANTHROPIC_API_KEY, HF_TOKEN and LIVEKIT_*
uv run eurus console          # talk to Eurus from the terminal
uv run eurus dev              # or run it as a LiveKit worker for the desktop app
```

Models (Whisper, Smart Turn, Phonon) download on first use into `storage/models/`.

## Configuration

Everything lives in [`eurus/config/config.yaml`](eurus/config/config.yaml): STT/LLM/TTS
providers, wake word, turn detection, MCP servers, code-agent permissions. The desktop app can
read and change it live ([docs/agent-config.md](docs/agent-config.md)). Eurus' personality is
[`eurus/memory/SOUL.md`](eurus/memory/SOUL.md); your own memory files are created next to it
and never committed.

## Documentation

Docs are in Spanish for now (`docs/`). Good entry points:
[architecture](docs/architecture.md), [console and voice pipeline](docs/console.md),
[ACP host](docs/acp.md), [code agents](docs/code-agents.md), [flows](docs/flows.md),
[routines](docs/routines.md), [reviews](docs/reviews.md), [client contract](docs/client-contexts.md).

## Development

```bash
uv run python -m pytest tests/path/test_x.py   # tests (plain `uv run pytest` may pick another pytest)
uv run ruff check . && uv run ruff format .
```

See [AGENTS.md](AGENTS.md) for conventions. Contributions are welcome: open an issue first for
larger changes.

## License

[MIT](LICENSE) © dbeimer
