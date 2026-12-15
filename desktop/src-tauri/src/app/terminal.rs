//! Terminal windows (add-native-terminal): viewers of Eurus's terminals. The shells live in the
//! agent's terminal host (eurus-agent/eurus/terminals), reached over LiveKit by the orb, which is
//! in the room (`src/lib/terminalClient.ts`). Rust only routes between the two:
//!
//! - A window attaches (`terminal_attach`, its own binary `Channel`) → the orb is told
//!   `terminal:attach {id, cwd}` and opens the stream from the agent.
//! - The orb pours the stream in (`terminal:feed`) → the bytes go to that terminal's windows.
//! - Keyboard and size from a window → `terminal:op` to the orb, which calls the agent.

use super::*;
use tauri::ipc::{Channel, InvokeResponseBody};

/// `eurus`, `eurus:<name>` (`[a-z0-9-]{1,32}`) or `session:<panelId>`.
pub fn valid_id(id: &str) -> bool {
    id == "eurus"
        || id.strip_prefix("session:").is_some_and(|s| !s.is_empty())
        || id.strip_prefix("eurus:").is_some_and(valid_name)
}

fn valid_name(n: &str) -> bool {
    (1..=32).contains(&n.len()) && n.bytes().all(|b| b.is_ascii_lowercase() || b.is_ascii_digit() || b == b'-')
}

/// `terminal-eurus` / `terminal-eurus-<name>` / `terminal-<panelId>`.
pub fn window_label(id: &str) -> String {
    format!("terminal-{}", id.strip_prefix("session:").unwrap_or(id).replace(':', "-"))
}

/// A session's terminal starts in the session's folder (its worktree if it has one); the host
/// takes it only when it creates the shell.
fn session_cwd(st: &State, id: &str) -> Option<String> {
    let panel = st.panels.get(id.strip_prefix("session:")?)?;
    panel.acp.as_ref().and_then(|a| a.cwd.clone()).or_else(|| panel.data["cwd"].as_str().map(String::from))
}

/// The window `label` shows `id`: from now on it gets the bytes the orb feeds in.
pub fn attach(app: &AppHandle, st: &mut State, id: &str, label: String, channel: Channel<InvokeResponseBody>) -> Result<(), String> {
    if !valid_id(id) {
        return Err(format!("Invalid terminal id {id}"));
    }
    let views = st.terminal_views.entry(id.to_string()).or_default();
    views.retain(|(l, _)| *l != label);
    views.push((label, channel));
    // Every attach reopens the stream: a reloaded window starts empty and needs the scrollback.
    emit(app, "input", "terminal:attach", vec![json!({ "id": id, "cwd": session_cwd(st, id) })]);
    Ok(())
}

/// Bytes from the agent (base64, through the orb) for the windows of `id`.
pub fn feed(st: &mut State, id: &str, data: &str) {
    use base64::Engine;
    let Ok(bytes) = base64::engine::general_purpose::STANDARD.decode(data) else { return };
    if let Some(views) = st.terminal_views.get_mut(id) {
        views.retain(|(_, ch)| ch.send(InvokeResponseBody::Raw(bytes.clone())).is_ok());
    }
}

/// A window went away: it stops receiving; with no window left, the orb closes the stream.
/// The agent ends the shell unless another viewer watches it (Eurus's own `eurus` stays).
pub fn detach_window(app: &AppHandle, st: &mut State, label: &str) {
    let mut emptied = vec![];
    for (id, views) in st.terminal_views.iter_mut() {
        let before = views.len();
        views.retain(|(l, _)| l != label);
        if before != views.len() && views.is_empty() {
            emptied.push(id.clone());
        }
    }
    for id in emptied {
        st.terminal_views.remove(&id);
        emit(app, "input", "terminal:detach", vec![json!({ "id": id })]);
    }
}

/// The shell ended in the host: its window closes.
pub fn closed(app: &AppHandle, st: &mut State, id: &str) {
    st.terminal_views.remove(id);
    windows::close(app, st, &window_label(id));
}

/// Keyboard, size or close for the agent, through the orb (it is in the room).
pub fn op(app: &AppHandle, method: &str, payload: Value) {
    emit(app, "input", "terminal:op", vec![json!({ "method": method, "payload": payload })]);
}

/// The session is gone: so is its shell.
pub fn close_session(app: &AppHandle, st: &mut State, panel: &str) {
    let id = format!("session:{panel}");
    op(app, "terminalClose", json!({ "id": id }));
    closed(app, st, &id);
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn ids_and_labels() {
        assert!(valid_id("eurus") && valid_id("session:p1") && valid_id("eurus:logs-tauri2"));
        assert!(!valid_id("session:") && !valid_id("x") && !valid_id("eurus:") && !valid_id("eurus:Logs") && !valid_id("eurus:a/b"));
        assert!(!valid_id(&format!("eurus:{}", "a".repeat(33))));
        assert_eq!(window_label("eurus"), "terminal-eurus");
        assert_eq!(window_label("session:p1"), "terminal-p1");
        assert_eq!(window_label("eurus:logs"), "terminal-eurus-logs");
    }
}
