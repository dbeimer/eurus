# Eurus

A local-first personal voice assistant for your Mac. Talk to it; it listens with local Whisper,
thinks with a fast LLM (Claude Haiku by default), answers with local TTS, and drives coding
agents (Claude Code, OpenCode…) for you.

```
 ┌──────────────────┐   voice + RPC    ┌───────────────────────────────────────────┐
 │ desktop/         │◄────────────────►│ agent/                                    │
 │ macOS overlay    │   LiveKit room   │  Whisper ─► Haiku ─► Phonon               │
 │ orb · agents ·   │                  │  tools · memory · flows · MCP · skills    │
 │ canvas · flows   │◄── acp.sock ────►│  ACP host ─► Claude Code / OpenCode / …   │
 └──────────────────┘                  └───────────────────────────────────────────┘
                                                 ▲
                         eurus-app (iOS) ────────┘  github.com/dbeimer/eurus-app
```

| Folder | What it is | Stack |
|---|---|---|
| [`agent/`](agent) | The assistant itself: voice pipeline, tools, memory, ACP host. Also runs alone in the terminal. | Python 3.12, uv, LiveKit Agents |
| [`desktop/`](desktop) | The macOS app: floating orb, coding-agent sessions, canvas, flows, settings. | Tauri v2, Rust, React 19 |

Mobile apps live in [eurus-app](https://github.com/dbeimer/eurus-app) (iOS, experimental).

> Status: early, single-maintainer project, macOS on Apple Silicon only for now. `main` is the
> first stable cut; work in progress lives on `develop`.

## Features

- **Local voice**: Whisper (MLX) speech-to-text, Phonon text-to-speech, Smart Turn end-of-turn
  detection, barge-in, optional wake word ("Eurus").
- **Any fast LLM**: Claude Haiku by default; OpenAI, OpenRouter or local Ollama.
- **Coding agents by voice** over [ACP](https://agentclientprotocol.com): start sessions, talk to
  them, approve permissions, each in its own git worktree.
- **Flows**: multi-step, multi-agent recipes in plain `FLOW.md` files.
- **Memory and recall**, skills (`SKILL.md`) and any MCP server as tools.

## Quick start

Requirements: macOS on Apple Silicon, [uv](https://docs.astral.sh/uv/), Rust, Node 20+ and
[pnpm](https://pnpm.io), a LiveKit server (`brew install livekit`), an Anthropic API key and a
Hugging Face token for the Phonon voice.

```bash
git clone https://github.com/dbeimer/eurus && cd eurus

# 1. Agent
cd agent && uv sync && cp .env.example .env   # fill the keys
uv run eurus console                          # try it in the terminal

# 2. Desktop app
cd ../desktop && pnpm install && pnpm tauri dev
```

In the app, **Settings → LiveKit** can start the local LiveKit server and the agent for you
(folder `agent/`, command `uv run eurus dev`). Details: [agent/README.md](agent/README.md) and
[desktop/README.md](desktop/README.md).

## Documentation

The agent ↔ client contract (RPC, capabilities, ACP) and the architecture are in
[`agent/docs/`](agent/docs) (Spanish for now): start with
[architecture](agent/docs/architecture.md), [client contract](agent/docs/client-contexts.md) and
[ACP host](agent/docs/acp.md).

## Contributing

Issues and pull requests are welcome; open an issue first for larger changes. A change to the
contract between agent and app goes in one pull request touching both folders.

## License

[MIT](LICENSE) © dbeimer
