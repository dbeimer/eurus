#![allow(unexpected_cfgs)]
//! Eurus: desktop assistant (voice + code agents) on Tauri.
//!
//! The renderer talks through `window.eurus` (src/api.ts):
//! `ipc_send`/`ipc_invoke` carry its messages to the backend in `app/`, and each window gets an
//! ordered channel (`ipc_connect`) for what the backend sends back. Started with `--eurus-mcp`,
//! this executable is instead the Eurus MCP server the code agents spawn. The ACP host that owns the
//! code agents is Eurus' (`eurus-agent/eurus/code_agents/host`); the desktop is its client.

mod acp;
mod app;
mod bridge;
mod content;
mod git;
mod host;
mod mcp;
mod oauth;
mod store;
mod launcher;
mod setup;
mod voice_agents;

use serde_json::{json, Value};
use std::sync::Mutex;
use tauri::ipc::{Channel, Response};
use tauri::{Manager, RunEvent, WebviewWindow};

/// `window.eurus` fire-and-forget: runs on the main thread, in order.
#[tauri::command]
fn ipc_send(window: WebviewWindow, channel: String, args: Vec<Value>, as_label: Option<String>) {
    let label = window.label().to_string();
    app::now_or_later(window.app_handle(), move |app, st| {
        let label = app::caller_label(st, &label, as_label.as_deref());
        app::ipc::on_send(app, st, &label, &channel, args)
    });
}

/// `window.eurus` request/reply: `{ ok, value }` or `{ ok: false, error }`.
#[tauri::command]
async fn ipc_invoke(window: WebviewWindow, channel: String, args: Vec<Value>, as_label: Option<String>) -> Result<Response, String> {
    let label = window.label().to_string();
    let app = window.app_handle().clone();
    let reply = app::main(&app, move |app, st| {
        let label = app::caller_label(st, &label, as_label.as_deref());
        app::ipc::on_invoke(app, st, &label, &channel, args)
    }).await;
    let result = match reply {
        app::ipc::Reply::Now(r) => r,
        app::ipc::Reply::Later(f) => f.await,
    };
    let body = match result {
        Ok(v) => json!({ "ok": true, "value": v }),
        Err(e) => json!({ "ok": false, "error": e }),
    };
    Ok(Response::new(body.to_string()))
}

/// The page mounted its listeners: deliver what waited (the window counts as loaded).
#[tauri::command]
fn ipc_connect(window: WebviewWindow, on_message: Channel, as_label: Option<String>) {
    // A box in the `agents` window opens its own channel under its panel's label.
    let label = match as_label {
        Some(l) if window.label() == "agents" && l.starts_with("panel-") => l,
        Some(l) if window.label() == "input" && l.starts_with("view-") => l,
        _ => window.label().to_string(),
    };
    let reconnect = window.app_handle().state::<host::Channels>().connect(&label, on_message);
    app::on_connected(window.app_handle(), &label, reconnect);
}

/// Opened from Finder, a macOS app gets a bare PATH (/usr/bin:/bin…) and would not find the
/// agents (`claude-agent-acp`, `npx`), `openspec` or the user's MCP servers. Take the login
/// shell's PATH, keeping the inherited entries it lacks. Always: a parent's PATH can look
/// complete (Homebrew) and still miss nvm, e.g. the ACP host spawned by Eurus.
fn adopt_shell_path() {
    let current = std::env::var("PATH").unwrap_or_default();
    if let Some(path) = login_shell_path() {
        let mut dirs: Vec<&str> = path.split(':').collect();
        for d in current.split(':') {
            if !d.is_empty() && !dirs.contains(&d) {
                dirs.push(d);
            }
        }
        std::env::set_var("PATH", dirs.join(":"));
        return;
    }
    // Shell failed or was too slow: at least the usual install dirs (Homebrew, uv, cargo, OrbStack).
    let home = std::env::var("HOME").unwrap_or_default();
    let extra = ["/opt/homebrew/bin", "/opt/homebrew/sbin", "/usr/local/bin", &format!("{home}/.local/bin"),
        &format!("{home}/.cargo/bin"), &format!("{home}/.orbstack/bin")].join(":");
    std::env::set_var("PATH", format!("{extra}:{current}"));
}

fn login_shell_path() -> Option<String> {
    const MARK: &str = "__EURUS_PATH__";
    let shell = std::env::var("SHELL").unwrap_or_else(|_| "/bin/zsh".into());
    let child = std::process::Command::new(shell).args(["-ilc", &format!("printf '{MARK}%s{MARK}' \"$PATH\"")])
        .stdin(std::process::Stdio::null()).stdout(std::process::Stdio::piped()).stderr(std::process::Stdio::null()).spawn().ok()?;
    // Right after login the disk is cold and the profile (nvm, conda…) takes seconds: allow 10 s.
    // ponytail: blocks startup up to 10 s if the profile hangs; move to a thread if that bites.
    let (tx, rx) = std::sync::mpsc::channel();
    std::thread::spawn(move || { let _ = tx.send(child.wait_with_output()); });
    let out = rx.recv_timeout(std::time::Duration::from_secs(10)).ok()?.ok()?;
    // Markers: profiles that echo something don't pollute the PATH.
    let text = String::from_utf8_lossy(&out.stdout).into_owned();
    let path = text.split(MARK).nth(1)?.trim().to_string();
    path.contains('/').then_some(path)
}

#[cfg_attr(mobile, tauri::mobile_entry_point)]
pub fn run() {
    // reqwest comes with `rustls-no-provider` (through the updater plugin): without a provider
    // installed, building any HTTP client panics — the `--eurus-mcp` server died at start.
    // ponytail: ring stays (no post-quantum); aws-lc-rs if that ever matters.
    #[allow(deprecated)]
    let _ = rustls::crypto::ring::default_provider().install_default();
    if std::env::args().any(|a| a == "--eurus-mcp") {
        mcp::run_server();
        return;
    }
    if std::env::args().any(|a| a == "--eurus-voice-hook") {
        mcp::run_voice_hook();
        return;
    }
    adopt_shell_path();
    tauri::Builder::default()
        .manage(host::Channels::default())
        .manage(app::Core(Mutex::new(app::State::default())))
        .plugin(tauri_plugin_dialog::init())
        .plugin(tauri_plugin_global_shortcut::Builder::new().build())
        .plugin(tauri_plugin_updater::Builder::new().build())
        .invoke_handler(tauri::generate_handler![ipc_send, ipc_invoke, ipc_connect])
        .menu(app::menu::build)
        .on_menu_event(app::menu::on_event)
        .setup(|a| {
            host::cursor_in_background();
            host::watch_presses();
            app::setup(a.handle());
            app::update::check_at_start(a.handle());
            Ok(())
        })
        .build(tauri::generate_context!())
        .expect("error while building tauri application")
        .run(|handle, event| match event {
            RunEvent::Reopen { .. } => app::on_main(handle, |app, st| app::activate(app, st)),
            // «Abrir con › Eurus» / double click on an associated file (`bundle.fileAssociations`).
            #[cfg(target_os = "macos")]
            RunEvent::Opened { urls } => {
                for url in urls.iter().filter(|u| u.scheme() == "eurus") {
                    app::finder::receive_share(handle, url);
                }
                let paths = urls.iter().filter_map(|u| u.to_file_path().ok()).map(|p| p.to_string_lossy().into_owned()).collect();
                app::finder::open_paths(handle, paths, false);
            }
            RunEvent::ExitRequested { api, code, .. } => {
                // Our own `exit(code)` goes through. Otherwise: last window gone (macOS apps stay)
                // or Cmd+Q with windows open, which runs the quit path (agents, worktrees).
                if code.is_none() {
                    api.prevent_exit();
                    if !handle.webview_windows().is_empty() {
                        app::on_main(handle, |app, st| app::quit(app, st));
                    }
                }
            }
            _ => {}
        });
}
