//! Code-agent panels. The sessions live in the ACP host (Eurus' `eurus/code_agents/host`, reached through `core_link`);
//! each panel or box is a viewer of the session with its id. This file keeps the windows,
//! mirrors the ACP host's list and turns ACP host events into what the panels already understand.

use super::*;
use crate::acp;
use crate::host::{Rect, WindowSpec};

pub fn generate_chat_id(st: &mut State) -> String {
    st.chat_counter += 1;
    format!("acp-{}-{}", now_ms(), st.chat_counter)
}

pub fn notify_panels_changed(app: &AppHandle) {
    broadcast(app, "panels:changed", vec![]);
}

pub fn broadcast_active_panel(app: &AppHandle, st: &State) {
    if win(app, "input").is_none() {
        return;
    }
    let target = st.active_chat_panel.clone().or_else(|| st.default_assistant.clone());
    let payload = match target.as_ref().and_then(|id| st.panels.get(id).map(|p| (id, p))) {
        None => Value::Null,
        Some((id, p)) => {
            let a = p.acp.as_ref();
            json!({
                "panelId": id,
                "profileName": a.and_then(|a| a.profile_name.clone()),
                "cwd": a.and_then(|a| a.cwd.clone()).or_else(|| p.data["cwd"].as_str().map(String::from)),
                "connected": a.map_or(false, |a| a.connected()),
                "isDefault": st.default_assistant.as_deref() == Some(id.as_str()),
            })
        }
    };
    emit(app, "input", "active-panel:changed", vec![payload]);
}

// ── Panel windows ───────────────────────────────────────────────────────────

/// A session panel that can live as a box in the `agents` window. The default assistant and
/// static (non-chat) panels keep their own window.
fn hostable(data: &Value) -> bool {
    data["isChat"] == true && data["hidden"] != true && data["isDefaultAssistant"] != true
}

pub fn create_panel_window(app: &AppHandle, st: &mut State, id: &str, data: Value, steal_focus: bool) {
    let is_chat = data["isChat"] == true;
    let hidden = data["hidden"] == true;
    let host_it = hostable(&data);
    let default = data["isDefaultAssistant"] == true;
    st.panels.insert(id.to_string(), Panel { data, acp: None, steal_focus, ended: false });
    st.panel_order.push(id.to_string());
    if host_it {
        st.hosted.insert(id.to_string());
        broadcast_agents(app);
    } else if !is_chat || default {
        open_native_panel(app, st, id, is_chat);
    }
    // A hidden panel becomes active only once shown and focused.
    if is_chat && !hidden {
        st.active_chat_panel = Some(id.to_string());
        broadcast_active_panel(app, st);
    }
}

fn open_native_panel(app: &AppHandle, st: &State, id: &str, is_chat: bool) {
    let saved = store::window_position("panel");
    let (w, h) = match (&saved, is_chat) {
        (Some(s), true) => (s["width"].as_f64().unwrap_or(520.0), s["height"].as_f64().unwrap_or(620.0)),
        (_, true) => (520.0, 620.0),
        _ => (340.0, 250.0),
    };
    let offset = st.panels.len().saturating_sub(1) as f64 * 30.0;
    let b = host::primary_display(app).bounds;
    let (x, y) = match &saved {
        Some(s) => (s["x"].as_f64().unwrap_or(0.0) + offset, s["y"].as_f64().unwrap_or(0.0) + offset),
        None => ((b.x + (b.width - w) / 2.0).round() + offset, (b.y + (b.height - h) / 2.0).round() + offset),
    };
    let mut spec = WindowSpec::new(&panel_label(id), &format!("window=panel&id={id}"), Rect { x, y, width: w, height: h });
    spec.min = Some((280.0, 180.0));
    spec.vibrancy = windows::current_vibrancy();
    spec.native_titlebar = true;
    windows::open(app, spec);
}

pub fn broadcast_agents(app: &AppHandle) {
    emit(app, "agents", "agents:changed", vec![]);
}

pub fn in_mosaic(app: &AppHandle, st: &State, id: &str) -> bool {
    st.hosted.contains(id) && visible(app, "agents")
}

pub fn new_chat(app: &AppHandle, st: &mut State, cwd: Option<String>, from_agents: bool) {
    let id = generate_chat_id(st);
    let mut data = json!({ "id": id, "isChat": true });
    if let Some(cwd) = cwd {
        data["cwd"] = json!(cwd);
    }
    if from_agents || visible(app, "agents") {
        data["fromAgents"] = json!(true);
    }
    create_panel_window(app, st, &id, data, true);
    if from_agents {
        return;
    }
    show_panel(app, st, &id, true);
    if in_mosaic(app, st, &id) {
        return;
    }
    let app = app.clone();
    spawn(async move {
        if let Err(e) = initialize_panel(&app, &id, None).await {
            main(&app, move |app, st| {
                if let Some(p) = st.panels.get_mut(&id) {
                    p.ended = true;
                }
                close_panel(app, st, &id);
                emit(app, "input", "agent-view:open", vec![json!({ "session": Value::Null, "error": e })]);
            }).await;
        }
    });
}

/// The panel's renderer loaded for the first time.
pub fn on_panel_loaded(app: &AppHandle, st: &mut State, id: &str) {
    let Some(p) = st.panels.get(id) else { return };
    if p.data["isDefaultAssistant"] == true && p.acp.is_none() {
        // Pre-warm the default assistant: the ACP host starts its agent before the first use.
        let (app2, id2, cwd) = (app.clone(), id.to_string(), p.data["cwd"].as_str().map(String::from));
        spawn(async move {
            if let Err(e) = initialize_panel(&app2, &id2, cwd).await {
                eprintln!("[default-assistant] pre-init failed: {e}");
            }
        });
    }
    if p.data["hidden"] == true {
        return;
    }
    let focus = p.steal_focus;
    if st.hosted.contains(id) {
        windows::track_show(app, st, &panel_label(id));
        return;
    }
    windows::show_here(app, st, &panel_label(id), focus);
    windows::input_show_inactive(app);
}

pub fn show_panel(app: &AppHandle, st: &mut State, id: &str, focus: bool) -> bool {
    if !st.panels.contains_key(id) {
        return false;
    }
    if let Some(p) = st.panels.get_mut(id) {
        if p.data["hidden"] == true && p.data["isDefaultAssistant"] != true {
            core_link::send("hide", json!({ "id": id, "hidden": false }));
        }
        p.data["hidden"] = json!(false);
    }
    if !panel_open(app, st, id) {
        if hostable(&st.panels[id].data) {
            st.hosted.insert(id.to_string());
            broadcast_agents(app);
        } else {
            open_native_panel(app, st, id, true);
            return true;
        }
    }
    if !st.hosted.contains(id) {
        if !visible(app, &panel_label(id)) {
            windows::show_here(app, st, &panel_label(id), focus);
        }
    } else if visible(app, "agents") {
        windows::focus_box(app, st, id);
    } else {
        windows::show_input(app, st);
        windows::expand_input(app, st);
        notify_panels_changed(app);
        emit(app, "input", "agent-view:open", vec![json!({ "session": id })]);
    }
    true
}

/// A routine's session in the main window, only to be watched: its panel stays hidden. Eurus just
/// opened it, so the list is read again before asking the window for it.
pub async fn show_routine(app: &AppHandle, id: String) {
    refresh(app).await;
    main(app, move |app, st| {
        if st.panels.contains_key(&id) {
            windows::show_input(app, st);
            windows::expand_input(app, st);
            notify_panels_changed(app);
            emit(app, "input", "agent-view:open", vec![json!({ "session": id })]);
        }
    }).await;
}

fn is_routine(st: &State, id: &str) -> bool {
    st.core_sessions.iter().any(|s| s["session"] == id && s["kind"] == "routine")
}

pub fn show_in_mosaic(app: &AppHandle, st: &mut State, id: &str) {
    if st.panels.get(id).map_or(false, |p| p.data["isChat"] == true && p.data["isDefaultAssistant"] != true) {
        windows::show_agents(app, st, true);
        if visible(app, "agents") {
            show_panel(app, st, id, true);
        } else if st.hosted.insert(id.to_string()) {
            if let Some(p) = st.panels.get_mut(id) {
                p.data["hidden"] = json!(false);
            }
            core_link::send("hide", json!({ "id": id, "hidden": false }));
            broadcast_agents(app);
        }
    } else {
        show_panel(app, st, id, true);
    }
}

pub fn on_panel_closed(app: &AppHandle, st: &mut State, id: &str) {
    if st.default_assistant.as_deref() == Some(id) {
        st.default_assistant = None;
    }
    if st.hosted.remove(id) {
        app.state::<host::Channels>().forget(&panel_label(id));
        windows::layer_remove(app, st, id);
        broadcast_agents(app);
        // Last box gone: nothing left to show, the window goes with it.
        if st.hosted.is_empty() && win(app, "agents").is_some() {
            windows::close(app, st, "agents");
        }
    }
    let Some(closed) = st.panels.remove(id) else { return };
    st.panel_order.retain(|p| p != id);
    // Content windows opened by this panel go with it.
    let owned: Vec<String> = st.contents.iter()
        .filter(|(_, c)| c.data["source"]["sourceType"] == "panel" && c.data["source"]["sourceId"] == id)
        .map(|(k, _)| k.clone()).collect();
    for cid in owned {
        windows::close(app, st, &cid);
    }
    if st.viewing.as_deref() != Some(id) {
        st.pending_edits.retain(|_, p| p != id); // the main window's view still answers them
    }
    // Closing the panel only hides the session: it keeps working and stays in the list, so
    // Eurus can bring it back (`acp.show`). Ending it is Eurus's `acp_session` end.
    if closed.data["isChat"] == true && !closed.ended && !st.quitting {
        core_link::send("hide", json!({ "id": id, "hidden": true }));
    }
    if st.active_chat_panel.as_deref() == Some(id) {
        st.active_chat_panel = st.panel_order.iter()
            .find(|p| st.panels.get(*p).map_or(false, |x| x.data["isChat"] == true) && panel_open(app, st, p))
            .cloned();
        broadcast_active_panel(app, st);
    }
    if st.panels.is_empty() && win(app, "input").is_none() {
        set_assistant_state(app, st, "idle");
    }
}

pub fn close_panel(app: &AppHandle, st: &mut State, id: &str) {
    if st.hosted.contains(id) || win(app, &panel_label(id)).is_none() {
        on_panel_closed(app, st, id);
    } else {
        windows::close(app, st, &panel_label(id));
    }
}

// ── Routing ─────────────────────────────────────────────────────────────────

/// `message:send` from the orb: typed text is for Eurus only. Agents get direct messages in
/// their own panel box; with Eurus away the orb keeps the text and sends nothing.
pub fn message_send(app: &AppHandle, st: &mut State, message: Value, _opts: Value) {
    if st.voice_agent_active {
        emit(app, "input", "input:send-to-voice", vec![message]);
    }
}

/// Worth listing: every session, shown or not (closing its panel only hides it), except the
/// default assistant while nobody has used it.
fn listed(s: &Value) -> bool {
    s["default"] != true || s["hidden"] != true || s["busy"] == true || !s["title"].is_null() || !s["stopReason"].is_null()
}

/// The ACP host's sessions as it last listed them (its real state), with the one the user is in
/// as `isActive`. `all`: also those whose panel is closed (the sidebar and the drawer reach any of
/// them); otherwise only those with an open panel.
pub fn sessions_list(app: &AppHandle, st: &State, all: bool) -> Vec<Value> {
    st.core_sessions.iter().filter(|s| {
        if all { listed(s) } else { s["session"].as_str().map_or(false, |id| panel_open(app, st, id)) }
    }).map(|s| {
        let mut s = s.clone();
        s["isActive"] = json!(st.active_chat_panel.as_deref() == s["session"].as_str());
        s["mosaic"] = json!(s["session"].as_str().map_or(false, |id| in_mosaic(app, st, id)));
        s
    }).collect()
}

pub fn editor_get_context(app: &AppHandle, st: &State) -> Value {
    let Some(id) = &st.active_content else { return Value::Null };
    let Some(ctx) = st.editor_contexts.get(id) else { return Value::Null };
    let mut result = ctx.clone();
    if let Some(c) = st.contents.get(id) {
        if !c.data["source"].is_null() {
            result["source"] = c.data["source"].clone();
        }
    }
    if let Some(path) = ctx["path"].as_str() {
        let mut candidates = Vec::new();
        for pid in &st.panel_order {
            let Some(p) = st.panels.get(pid) else { continue };
            if p.data["isChat"] != true || !panel_open(app, st, pid) {
                continue;
            }
            let cwd = p.acp.as_ref().and_then(|a| a.cwd.clone()).or_else(|| p.data["cwd"].as_str().map(String::from));
            if let Some(cwd) = cwd.filter(|c| path.starts_with(c.as_str())) {
                candidates.push(json!({ "sessionId": pid, "cwd": cwd, "connected": p.acp.is_some() }));
            }
        }
        if !candidates.is_empty() {
            result["candidateSessions"] = Value::Array(candidates);
        }
    }
    result
}

// ── Core ────────────────────────────────────────────────────────────────────

/// Connected (first time or after the ACP host restarted) and after a self-relaunch: mirror the
/// list, re-attach what the panels show, pick up pending requests, start the default assistant.
pub async fn on_core_connected(app: &AppHandle) {
    refresh(app).await;
    let viewing = main(app, |_, st| st.panels.iter().filter(|(_, p)| p.acp.as_ref().map_or(false, |a| a.attached)).map(|(id, _)| id.clone()).collect::<Vec<_>>()).await;
    for id in viewing {
        if let Err(e) = core_link::call("attach", json!({ "id": id, "sub": id })).await {
            eprintln!("[acp-host] re-attach {id}: {e}");
        }
    }
    if let Some(id) = main(app, |_, st| st.viewing.clone()).await {
        let _ = core_link::call("attach", json!({ "id": id, "sub": VIEW })).await;
    }
    if let Ok(r) = core_link::call("requests", json!({})).await {
        let list = r["requests"].as_array().cloned().unwrap_or_default();
        main(app, move |app, st| {
            for request in list {
                on_request(app, st, request);
            }
        }).await;
    }
    main(app, |app, st| {
        let core_default = st.core_sessions.iter().any(|s| s["default"] == true);
        if !core_default && st.default_assistant.is_none() {
            spawn_default_assistant(app, st);
        }
    }).await;
}

/// The connection dropped: what the ACP host waited on cannot be answered from here any more.
pub fn on_core_lost(app: &AppHandle, st: &mut State) {
    let ids: Vec<String> = st.confirmation_queue.iter().filter(|r| r["source"] == "acp-tool" || r["source"] == "question").filter_map(|r| r["id"].as_str().map(String::from)).collect();
    for id in ids {
        confirm::drop_request(app, st, &id);
    }
    for (rid, panel) in std::mem::take(&mut st.pending_edits) {
        emit_session(app, st, &panel, "acp:edit-resolved", json!({ "requestId": rid }));
    }
}

async fn refresh(app: &AppHandle) {
    match core_link::call("list", json!({})).await {
        Ok(r) => {
            let list = r["sessions"].as_array().cloned().unwrap_or_default();
            main(app, move |app, st| mirror(app, st, list)).await;
        }
        Err(e) => eprintln!("[acp-host] list: {e}"),
    }
}

/// Every session has a panel (the default assistant hidden); a panel whose session the
/// ACP host no longer has closes without ending anything.
fn mirror(app: &AppHandle, st: &mut State, list: Vec<Value>) {
    st.core_sessions = list.clone();
    let ids: HashSet<String> = list.iter().filter_map(|s| s["session"].as_str().map(String::from)).collect();
    for s in &list {
        let Some(id) = s["session"].as_str().map(String::from) else { continue };
        if !st.panels.contains_key(&id) {
            let default = s["default"] == true;
            let mut data = json!({ "id": id, "isChat": true, "cwd": s["cwd"], "known": true });
            if default || s["hidden"] == true {
                data["hidden"] = json!(true);
            }
            if default {
                data["isDefaultAssistant"] = json!(true);
                st.default_assistant = Some(id.clone());
            }
            if !s["worktree"].is_null() {
                data["worktree"] = s["worktree"].clone();
            }
            create_panel_window(app, st, &id, data, false);
            if let Some(bounds) = st.saved_bounds.remove(&id) {
                if !st.hosted.contains(&id) {
                    desktop_state::place(app, &panel_label(&id), &bounds);
                }
            }
        }
        if let Some(p) = st.panels.get_mut(&id) {
            p.data["known"] = json!(true);
            if let Some(a) = p.acp.as_mut() {
                a.busy = s["busy"] == true;
                a.failed = s["state"] == "error";
                a.last_stop_reason = s["stopReason"].clone();
            }
        }
    }
    let gone: Vec<String> = st.panels.iter()
        .filter(|(id, p)| p.data["known"] == true && !ids.contains(*id))
        .map(|(id, _)| id.clone()).collect();
    for id in gone {
        if let Some(p) = st.panels.get_mut(&id) {
            p.ended = true;
        }
        close_panel(app, st, &id);
    }
    notify_panels_changed(app);
    broadcast_agents(app); // the boxes' state (working…) comes from this list
    broadcast_agents(app);
}

/// An event from the ACP host, on the main thread.
pub fn on_core_event(app: &AppHandle, st: &mut State, msg: Value) {
    let ev = msg["ev"].as_str().unwrap_or("").to_string();
    let ev = ev.as_str();
    if let Some(id) = msg["id"].as_str().filter(|_| msg.get("sub").is_some()).map(String::from) {
        return on_session_event(app, st, &id, ev, msg);
    }
    match ev {
        "sessions" | "closed" => {
            let app = app.clone();
            spawn(async move { refresh(&app).await });
        }
        "request" => on_request(app, st, msg["request"].clone()),
        "card" => confirm::card_changed(app, st, &msg),
        "resolved" => {
            let Some(rid) = msg["request"].as_str() else { return };
            confirm::drop_request(app, st, rid);
            if let Some(panel) = st.pending_edits.remove(rid) {
                emit_session(app, st, &panel, "acp:edit-resolved", json!({ "requestId": rid }));
            }
        }
        _ => {} // notice, tool_call: Eurus' business
    }
}

/// A permission goes to the confirmation window; a file write to its panel's diff card.
/// Whoever answers first (here, another client, Eurus by voice) wins.
fn on_request(app: &AppHandle, st: &mut State, request: Value) {
    let Some(rid) = request["id"].as_str().map(String::from) else { return };
    let session = request["session"].as_str().unwrap_or("").to_string();
    if request["kind"] == "write" {
        if !panel_open(app, st, &session) && st.viewing.as_deref() != Some(session.as_str()) {
            return;
        }
        st.pending_edits.insert(rid.clone(), session.clone());
        emit_session(app, st, &session, "acp:edit-pending", edit_card(&request));
        return;
    }
    if st.confirmation_lookup.contains_key(&rid) {
        return;
    }
    if request["kind"] == "question" {
        // Answered through `confirm::answer_question`: no resolver to call.
        return confirm::enqueue(app, st, confirm::build_question_request(&request), Box::new(|_| {}));
    }
    let card = confirm::build_acp_request(&rid, &request["toolCall"], &request["options"], &session);
    let r2 = rid.clone();
    confirm::enqueue(app, st, card, Box::new(move |option| {
        core_link::send("respond", json!({ "request": r2, "option": option }));
    }));
}

fn edit_card(request: &Value) -> Value {
    json!({
        "requestId": request["id"], "path": request["path"], "oldText": request["oldText"], "newText": request["newText"], "isNew": request["isNew"],
    })
}

/// To the session's panel and, if the main window shows it, to its view.
fn emit_session(app: &AppHandle, st: &State, id: &str, channel: &str, arg: Value) {
    if st.viewing.as_deref() == Some(id) {
        emit(app, &view_label(id), channel, vec![arg.clone()]);
    }
    if ready(st, &panel_label(id)) {
        emit(app, &panel_label(id), channel, vec![arg]);
    }
}

fn on_session_event(app: &AppHandle, st: &mut State, id: &str, ev: &str, msg: Value) {
    // The ACP host sends each viewer its own copy.
    let label = if msg["sub"] == VIEW {
        if st.viewing.as_deref() != Some(id) {
            // The view is gone, but a turn it sent still waits for its end (with no panel open,
            // no other copy comes).
            if ev == "turn_ended" {
                if let Some(tx) = msg["turnId"].as_str().and_then(|t| st.turn_waiters.remove(t)) {
                    if let Some(a) = st.panels.get_mut(id).and_then(|p| p.acp.as_mut()) {
                        a.busy = false;
                    }
                    notify_panels_changed(app);
                    let _ = tx.send(json!({ "stopReason": msg["stopReason"], "error": msg["error"] }));
                }
            }
            return;
        }
        view_label(id)
    } else {
        panel_label(id)
    };
    let live = msg["sub"] == VIEW || ready(st, &label);
    let emit = |channel: &str, args: Vec<Value>| if live { emit(app, &label, channel, args) };
    match ev {
        "update" => {
            let update = msg["update"].clone();
            if let Some(a) = st.panels.get_mut(id).and_then(|p| p.acp.as_mut()) {
                match update["sessionUpdate"].as_str().unwrap_or("") {
                    "available_commands_update" => {
                        a.commands = update["availableCommands"].as_array().into_iter().flatten().map(|c| json!({
                            "name": c["name"], "description": c["description"], "hint": c["input"]["hint"],
                        })).collect();
                        let commands = Value::Array(a.commands.clone());
                        if st.active_chat_panel.as_deref() == Some(id) && win(app, "input").is_some() {
                            super::emit(app, "input", "slash:commands-updated", vec![commands]);
                        }
                    }
                    "plan" => a.plan = Some(if update["entries"].is_array() { update["entries"].clone() } else { json!([]) }),
                    "config_option_update" => {
                        if let Some(s) = acp::state_from(&update) {
                            a.options = Some(s);
                        }
                    }
                    _ => {}
                }
            }
            emit("acp:update", vec![update]);
        }
        "turn_ended" => {
            if let Some(a) = st.panels.get_mut(id).and_then(|p| p.acp.as_mut()) {
                a.busy = false;
                a.last_stop_reason = msg["stopReason"].clone();
            }
            notify_panels_changed(app);
            emit("acp:turn-ended", vec![json!({ "stopReason": msg["stopReason"] })]);
            if let Some(tx) = msg["turnId"].as_str().and_then(|t| st.turn_waiters.remove(t)) {
                let _ = tx.send(json!({ "stopReason": msg["stopReason"], "error": msg["error"] }));
            }
        }
        "error" => {
            let text = msg["message"].as_str().unwrap_or("").to_string();
            if text.starts_with("Agent process exited") {
                if let Some(a) = st.panels.get_mut(id).and_then(|p| p.acp.as_mut()) {
                    a.connected = false;
                    a.failed = true;
                    a.busy = false;
                }
            }
            emit("acp:error", vec![json!(text)]);
        }
        _ => {}
    }
}

// ── Panel ↔ session ────────────────────────────────────────────────────

/// `acp:initialize` and the default-assistant pre-warm: open the session with this
/// panel's id (created if new, shared if it exists) and attach the panel to it. A session that
/// already ran comes with `reattached` + its replay, like a reloaded panel.
pub async fn initialize_panel(app: &AppHandle, panel: &str, cwd: Option<String>) -> Result<Value, String> {
    let p = panel.to_string();
    let (data, current) = main(app, move |_, st| (st.panels.get(&p).map(|x| x.data.clone()), st.current_cwd.clone())).await;
    let data = data.ok_or("No panel")?;
    let default = data["isDefaultAssistant"] == true;
    let cwd = data["cwd"].as_str().map(String::from).or(cwd).unwrap_or(current);
    let opened = core_link::call("open", json!({
        "id": panel, "cwd": cwd, "profile": data["profileIdOverride"], "model": data["modelIdOverride"], "mode": data["modeOverride"],
        "worktree": data["worktree"], "default": default, "hidden": default, "isolate": !default && data["isolate"] != false,
    })).await?;
    let att = core_link::call("attach", json!({ "id": panel, "sub": panel })).await?;
    let init = att["init"].clone();
    if !init.is_object() {
        return Err("Session not ready".into());
    }
    let replay = att["replay"].as_array().cloned().unwrap_or_default();
    let mut result = init.clone();
    if opened["existed"] == true || !replay.is_empty() || att["busy"] == true {
        result["reattached"] = json!(true);
        result["busy"] = att["busy"].clone();
        result["replay"] = Value::Array(replay);
        result["replayTrimmed"] = att["replayTrimmed"].clone();
    }
    let (p, requests) = (panel.to_string(), att["requests"].as_array().cloned().unwrap_or_default());
    main(app, move |app, st| {
        if let Some(x) = st.panels.get_mut(&p) {
            x.data["known"] = json!(true);
            if let Some(c) = init["cwd"].as_str() {
                x.data["cwd"] = json!(c);
            }
            let attached = x.acp.as_ref().map_or(false, |a| a.attached);
            x.acp = Some(Acp {
                connected: true, attached,
                session_id: init["sessionId"].as_str().map(String::from),
                cwd: init["cwd"].as_str().map(String::from),
                profile_name: init["profileName"].as_str().map(String::from),
                commands: att["commands"].as_array().cloned().unwrap_or_default(),
                busy: att["busy"] == true,
                options: Some(json!({ "models": init["models"], "effort": init["effort"], "agent": init["agent"], "mode": init["mode"] })),
                ..Default::default()
            });
        }
        for r in requests {
            on_request(app, st, r);
        }
        broadcast_active_panel(app, st);
    }).await;
    Ok(result)
}

// ── The main window's view ──────────────────────────────────────────────────

/// `sub` of the main window's viewer in the ACP host.
pub const VIEW: &str = "view";

/// The main window shows session `id`: it is now the one the user is in.
pub fn start_view(app: &AppHandle, st: &mut State, id: &str) {
    if st.viewing.as_deref() != Some(id) {
        end_view(app, st);
    }
    st.viewing = Some(id.to_string());
    if is_routine(st, id) {
        return; // only watched: nothing is sent to it
    }
    st.active_chat_panel = Some(id.to_string());
    broadcast_active_panel(app, st);
    core_link::send("active", json!({ "id": id }));
}

pub fn end_view(app: &AppHandle, st: &mut State) {
    let Some(id) = st.viewing.take() else { return };
    if !panel_open(app, st, &id) {
        st.pending_edits.retain(|_, p| *p != id); // nobody left to answer them here
    }
    app.state::<host::Channels>().forget(&view_label(&id));
    core_link::send("detach", json!({ "id": id, "sub": VIEW }));
    if is_routine(st, &id) {
        // The host closes it with its last viewer: its hidden panel must not count as one.
        core_link::send("detach", json!({ "id": id, "sub": id }));
        if let Some(p) = st.panels.get_mut(&id) {
            p.acp = None;
        }
    }
}

/// The running session as the main window paints it: what `acp:initialize` answers a reloaded
/// panel, without opening or showing anything.
pub async fn attach_view(app: &AppHandle, id: &str) -> Result<Value, String> {
    let i = id.to_string();
    if main(app, move |_, st| st.panels.get(&i).map_or(false, |p| p.acp.is_none())).await {
        let _ = initialize_panel(app, id, None).await;
    }
    let mut att = core_link::call("attach", json!({ "id": id, "sub": VIEW })).await;
    if !att.as_ref().map_or(false, |a| a["init"].is_object()) {
        // A session just made here (the sidebar's `+`) may not be open in the ACP host yet:
        // open it with its panel's data, or wait for the start in progress, and attach again.
        if initialize_panel(app, id, None).await.is_ok() {
            att = core_link::call("attach", json!({ "id": id, "sub": VIEW })).await;
        }
    }
    let att = att?;
    let mut result = att["init"].clone();
    if !result.is_object() {
        return Err("La sesión aún no está lista".into());
    }
    for key in ["busy", "replay", "replayTrimmed"] {
        result[key] = att[key].clone();
    }
    result["reattached"] = json!(true);
    let id = id.to_string();
    main(app, move |app, st| {
        if st.viewing.as_deref() != Some(id.as_str()) {
            core_link::send("detach", json!({ "id": id, "sub": VIEW })); // left before it answered
            return;
        }
        let label = view_label(&id);
        let commands: Vec<Value> = att["commands"].clone().as_array().cloned().unwrap_or_default();
        emit(app, &label, "acp:update", vec![json!({ "sessionUpdate": "available_commands_update", "availableCommands": commands })]);
        for request in att["requests"].as_array().into_iter().flatten().filter(|r| r["kind"] == "write") {
            if let Some(rid) = request["id"].as_str() {
                st.pending_edits.insert(rid.to_string(), id.clone());
                emit(app, &label, "acp:edit-pending", vec![edit_card(request)]);
            }
        }
    }).await;
    Ok(result)
}

pub fn new_direct_turn_id() -> String {
    format!("direct-{}-{}", now_ms(), rand36(6))
}

/// One user turn from the panel (no turnId: typed in the panel, direct mode). Resolves at the
/// end of the turn with `{stopReason}`. `sub`: the viewer that sends it (it drew its own bubble).
pub async fn send_message(app: &AppHandle, panel: &str, sub: &str, content: Value, turn_id: Option<String>) -> Result<Value, String> {
    let turn = turn_id.unwrap_or_else(new_direct_turn_id);
    let (tx, rx) = oneshot::channel();
    let (p, t) = (panel.to_string(), turn.clone());
    main(app, move |app, st| {
        st.turn_waiters.insert(t, tx);
        if let Some(a) = st.panels.get_mut(&p).and_then(|x| x.acp.as_mut()) {
            a.busy = true;
            a.failed = false;
        }
        notify_panels_changed(app);
    }).await;
    let sent = core_link::call("prompt", json!({ "id": panel, "content": content, "turnId": turn, "sub": sub })).await;
    let refused = match &sent {
        Err(e) => Some(e.clone()),
        Ok(r) => r["error"].as_str().map(String::from),
    };
    if let Some(e) = refused {
        let (p, t, busy) = (panel.to_string(), turn.clone(), e == "busy");
        main(app, move |_, st| {
            st.turn_waiters.remove(&t);
            if let Some(a) = st.panels.get_mut(&p).and_then(|x| x.acp.as_mut()) {
                a.busy = busy;
            }
        }).await;
        return Err(e);
    }
    let done = rx.await.map_err(|_| "El host ACP se desconectó".to_string())?;
    match done["error"].as_str() {
        Some(e) => Err(e.to_string()),
        None => Ok(json!({ "stopReason": done["stopReason"] })),
    }
}

pub fn sessions_cancel(_app: &AppHandle, st: &mut State, id: &str) -> Value {
    if !st.panels.contains_key(id) && !st.core_sessions.iter().any(|s| s["session"] == id) {
        return json!({ "success": false, "error": "Session not found" });
    }
    core_link::send("cancel", json!({ "id": id }));
    json!({ "success": true })
}

/// Returns the agent's accepted options so the UI mirrors them.
pub async fn set_config_option(app: &AppHandle, panel: &str, config_id: &str, value: Value) -> Result<Value, String> {
    let r = core_link::call("set_option", json!({ "id": panel, "configId": config_id, "value": value })).await?;
    if let Some(e) = r["error"].as_str() {
        return Err(e.to_string());
    }
    let (p, options) = (panel.to_string(), r["options"].clone());
    let o2 = options.clone();
    main(app, move |_, st| {
        if let Some(a) = st.panels.get_mut(&p).and_then(|x| x.acp.as_mut()) {
            if !o2.is_null() {
                a.options = Some(o2);
            }
        }
    }).await;
    Ok(options)
}

pub async fn set_model(app: &AppHandle, panel: &str, model: &str) -> Result<Value, String> {
    set_config_option(app, panel, "model", json!(model)).await
}

pub async fn list_agent_sessions(panel: &str, cwd: Option<String>) -> Vec<Value> {
    core_link::call("agent_sessions", json!({ "id": panel, "cwd": cwd })).await.ok()
        .and_then(|r| r["sessions"].as_array().cloned()).unwrap_or_default()
}

/// `session/load` into this panel's session (its agent stays).
pub async fn load_agent_session(panel: &str, session_id: &str) -> Result<Value, String> {
    let r = core_link::call("load", json!({ "id": panel, "sessionId": session_id })).await?;
    if r["success"] == true {
        Ok(r)
    } else {
        Err(r["detail"].as_str().or(r["error"].as_str()).unwrap_or("load_failed").to_string())
    }
}

pub async fn reset_session(panel: &str) -> Result<Value, String> {
    core_link::call("reset", json!({ "id": panel })).await
}

// ── Default assistant ───────────────────────────────────────────────────────

/// A hidden chat panel with the brain's profile/model/cwd; its session is marked
/// `default` (the one Eurus routes to when nothing else is active).
pub fn spawn_default_assistant(app: &AppHandle, st: &mut State) -> Option<String> {
    let config = store::brain_config();
    let profile_id = config["acpProfileId"].as_str()?.to_string();
    if store::profile_by_id(&profile_id).is_none() {
        eprintln!("[default-assistant] profileId \"{profile_id}\" not found in settings; skipping bootstrap.");
        return None;
    }
    let cwd = resolve_path(config["cwd"].as_str()).unwrap_or_else(home);
    let id = generate_chat_id(st);
    let mut data = json!({ "id": id, "isChat": true, "cwd": cwd, "hidden": true, "isDefaultAssistant": true, "profileIdOverride": profile_id });
    if let Some(m) = config["modelId"].as_str().filter(|m| !m.is_empty()) {
        data["modelIdOverride"] = json!(m);
    }
    create_panel_window(app, st, &id, data, false);
    st.default_assistant = Some(id.clone());
    broadcast_active_panel(app, st);
    Some(id)
}

pub fn teardown_default_assistant(app: &AppHandle, st: &mut State) {
    if let Some(id) = st.default_assistant.take() {
        close_panel(app, st, &id);
    }
    broadcast_active_panel(app, st);
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn closed_and_used_sessions_stay_listed() {
        assert!(listed(&json!({ "default": false, "hidden": true }))); // its panel was closed
        assert!(listed(&json!({ "default": true, "hidden": true, "title": "Imagen" })));
        assert!(listed(&json!({ "default": true, "hidden": true, "busy": true })));
        assert!(!listed(&json!({ "default": true, "hidden": true, "busy": false }))); // only warmed up
    }
}

/// `@` a session in a text box: a small Markdown file with what it is and its last replies
/// (host `last_turns`, Claude Code only), attached like any file. Eurus also gets its host id,
/// to read more with its `acp_*` tools. Written as `~/.eurus/refs/<session>/<title>.md`.
pub async fn reference(summary: Value) -> Result<String, String> {
    let id = summary["session"].as_str().ok_or("session not found")?.to_string();
    let title = summary["title"].as_str().filter(|t| !t.is_empty()).unwrap_or("Sesión sin título").to_string();
    let field = |k: &str| summary[k].as_str().unwrap_or("").to_string();
    let mut md = format!("# Sesión: {title}\n\n");
    for (label, v) in [("Agente", field("profileName")), ("Carpeta", field("cwd")), ("Rama", field("branch")), ("Estado", field("state"))] {
        if !v.is_empty() {
            md += &format!("- {label}: {v}\n");
        }
    }
    md += &format!("- Id en el host ACP: `{id}` (Eurus lee más con sus tools `acp_*`)\n\n");
    let r = core_link::call("last_turns", json!({ "id": id, "count": 3 })).await.unwrap_or(Value::Null);
    match r["turns"].as_array().filter(|t| !t.is_empty()) {
        Some(turns) => {
            md += "## Últimas respuestas (de la más reciente a la más antigua)\n";
            for t in turns {
                md += &format!("\n### {}\n\n{}\n", t["at"].as_str().unwrap_or(""), t["text"].as_str().unwrap_or(""));
            }
        }
        None => md += "_Sin respuestas legibles de esta sesión._\n",
    }
    let name: String = title.chars().map(|c| if c.is_alphanumeric() || c == ' ' || c == '-' { c } else { ' ' }).take(48).collect();
    // One folder per session: two with the same title (or none) never share a card.
    let safe_id: String = id.chars().filter(|c| c.is_ascii_alphanumeric() || *c == '-' || *c == '_').collect();
    let dir = std::path::PathBuf::from(super::home()).join(".eurus").join("refs").join(safe_id);
    tokio::fs::create_dir_all(&dir).await.map_err(|e| e.to_string())?;
    // `@<name>` in the text box is the same slug (`sessionSlug` in SlashMenu.tsx).
    let path = dir.join(format!("{}.md", name.split_whitespace().collect::<Vec<_>>().join("-")));
    tokio::fs::write(&path, md).await.map_err(|e| e.to_string())?;
    Ok(path.display().to_string())
}
