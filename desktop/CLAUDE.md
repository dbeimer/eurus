# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## What this is

Eurus, the desktop voice/agent assistant: Tauri v2 with the whole backend in Rust and a React
frontend that talks to it through `window.eurus` (`src/api.ts`). The voice agent lives next to it in `../agent`; its `docs/` hold the LiveKit/RPC and ACP contracts this app implements (paths below as `../agent/docs/…`).

## Stack

- **Frontend**: React 19 + TypeScript + Tailwind v4, bundled by Vite (port 1420). One `index.html`; the window type comes from `?window=…` (`src/main.tsx`, lazy-loaded per window).
- **Backend**: Rust (`src-tauri/`), Tauri 2.12. Official SDKs: `rmcp` (MCP), `livekit-api` (LiveKit tokens).
- **Voice**: the official LiveKit JS SDKs in the orb's webview (`livekit-client`, `@livekit/components-react`). Don't write LiveKit glue of our own.
- **Package manager**: pnpm only, never npm. Keep `livekit-client` pinned as in `pnpm-lock.yaml`: newer versions break the orb (duplicate RPC registration).

## Commands

```bash
pnpm tauri dev      # Vite on :1420 + the Rust app
pnpm tauri build    # .app / .dmg in src-tauri/target/release/bundle
pnpm typecheck      # tsc --noEmit
pnpm test           # cargo test --lib
node scripts/check-capabilities-drift.ts   # capability manifest vs RPC handlers
node scripts/check-tool-groups.ts          # assert-based check for toolGroups
```

Rust-only build: `cd src-tauri && cargo build`.

## How it fits together

```
webview (React)                                     Rust (src-tauri/src)
window.eurus ── ipc_send / ipc_invoke ──▶ app/ipc.rs  on_send / on_invoke ──▶ app/*
 (src/api.ts)  ◀── Channel per window ── host::emit
```

- `src/api.ts` builds `window.eurus` over Tauri commands; its type is `EurusAPI` in `src/types/api.d.ts` (adding a method = both files + a handler in `app/ipc.rs`). The renderer connects its channel (`ipc_connect`) once the window component mounted: that is when the backend counts the window as loaded.
- `app/` is the backend hub. **All backend state lives on the main thread** (`app::State` behind `app::Core`), like Node's event loop: handlers get `&mut State`; slow work (agents, git, files) runs on tokio and comes back with `app::on_main` / `app::main`. Never hold the state across an `.await`.
  - `app/ipc.rs`: the `window.eurus` channels. `on_send` = fire-and-forget, `on_invoke` = request/reply (answers now or with a future); an `Err` reaches the renderer as a thrown `Error` with that text.
  - `app/windows.rs`: orb (input), halo, confirmation, settings, agents, flows; window lifecycle (`close` → `on_closed`), window layer and actions.
  - `app/sessions.rs`: code-agent panels as **viewers of the ACP host's sessions** (below): mirrors the ACP host's list (every session has a panel or box; closing one by the user ends the session), turns ACP host events into `acp:update` / `acp:turn-ended` / confirmation cards / diff cards, default assistant.
  - `app/core_link.rs`: the app's one connection to the ACP host (`~/.eurus/acp.sock`): `call(op, args)`, events to the main thread, reconnect if it goes away (Eurus starts the ACP host).
  - `app/confirm.rs`: the confirmation window's queue (code-agent permissions answered with the ACP host's `respond`, Eurus' own confirmations).
  - `app/content.rs`: content windows (text, markdown, diff, media, 3D, gallery and the «Diseño» canvas): opened by Eurus (`content.*`), by the code agents through the Eurus MCP (`eurus_show_*`) and by the chat. `app/canvas.rs`: the design files behind the canvas windows.
- The ACP host that owns the code agents is **not in this crate**: it is Eurus' (`../agent/eurus/code_agents/host/`, `python -m eurus.code_agents.host`), headless, one process for every client (the app, Eurus in each call, the iPhone through Eurus). Agent process, ACP, turns (voice tag, Eurus' instructions), permissions and file writes (first answer from any client wins), worktrees (`~/.eurus/worktrees`), subagent events, end-of-turn notices for Eurus, and restore with `session/load` when it restarts (`~/.eurus/code-agents.json`). Eurus starts it; the app (`app/core_link.rs`) only connects and retries until it answers. Quitting the app does not stop the agents. Contract: `../agent/docs/acp.md`.
- `acp.rs`: config-option helpers for the panels (`state_from`) and the `eurus` MCP entry the app announces to the ACP host (`hello.eurusMcp`).
- `mcp.rs`: the Eurus MCP tools. Agents spawn **this same executable** with `--eurus-mcp`; each tool calls the local HTTP bridge (`bridge.rs`, `EURUS_BRIDGE_PORT`). Also the MCP probe in Settings.
- `bridge.rs`: the HTTP bridge and the LiveKit access token. `host.rs`: native windows, channels, dialogs, pasteboard, displays. `store.rs` (settings), `git.rs`, `content.rs` (MIME, base64, attachments). `launcher.rs`: LiveKit server and voice agent (below).

Code-agent sessions are shown in the `agents` window (default) as boxes, or as `panel-<sessionId>` windows (`sessionsView`). A box talks to the backend over its own API (`createApi("panel-<id>")`, `asLabel`), so `panel_of(label)` and all routing stay the same; `State.hosted` lists the boxes and `panel_open`/`panel_host` (`app/mod.rs`) tell where a session lives. In a tab, the lines between boxes resize columns and rows (double click: equal sizes), dragging a box by its title bar onto another swaps them, and a box minimizes to the tab's dock, still mounted; sizes (per tab and box count), order and minimized boxes live in `localStorage` (`AgentsWindow.tsx`, math in `lib/agentsLayout.ts`).

Window labels: `input`, `halo-N`, `confirmation`, `settings`, `flows`, `context`, `conversations`, `agents`, `panel-<sessionId>`, `content-…` (the content id; canvas windows too).

Windows with a sidebar (`EuSplit` in `components/EuWindow.tsx`: Settings, «Contexto en vivo», «Conversaciones»): the sidebar runs the full height with the native lights over it, and the pane on the right carries the header (`<EuHeader lights={false} />`). «Contexto en vivo» (`ContextWindow.tsx`, `/contexto`) is the current conversation: tools and skills with their switch (`toolSet`, `skillSet`), prompt and log, fed by `context:event` (`../agent/docs/context-view.md`). «Conversaciones» (`ConversationsWindow.tsx`, `/sesiones`, or Eurus with `client_window_show`) is the history: saved conversations and «Retomar», over `agentRpc` (`../agent/docs/conversations.md`). Keep them apart.

Header rule: a window's chrome is at most two rows, and the title row comes first. Search, filters and actions go **in the title row** (`EuHeader`: `tabs` for filters, children for search and buttons), not in a bar of their own under it; a second row only when they truly don't fit, never a third. Section navigation lives in the sidebar.

Native window controls (`openspec/changes/native-window-controls`): every window with the common header (`EuHeader`: panels, content, settings, flows, context, conversations, agents) sets `WindowSpec.native_titlebar`, which `host::create` turns into a transparent unified titlebar (empty `NSToolbar`, lights centred in a 52 px band, green = zoom, never fullscreen). The orb, halo, confirmation and command menu never do. The header has no close button of its own (red = `CloseRequested`); `.eu-lights` leaves room for the lights (`--eu-lights`, `--eu-titlebar` in `index.css`). The maximized state is NSWindow's (`is_maximized()`): the RPC `maximize` calls `maximize()`/`unmaximize()` and `windows::layer_sync_maximized` refreshes `listWindows` after the green button, `Resized`, resize and move.

Native instead of emulated: window drag (`startDragging`), the orb doesn't activate the app (`_setPreventsActivation:`, don't swap the class for NSPanel: tao crashes on close), NSWindow levels, fullscreen-auxiliary pinning.

`Cmd+Shift+R` / `restartApp` relaunches inside the same process (windows go, state resets; the code agents stay in the ACP host and their panels come back from its list), so `tauri dev` keeps Vite.

LiveKit is optional: the orb tries it once, quietly, at startup; Settings → LiveKit shows the room's state and connects, reconnects (fresh room = new Eurus session) or disconnects it (`livekit:status` / `livekit:command`). `launcher.rs` starts, only if not already running: the local server when `livekit.localServer` is on (off by default: `livekit-server --dev --bind 0.0.0.0`, so remote clients join with this machine's address) and the chosen voice agent (`livekit.voiceAgents` / `agentName`: folder + command, proposed as `uv run … dev` when the folder has `uv.lock`). Restarted on save if they changed, stopped on quit or if the app dies; logs `livekit-server.log` / `voice-agent.log` next to the settings. Startup steps and health (server answers at `serverUrl`, agent runs; checked every 2 s) go out on `launcher:log`: the orb overlays the steps and joins the room after them, its call button turns into «iniciar servidor» while the server is down, and Settings → LiveKit starts, restarts or stops each one (`launcher:command`). The room token dispatches the agent by name (`EURUS_AGENT_NAME`).

Desktop notifications (`app/notice.rs`, macOS only, `mac-notification-sys`): Eurus calls the `proactiveNotice` RPC when it finishes a proactive notice; `useLiveKit.ts` forwards it as `notice:show` and Rust notifies only if no Eurus window is focused (`[notice]` lines on stderr: shown/skipped/clicked). A click focuses `input` (+ the ACP panel) and emits `notice:opened`, which the orb sends back as `noticeOpened`. Focusing any Eurus window clears the pending ones. Contract: `../agent/docs/notifications.md`.

Settings live in `~/Library/Application Support/eurus/acp-settings.json`.

## Known gaps

- Clipboard suggestions are macOS-only.
