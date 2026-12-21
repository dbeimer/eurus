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

A click on a session in the main window's sidebar shows it in the conversation's place (`AgentView.tsx`, same look as Eurus'): one more viewer of the session, `sub: "view"`, label `view-<id>`, one at a time (`State.viewing`), whatever its panel is doing. Its text box writes to the agent, typed or dictated (Eurus only transcribes; a call pauses meanwhile and comes back); a call with Eurus goes on, with its controls in the header. The list (`useAgents`, `panels:list` with `all`) has every session, also those whose panel is closed, except the default assistant while unused (`sessions::listed`).

Window labels: `input`, `halo-N`, `confirmation`, `settings`, `setup`, `flows`, `context`, `agents`, `panel-<sessionId>`, `content-…` (the content id; canvas windows too).

Windows with a sidebar (`EuSplit` in `components/EuWindow.tsx`: Settings, «Contexto en vivo», «Flujos», whose editor and runs bring their own header): the sidebar runs the full height with the native lights over it, and the pane on the right carries the header (`<EuHeader lights={false} />`). «Contexto en vivo» (`ContextWindow.tsx`, `/contexto`) is the current conversation: tools and skills with their switch (`toolSet`, `skillSet`), prompt and log, fed by `context:event` (`../agent/docs/context-view.md`). The history is the main window's left sidebar (below), not a window of its own; Eurus' `client_window_show conversations` opens it (`sidebar:open`).

Main window (`input`, `InputWindow.tsx`): two views, decided by the backend's `assistant_state`. **Normal** (`listening`, `windows::expand_input`): the conversation always in view, resizable, with two bars that hide (header buttons, kept in `localStorage`): on the left `EurusSidebar.tsx` (new conversation, flows, the code agents with `+` for a new session, the whole history grouped by day, settings), where a click on a conversation goes back to it whole (`conversationResume` then `conversationRead`, `../agent/docs/conversations.md`); on the right `InfoBar.tsx`, the details of whoever is in view: for Eurus context %, model, running tasks (flow runs from `flows:state`, busy agents), tools and skills with their switch, MCPs; for an agent's session context, cost, model/mode/effort, plan, tools used, its MCP servers with a switch (`acp:setSessionMcp`, the ACP host reloads the session) and its commands. Under 860 px the right bar lies over the conversation. Commands in the text box: `/new`, `/compact` (Eurus goes on from a summary), `/historial`, `/mapa`, `/flujos`, `/contexto`; messages and bottom pill share one centred column (`--eu-column`), and only the pill's inside changes: text box or voice (`inCall`), drawn as the real sound of whoever speaks (`VoiceWave.tsx`, WebGL over an `AnalyserNode` per track: no audio, flat line). **Compact** (`idle`, `windows::collapse_input`, the header's ⤡ button): only the normal window's bottom pill, no text (in a call the voice bar; otherwise the user's last words and the call button, ⤢ opens the normal window); also what the red light leaves. Switching views never touches the call. Mic on outside a call = dictation.

Colour rule, every window: black, white and greys; what colour used to tell is told by brightness (`--color-*` in `index.css`). Only errors and destructive actions are red (`--color-danger*`). Exceptions: the green/red of a diff and the dot of an agent's profile, which the user picks. Content sits on the window itself, without a box around it; a form field is `.eu-field`. Messages of a session look the same in the main window and in its panel (`.eu-thread`, `MessageBubble quiet`).

Header rule: a window's chrome is at most two rows, and the title row comes first. The title row is three groups spread apart (space-between): lights, mark and title on the left; tabs in the middle (the outer groups share the free width, so they sit centred); actions and pin on the right (`.eu-head-start` / `.eu-tabs` / `.eu-head-end` in `EuHeader`). The tabs are always one set with the model combo's border and fill (`.eu-tabs`, like `.eu-select`), in every window. The pin is always visible. A box in `agents` has a bin instead of a close button, always visible: two clicks delete its session (`endSession`, like the sidebar). Search, filters and actions go **in the title row** (`EuHeader`: `tabs` for filters, children for search and buttons), not in a bar of their own under it; a second row only when they truly don't fit, never a third. Section navigation lives in the sidebar.

Native window controls (`openspec/changes/native-window-controls`): every window with the common header (`EuHeader`: panels, content, settings, flows, context, agents) sets `WindowSpec.native_titlebar`, which `host::create` turns into a transparent unified titlebar (empty `NSToolbar`, lights centred in a 52 px band, green = zoom, never fullscreen). The main window (`input`) sets it too, but its compact view hides the lights (`host::set_lights`). The halo, confirmation and command menu never do. The header has no close button of its own (red = `CloseRequested`); `.eu-lights` leaves room for the lights (`--eu-lights`, `--eu-titlebar` in `index.css`). The maximized state is NSWindow's (`is_maximized()`): the RPC `maximize` calls `maximize()`/`unmaximize()` and `windows::layer_sync_maximized` refreshes `listWindows` after the green button, `Resized`, resize and move.

Native instead of emulated: window drag (`startDragging`), the orb doesn't activate the app (`_setPreventsActivation:`, don't swap the class for NSPanel: tao crashes on close), NSWindow levels, fullscreen-auxiliary pinning.

`Cmd+Shift+R` / `restartApp` relaunches inside the same process (windows go, state resets; the code agents stay in the ACP host and their panels come back from its list), so `tauri dev` keeps Vite.

LiveKit is optional: the orb tries it once, quietly, at startup; Settings → LiveKit shows the room's state and connects, reconnects (fresh room = new Eurus session) or disconnects it (`livekit:status` / `livekit:command`). `launcher.rs` starts, only if not already running: the local server when `livekit.localServer` is on (off by default: `livekit-server --dev --bind 0.0.0.0`, so remote clients join with this machine's address) and the chosen voice agent (`livekit.voiceAgents` / `agentName`: folder + command, proposed as `uv run … dev` when the folder has `uv.lock`). Restarted on save if they changed, stopped on quit or if the app dies; logs `livekit-server.log` / `voice-agent.log` next to the settings. Startup steps and health (server answers at `serverUrl`, agent runs; checked every 2 s) go out on `launcher:log`: the normal view shows the current step as a system line at the end of the chat (thinking dots; on failure the error, its steps folded under it, and ✕), and joins the room after them, its call button turns into «iniciar servidor» while the server is down, and Settings → LiveKit starts, restarts or stops each one (`launcher:command`). The room token dispatches the agent by name (`EURUS_AGENT_NAME`).

First run (`setup.rs`, `SetupWindow.tsx`): until `setupDone` (or a LiveKit `serverUrl` set by hand) the app opens the `setup` window instead of the main one, which comes when it finishes or closes. A canvas with the voice pipeline (micrófono → LiveKit → turnos → STT → LLM → TTS → altavoz, the four middle blocks framed as the agent) whose camera moves to the block each stage configures: requirements first (`livekit-server`, `uv`, the agent's folder, its packages; «Instalar» runs `brew install …` / `uv sync` and streams `setup:line`), then the voice (any engine: Phonon, macOS, ElevenLabs, OpenAI; each voice tried with a click, through the agent's `python -m eurus.config.setup serve`, kept open while the window is; the text goes in as a stream when the engine takes it (otherwise sentence by sentence, `StreamAdapter`) and each audio chunk comes back as `setup:audio`, queued by the window through an `AnalyserNode`; a new line, a stage change or mute cuts the one being said), and from there every stage is spoken in it (mute in the header): `SPOKEN` in `SetupWindow.tsx`, a script per stage that says what the block is, why it matters and what each option means, while the screen keeps short titles and option tags. The end: a light runs through the chain, the blocks gather into one point and the voice wave (`VoiceWave`) is born there, drawing the closing line from the real audio; then LiveKit (this Mac's dev server or a remote one), turns and wake word, STT, LLM (model + key). The end writes the pipeline and keys through the agent's `python -m eurus.config.setup set` (`storage/config.overrides.yaml`, `.env`), saves LiveKit and the `eurus` voice agent like Settings would, and runs `launcher::sync`. Reopened from Settings → LiveKit or Eurus' `client_window_show setup`.

Desktop notifications (`app/notice.rs`, macOS only, `mac-notification-sys`): Eurus calls the `proactiveNotice` RPC when it finishes a proactive notice; `useLiveKit.ts` forwards it as `notice:show` and Rust notifies only if no Eurus window is focused (`[notice]` lines on stderr: shown/skipped/clicked). A click focuses `input` (+ the ACP panel) and emits `notice:opened`, which the orb sends back as `noticeOpened`. Focusing any Eurus window clears the pending ones. Contract: `../agent/docs/notifications.md`.

Updates (`app/update.rs`, `tauri-plugin-updater`): each start of a release build checks quietly for a newer GitHub release (`latest.json`); if there is one, the main window's sidebar shows an «Actualizar» button next to Ajustes (`eu-outline-btn`) (without one, the installed version, `v0.2.0`, in its place; both open the tab), which opens Ajustes → Actualizaciones (`UpdatesTab.tsx`, `hooks/useUpdate.ts`; the tab travels in `localStorage` `eurus.settingsTab`). That tab always shows the installed version; with a newer one, its notes (`summary`: the `* PR title` lines of the release body, which `release.yml` generates from the merged PRs) and «Actualizar» (`eu-outline-btn`, like «Buscar actualizaciones»; `update:install`: download, signature check, install, restart); otherwise «Buscar actualizaciones» (`update:check`). Windows learn of it with `update:get` / `update:state`. That signature is the updater's own key (public half in `tauri.conf.json` → `plugins.updater.pubkey`; private half `~/.tauri/eurus-updater.key`, its password in the Keychain as `eurus-updater-key-password`, both as GitHub secrets for `release.yml`), not the Developer ID. With `createUpdaterArtifacts`, a local `pnpm tauri build` needs `TAURI_SIGNING_PRIVATE_KEY` (and its password) set; `--no-bundle` doesn't.

Settings live in `~/Library/Application Support/eurus/acp-settings.json`.

## Known gaps

- Clipboard suggestions are macOS-only.
