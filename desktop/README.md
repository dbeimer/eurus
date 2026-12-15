# Eurus Desktop

macOS overlay client for [Eurus](../README.md), a local-first personal
voice assistant. A floating orb you talk to, plus windows for the things Eurus drives: coding
agent sessions, an architecture canvas and multi-step flows.

Built with Tauri v2 (Rust backend) and React 19 + Vite + Tailwind 4.

```
 Orb ──── LiveKit room (voice + RPC) ────► Eurus Agent
  │                                           │
  ├─ Agents window ◄── ~/.eurus/acp.sock ─── ACP host (Claude Code, OpenCode…)
  ├─ Canvas (Excalidraw)
  └─ Flows
```

> Status: early. `main` is the first stable cut; terminals, PDF/content viewer, OpenSpec
> browser, live context view and the config graph live on the `develop` branch.

## Requirements

- macOS (Apple Silicon recommended). Windows and Linux are not supported yet.
- Rust (stable), Node 20+ and [pnpm](https://pnpm.io).
- The [Eurus agent](../agent) running, and a LiveKit server
  (`livekit-server --dev` locally is fine).

## Run

```bash
pnpm install
pnpm tauri dev
```

Then open **Settings → LiveKit** and fill the server URL, API key/secret (`devkey` / `secret`
for a local dev server) and agent name. The app can also start the local LiveKit server and the
agent for you: point it at the agent folder and command (`uv run eurus dev`).

Build a `.app` / `.dmg` with `pnpm tauri build` (unsigned).

## Development

```bash
pnpm typecheck
pnpm test                                   # cargo test --lib
node scripts/check-capabilities-drift.ts    # client manifest vs RPC handlers
```

Architecture notes for contributors are in [CLAUDE.md](CLAUDE.md). The RPC and ACP contracts
are documented in [`../agent/docs`](../agent/docs) (`client-contexts.md`, `acp.md`).

## License

[MIT](LICENSE) © dbeimer
