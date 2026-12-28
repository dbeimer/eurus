<p align="center">
  <img src="docs/assets/cover.png" alt="Eurus – open-source, local-first AI voice assistant for macOS" width="100%">
</p>

<h1 align="center">
  <img src="docs/assets/logo.png" alt="Eurus logo" width="56" valign="middle">&nbsp;Eurus
</h1>

<p align="center">
  <b>An open-source, local-first AI voice assistant for macOS.</b><br>
  Talk to your Mac: local speech recognition, a fast LLM, a local voice — and coding agents you drive by voice.
</p>

<p align="center">
  <a href="LICENSE"><img alt="License: MIT" src="https://img.shields.io/badge/license-MIT-2ecca4"></a>
  <img alt="Platform: macOS (Apple Silicon)" src="https://img.shields.io/badge/platform-macOS%20·%20Apple%20Silicon-black?logo=apple">
  <img alt="Python 3.12" src="https://img.shields.io/badge/python-3.12-3776ab?logo=python&logoColor=white">
  <img alt="Tauri v2" src="https://img.shields.io/badge/Tauri-v2-24c8db?logo=tauri&logoColor=white">
  <img alt="LiveKit Agents" src="https://img.shields.io/badge/LiveKit-Agents-ff6b6b">
  <a href="https://github.com/dbeimer/eurus/stargazers"><img alt="GitHub stars" src="https://img.shields.io/github/stars/dbeimer/eurus?style=social"></a>
</p>

<p align="center">
  <a href="#download">Download</a> ·
  <a href="#installation">Installation</a> ·
  <a href="#features">Features</a> ·
  <a href="#screenshots">Screenshots</a> ·
  <a href="#how-it-works">How it works</a> ·
  <a href="#faq">FAQ</a>
</p>

---

**Eurus** is a personal voice assistant (a self-hosted alternative to Siri-style assistants) that
runs on your Mac. It listens with **Whisper** running locally on Apple Silicon (MLX), thinks with
a fast LLM (**Claude Haiku** by default, or OpenAI, OpenRouter, local **Ollama**), answers with a
local text-to-speech voice (**Phonon**), and can start and talk to **AI coding agents** such as
**Claude Code** and **OpenCode** over the [Agent Client Protocol (ACP)](https://agentclientprotocol.com).
It is built on [LiveKit Agents](https://github.com/livekit/agents) and ships with a floating
macOS desktop app made with Tauri.

> **Status:** early, actively developed. `main` is the first stable release; work in progress
> lives on `develop`. macOS on Apple Silicon only for now.

## Features

- 🎙️ **Local voice pipeline** — Whisper speech-to-text (MLX), Phonon text-to-speech, Smart Turn
  end-of-turn detection and barge-in. Your audio never has to leave your Mac.
- 🧠 **Any fast LLM** — Claude Haiku by default; OpenAI, OpenRouter or a local Ollama model.
- 👋 **Wake word** — say "Eurus" to wake it up, or turn it off and it always listens.
- 🧑‍💻 **Voice-driven coding agents** — start Claude Code / OpenCode sessions, talk to them,
  approve permissions by voice; each session works in its own git worktree.
- 🔁 **Flows** — multi-step, multi-agent recipes written as plain `FLOW.md` files.
- 🎨 **Canvas** — Eurus draws architecture diagrams for you (Excalidraw).
- 💾 **Memory and recall** — persistent memory, project cards, resume your last conversation.
- 🧩 **Extensible** — skills (`SKILL.md` folders) and any **MCP server** become tools.
- 📱 **Mobile** — iPhone app in [eurus-app](https://github.com/dbeimer/eurus-app) (experimental).

## Screenshots

<table>
  <tr>
    <td width="50%"><img src="docs/assets/screenshot-chat.png" alt="Eurus main window: a conversation with the assistant"></td>
    <td width="50%"><img src="docs/assets/screenshot-agents.png" alt="A Claude Code session inside Eurus"></td>
  </tr>
  <tr>
    <td align="center"><sub>Talk or type to Eurus</sub></td>
    <td align="center"><sub>Coding agents you drive by voice</sub></td>
  </tr>
  <tr>
    <td width="50%"><img src="docs/assets/screenshot-canvas.png" alt="Eurus drawing an architecture diagram on the canvas"></td>
    <td width="50%"><img src="docs/assets/screenshot-flows.png" alt="The flow editor with a multi-agent flow and the compact Eurus bar"></td>
  </tr>
  <tr>
    <td align="center"><sub>"Draw the architecture of Eurus" — on the canvas</sub></td>
    <td align="center"><sub>Flows, and the compact bar</sub></td>
  </tr>
</table>

## Download

Eurus is installed from source for now; a signed and notarized `.dmg` of the desktop app is
coming soon on the [releases page](https://github.com/dbeimer/eurus/releases).

```bash
git clone https://github.com/dbeimer/eurus.git
cd eurus
```

Or download the ZIP: **Code → Download ZIP** on this page, then unzip it.

## Installation

### 1. Requirements

- A Mac with **Apple Silicon** (M1 or newer), macOS 14+.
- [Homebrew](https://brew.sh).
- An **Anthropic API key** ([console.anthropic.com](https://console.anthropic.com)) — or a key for
  OpenAI / OpenRouter, or a local Ollama.
- A **Hugging Face token** with access to the Phonon voice model
  ([details](agent/docs/phonon-tts.md)).

Install the tools:

```bash
brew install uv livekit node pnpm rustup
rustup-init -y            # Rust toolchain for the desktop app
```

### 2. Set up the agent

```bash
cd agent
uv sync                   # Python 3.12 env + local voice models runtime
cp .env.example .env      # then edit .env
```

In `.env`, fill at least:

```ini
EURUS_ANTHROPIC_API_KEY=sk-ant-...
HF_TOKEN=hf_...
LIVEKIT_URL=ws://localhost:7880
LIVEKIT_API_KEY=devkey
LIVEKIT_API_SECRET=secret
```

Try it in the terminal (no app needed): `uv run eurus console`.
Whisper, Smart Turn and Phonon models download automatically on first run.

### 3. Run the desktop app

```bash
cd ../desktop
pnpm install
pnpm tauri dev
```

The orb appears on your screen. Open **Settings → LiveKit** and:

1. Turn on **local server** (runs `livekit-server --dev` for you), key `devkey`, secret `secret`.
2. Add the voice agent: folder `…/eurus/agent`, command `uv run eurus dev`, name `Eurus`.
3. Save — the app starts the server and the agent, then joins the room. Say **"Eurus"** and talk.

macOS will ask for **microphone** permission the first time.

To build the app yourself: `pnpm tauri build` (unsigned `.app` / `.dmg` in
`desktop/src-tauri/target/release/bundle`). Releases are built, signed and notarized by
[`.github/workflows/release.yml`](.github/workflows/release.yml) when a `v*` tag is pushed. It starts as a pre-release; once tested, `gh release edit vX.Y.Z --prerelease=false --latest` publishes the same files to everyone.

### Configuration

Everything lives in [`agent/eurus/config/config.yaml`](agent/eurus/config/config.yaml):
speech-to-text, LLM and text-to-speech providers, wake word, MCP servers, coding-agent
permissions. Eurus' personality is [`agent/eurus/memory/SOUL.md`](agent/eurus/memory/SOUL.md).

## How it works

```
 ┌──────────────────┐   voice + RPC    ┌───────────────────────────────────────────┐
 │ desktop/         │◄────────────────►│ agent/                                    │
 │ macOS overlay    │   LiveKit room   │  Whisper ─► Haiku ─► Phonon               │
 │ orb · agents ·   │                  │  tools · memory · flows · MCP · skills    │
 │ canvas · flows   │◄── acp.sock ────►│  ACP host ─► Claude Code / OpenCode / …   │
 └──────────────────┘                  └───────────────────────────────────────────┘
                                                 ▲
                              eurus-app (iOS) ───┘
```

| Folder | What it is | Stack |
|---|---|---|
| [`agent/`](agent) | The assistant: voice pipeline, tools, memory, ACP host. Also runs alone in the terminal. | Python 3.12, uv, LiveKit Agents |
| [`desktop/`](desktop) | The macOS app: floating orb, coding-agent sessions, canvas, flows, settings. | Tauri v2, Rust, React 19 |

The agent ↔ app contract (RPC, capabilities, ACP) and the architecture are documented in
[`agent/docs/`](agent/docs) (Spanish for now): [architecture](agent/docs/architecture.md),
[client contract](agent/docs/client-contexts.md), [ACP host](agent/docs/acp.md).

## FAQ

**Does it work offline?** Speech recognition and the voice run locally. The LLM is the only cloud
call by default; point it to a local Ollama model for a fully offline setup.

**Windows or Linux?** Not yet: the voice stack uses Apple's MLX and the app uses macOS APIs.

**Which coding agents are supported?** Any agent that speaks ACP: Claude Code, OpenCode and others.

**Is my data sent anywhere?** Only the text of your turns to the LLM provider you choose.
Memory, transcripts and logs stay on your Mac and are never committed.

## Contributing

Issues and pull requests are welcome — open an issue first for larger changes. A change to the
contract between agent and app goes in one pull request touching both folders. See
[agent/AGENTS.md](agent/AGENTS.md) and [desktop/CLAUDE.md](desktop/CLAUDE.md) for conventions.

If Eurus is useful to you, a ⭐ helps others find it.

## License

[MIT](LICENSE) © dbeimer
