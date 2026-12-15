//! The confirmation window's queue: code-agent permissions from the core (answered with
//! `respond`; Eurus may answer them first by voice) and Eurus' own confirmations.

use super::*;
use std::time::Duration;

// ── Queue ───────────────────────────────────────────────────────────────────

/// Adds a request; the window shows the head. `resolver` gets the chosen option id (None = cancelled).
pub fn enqueue(app: &AppHandle, st: &mut State, request: Value, resolver: Resolver) {
    let id = request["id"].as_str().unwrap_or("").to_string();
    st.confirmation_queue.push(request);
    sessions::notify_panels_changed(app);
    st.confirmation_lookup.insert(id, resolver);
    if st.confirmation_queue.len() == 1 {
        show_window(app, st);
    } else {
        send_current(app, st);
    }
}

pub fn send_current(app: &AppHandle, st: &State) {
    let Some(current) = st.confirmation_queue.first() else { return };
    if win(app, "confirmation").is_none() {
        return;
    }
    emit(app, "confirmation", "confirmation:enqueue", vec![json!({ "request": current, "index": 1, "total": st.confirmation_queue.len() })]);
}

fn show_window(app: &AppHandle, st: &mut State) {
    if win(app, "confirmation").is_none() {
        windows::create_confirmation(app); // shown when its renderer loads
        return;
    }
    // Every new request comes to the user's Space, even if the window is up elsewhere.
    windows::show_here(app, st, "confirmation", true);
    send_current(app, st);
}

pub fn hide_if_empty(app: &AppHandle, st: &State) {
    if st.confirmation_queue.is_empty() {
        if let Some(w) = win(app, "confirmation").filter(|w| w.is_visible().unwrap_or(false)) {
            let _ = w.hide();
        }
    }
}

/// Resolves the head request with `option` and moves to the next one (or hides).
pub fn resolve_current(app: &AppHandle, st: &mut State, option: Option<String>) {
    if st.confirmation_queue.is_empty() {
        return;
    }
    let current = st.confirmation_queue.remove(0);
    sessions::notify_panels_changed(app);
    let id = current["id"].as_str().unwrap_or("").to_string();
    if let Some(resolve) = st.confirmation_lookup.remove(&id) {
        resolve(option);
    }
    if st.confirmation_queue.is_empty() {
        hide_if_empty(app, st);
    } else {
        send_current(app, st);
    }
}

/// `confirmation:respond`: the user's choice for a request (normally the head).
pub fn respond(app: &AppHandle, st: &mut State, request_id: &str, option: Option<String>) {
    if request_id.is_empty() {
        return;
    }
    if st.confirmation_queue.first().map_or(false, |h| h["id"] == request_id) {
        resolve_current(app, st, option);
        return;
    }
    // Out of order (e.g. voice resolved meanwhile): resolve it anyway so nothing is stranded.
    if let Some(resolve) = st.confirmation_lookup.remove(request_id) {
        if let Some(i) = st.confirmation_queue.iter().position(|r| r["id"] == request_id) {
            st.confirmation_queue.remove(i);
            sessions::notify_panels_changed(app);
        }
        resolve(option);
    }
    if st.confirmation_queue.is_empty() {
        hide_if_empty(app, st);
    } else {
        send_current(app, st);
    }
}

/// Request `id` was answered elsewhere: it leaves the queue without answering again.
pub fn drop_request(app: &AppHandle, st: &mut State, id: &str) {
    let Some(i) = st.confirmation_queue.iter().position(|r| r["id"] == id) else { return };
    st.confirmation_queue.remove(i);
    st.confirmation_lookup.remove(id);
    sessions::notify_panels_changed(app);
    if st.confirmation_queue.is_empty() {
        hide_if_empty(app, st);
    } else if i == 0 {
        send_current(app, st);
    }
}

fn intent(kind: &str) -> &'static str {
    let k = kind.to_lowercase();
    if k.contains("allow") { "allow" } else if k.contains("deny") || k.contains("reject") { "deny" } else { "neutral" }
}

fn details(tool_call: &Value) -> Value {
    json!({
        "title": tool_call["title"],
        "kind": if tool_call["kind"].is_string() { tool_call["kind"].clone() } else { Value::Null },
        "locations": if tool_call["locations"].is_array() { tool_call["locations"].clone() } else { Value::Null },
        "rawInput": tool_call["rawInput"],
    })
}

pub fn build_acp_request(id: &str, tool_call: &Value, options: &Value, panel: &str) -> Value {
    json!({
        "id": id, "source": "acp-tool", "panelId": panel,
        "question": tool_call["title"].as_str().filter(|t| !t.is_empty()).unwrap_or("Solicitud de permiso"),
        "details": details(tool_call),
        "options": options.as_array().into_iter().flatten().map(|o| json!({
            "id": o["optionId"], "label": o["name"], "kind": o["kind"], "intent": intent(o["kind"].as_str().unwrap_or("")),
        })).collect::<Vec<_>>(),
        "voice": null,
    })
}

pub fn build_voice_agent_request(id: &str, question: &Value, tool_call: &Value, options: &Value) -> Value {
    let q = question.as_str().filter(|q| !q.is_empty()).or_else(|| tool_call["title"].as_str()).unwrap_or("Solicitud de permiso");
    json!({
        "id": id, "source": "voice-agent", "question": q,
        "details": if tool_call.is_object() { details(tool_call) } else { Value::Null },
        "options": options.as_array().into_iter().flatten().map(|o| json!({
            "id": o["optionId"], "label": o["name"], "intent": intent(o["kind"].as_str().unwrap_or("")),
        })).collect::<Vec<_>>(),
        "voice": null,
    })
}

/// Asks the input window (where the LiveKit room lives) and waits for its `…-result` send:
/// `channel(id, ...args)` → reply. `null` without an orb or once `secs` pass.
pub async fn ask_input(app: &AppHandle, channel: &'static str, args: Vec<Value>, secs: u64) -> Value {
    let (tx, rx) = oneshot::channel();
    let sent = main(app, move |app, st| {
        if win(app, "input").is_none() || !ready(st, "input") {
            return false;
        }
        st.notice_seq += 1;
        let id = st.notice_seq;
        st.notice_replies.insert(id, tx);
        emit(app, "input", channel, [vec![json!(id)], args].concat());
        true
    }).await;
    if !sent {
        return Value::Null;
    }
    tokio::time::timeout(Duration::from_secs(secs), rx).await.ok().and_then(|r| r.ok()).unwrap_or(Value::Null)
}
