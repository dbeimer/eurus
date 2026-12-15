---
name: aerospace-control
description: Control the AeroSpace tiling window manager on macOS via its CLI (workspaces, focus, move, layout, resize, fullscreen). Use this skill whenever the user mentions AeroSpace, tiling, switching workspaces, moving windows between workspaces, changing layout (tiles/accordion), resizing the focused window, jumping between monitors, or asks anything window-management related on macOS — even if they don't explicitly say "aerospace".
category: macos
tags: [macos, aerospace, tiling, window-manager, productivity]
version: "1.0"
---

# Control AeroSpace from the CLI

[AeroSpace](https://github.com/nikitabobko/AeroSpace) is an i3-like tiling window manager for macOS. Every action is exposed through the `aerospace` CLI, so the same commands a hotkey would trigger can be run from a script, a tool call, or — in this project — by Hermes on the user's behalf.

## When to use this skill
The user wants to:
- Move focus between windows, workspaces, or monitors.
- Move the focused window into another workspace or monitor.
- Change the tiling layout (tiles, accordion, floating, horizontal/vertical).
- Resize, split, join, or fullscreen the focused window.
- Inspect what's currently open (`list-windows`, `list-workspaces`).
- IMPORTANT: Before moving a window by direction, ensure focus is on the correct window. If moving a specific app, verify its window ID first.
- Reload the AeroSpace config or activate a binding mode.

If you see a request like *"llevá esta ventana al workspace 3"*, *"poné Chrome en accordion"*, *"qué hay abierto en el monitor principal"*, this skill applies.

## Mental model
- **Workspaces** are named (numbers like `1..10` or letters like `A`, `B`, `M`). Names are user-defined in `~/.config/aerospace/aerospace.toml`.
- **Layouts** are per-container. The useful ones are `tiles` (split), `accordion` (stacked), and `floating` (macOS native).
- **Direction commands** take `left|down|up|right`. Many also accept `next|prev` for traversal.
- **Binding modes** (`main`, `service`, …) only affect *keyboard hotkeys*, **not** the CLI. See the binding-modes section below — this is the part most people get wrong.
- Everything is **idempotent and read-safe to inspect** — `list-*` commands never mutate state.

## Binding modes (important — read this first)
The user's config splits hotkeys across modes. `main` holds the everyday ones (focus, move, workspace, resize, `layout tiles` / `accordion`). `service` holds the more structural / destructive ones, and each `service` binding executes its command *and then bounces back to `main`*:

```toml
[mode.service.binding]
esc       = ['reload-config', 'mode main']
r         = ['flatten-workspace-tree', 'mode main']
f         = ['layout floating tiling', 'mode main']     # toggle floating ↔ tiling
backspace = ['close-all-windows-but-current', 'mode main']
alt-shift-h/j/k/l = ['join-with <dir>', 'mode main']
```

So from a **user-of-the-keyboard** point of view, "toggle floating" feels like: enter service mode → press `f` → back to main. That mental split is real and worth respecting in voice phrasing.

But from a **CLI / Hermes** point of view there are two truths to keep straight:

### 1. Direct CLI commands ignore the active mode — prefer this path
```bash
aerospace layout floating tiling     # works from ANY mode, including main
aerospace flatten-workspace-tree     # same
aerospace reload-config              # same
aerospace close-all-windows-but-current
aerospace join-with right
```
The active binding mode does **not** gate `aerospace <subcommand>` calls. This is the default, simplest, and most reliable way for Hermes to act. No mode juggling, no leftover state.

### 2. Emulate the actual hotkey via `mode` + `trigger-binding` — only when you specifically want hotkey semantics
Use this only if the goal is "press the user's hotkey for me" (e.g. honoring a multi-step service binding exactly, or testing config changes):
```bash
aerospace mode service
aerospace trigger-binding f --mode service
# the binding itself contains `mode main`, so we land back in main automatically
```
If the binding you're emulating does **not** include `mode main` at the end, add it yourself:
```bash
aerospace mode service
aerospace trigger-binding <key> --mode service
aerospace mode main                  # safety: never leave the user stranded in service
```

### Rule of thumb for Hermes
- **Default to path 1 (direct CLI).** It's stateless and matches the user's intent ("toggle floating") without caring which mode they were in.
- Use path 2 only when the user literally says *"press my hotkey for X"* or *"do it like service mode would"*.
- **Never leave the user in a non-`main` mode.** If you switch into `service` (or any custom mode), always end with `aerospace mode main` unless the triggered binding does it for you.

### Commands the user has wired into `service` (per their config)
Treat these as semantically "service-mode actions" even when invoked via CLI — useful for voice phrasing and for deciding whether confirmation is warranted (some are destructive):

| Service binding | CLI equivalent                              | Destructive? |
| --------------- | ------------------------------------------- | ------------ |
| `esc`           | `aerospace reload-config`                   | no           |
| `r`             | `aerospace flatten-workspace-tree`          | no (structural reset) |
| `f`             | `aerospace layout floating tiling`          | no (toggle)  |
| `backspace`     | `aerospace close-all-windows-but-current`   | **yes — confirm first** |
| `alt-shift-h/j/k/l` | `aerospace join-with left/down/up/right` | no (structural) |

## Core commands

### Workspaces
```bash
aerospace workspace 3                       # focus workspace "3"
aerospace workspace next                    # next workspace (by config order)
aerospace workspace prev --wrap-around
aerospace workspace-back-and-forth          # toggle with previous workspace
aerospace summon-workspace 5                # bring workspace 5 to the focused monitor
aerospace move-node-to-workspace 4          # move focused window to workspace 4
aerospace move-node-to-workspace --focus-follows-window 4
aerospace list-workspaces --focused
aerospace list-workspaces --all
aerospace list-workspaces --monitor 1 --visible
```

### Focus & windows
```bash
aerospace focus left|down|up|right          # move focus in a direction
aerospace focus dfs-next                    # traverse tree order
aerospace focus-back-and-forth              # last-focused window
aerospace close                             # close focused window
aerospace close-all-windows-but-current
aerospace list-windows --focused --json
aerospace list-windows --workspace 3
aerospace list-windows --all
```

### Move / swap
```bash
aerospace move left|down|up|right           # move focused node within the tree
aerospace swap left|down|up|right           # swap with neighbor
aerospace move-node-to-monitor next
aerospace move-workspace-to-monitor --wrap-around next
```

### Layout
```bash
aerospace layout tiles                      # split mode
aerospace layout accordion                  # stacked mode
aerospace layout horizontal vertical        # toggle split orientation
aerospace layout floating tiling            # toggle floating vs tiled
aerospace split horizontal|vertical|opposite
aerospace join-with left|down|up|right      # merge into neighbor container
aerospace flatten-workspace-tree            # collapse nested containers
aerospace balance-sizes                     # equalize sibling sizes
```

### Resize & fullscreen
```bash
aerospace resize smart +50                  # grow along the "smart" axis
aerospace resize width -100
aerospace resize height +80
aerospace fullscreen                        # toggle
aerospace fullscreen on  --no-outer-gaps
aerospace fullscreen off
aerospace macos-native-fullscreen           # native green-button fullscreen
aerospace macos-native-minimize
```

### Monitors
```bash
aerospace focus-monitor next|prev
aerospace focus-monitor left|right
aerospace list-monitors
```

### Modes & config
```bash
aerospace mode main                         # activate a binding mode from config
aerospace list-modes
aerospace reload-config
aerospace config --get gaps.inner.horizontal
aerospace enable toggle                     # pause/resume tiling
```

## Patterns

### "Move this window to workspace N and follow it"
Use `--focus-follows-window` so focus doesn't get left behind:
```bash
aerospace move-node-to-workspace --focus-follows-window 4
```

### "What app is currently focused?"
```bash
aerospace list-windows --focused --json
```
Returns a JSON array with `window-id`, `app-name`, `window-title`. Parse the first element.

### "Show me everything open, grouped by workspace"
```bash
aerospace list-windows --all --format "%{workspace}|%{app-name}|%{window-title}"
```

### "Toggle a window between tiled and floating"
```bash
aerospace layout floating tiling
```
Passing both values toggles between them.

### "Resize without thinking about axis"
`smart` picks width or height based on the parent container's orientation — preferable for voice commands:
```bash
aerospace resize smart +60
aerospace resize smart-opposite -60
```

## Voice-friendly mappings (for Hermes)
When the user asks in natural language, map to these commands:

| Phrase (es/en)                          | Command                                              |
| --------------------------------------- | ---------------------------------------------------- |
| "workspace 3", "ir al 3"                | `aerospace workspace 3`                              |
| "siguiente workspace"                   | `aerospace workspace next --wrap-around`             |
| "mové esto al workspace N"              | `aerospace move-node-to-workspace --focus-follows-window N` |
| "foco a la izquierda/derecha/arriba/abajo" | `aerospace focus <dir>`                           |
| "pantalla completa"                     | `aerospace fullscreen`                               |
| "layout en pestañas/accordion"          | `aerospace layout accordion`                         |
| "dividir horizontal/vertical"           | `aerospace split horizontal\|vertical`               |
| "cerrar ventana"                        | `aerospace close`                                    |
| "qué tengo abierto"                     | `aerospace list-windows --all --json`                |
| "monitor siguiente"                     | `aerospace focus-monitor next`                       |
| "recargar config"                       | `aerospace reload-config`                            |

## Failure handling
- Most commands exit `0` even when they no-op (e.g. focusing the edge of the screen). Pass `--fail-if-noop` when you need to detect that the action did nothing.
- If `aerospace` returns "AeroSpace server is not running", the user has the CLI installed but the app isn't open — surface that clearly instead of retrying.
- `reload-config` will print syntax errors from `~/.aerospace.toml` to stderr; relay them verbatim, they're already actionable.

## Config location
- `~/.aerospace.toml` (preferred)
- `~/.config/aerospace/aerospace.toml`

Use `aerospace config --get <key>` to read individual options instead of parsing the TOML yourself.
