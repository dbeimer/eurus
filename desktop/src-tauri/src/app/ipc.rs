//! The `window.eurus` channels (src/api.ts) and what answers each one.
//! `on_send` is fire-and-forget, `on_invoke` answers now or with a future.

use super::*;
use crate::{content as files, git};
use futures::future::BoxFuture;
use futures::FutureExt;

pub enum Reply {
    Now(Result<Value, String>),
    Later(BoxFuture<'static, Result<Value, String>>),
}

fn ok(v: Value) -> Reply {
    Reply::Now(Ok(v))
}

fn later(f: impl std::future::Future<Output = Result<Value, String>> + Send + 'static) -> Reply {
    Reply::Later(f.boxed())
}

fn arg(args: &[Value], i: usize) -> Value {
    args.get(i).cloned().unwrap_or(Value::Null)
}

fn s(v: &Value) -> Option<String> {
    v.as_str().filter(|x| !x.is_empty()).map(String::from)
}

fn panel_of(label: &str) -> Option<String> {
    label.strip_prefix("panel-").or_else(|| label.strip_prefix("view-")).map(String::from)
}

fn broadcast_routing(app: &AppHandle, st: &State) {
    if win(app, "input").is_some() {
        emit(app, "input", "routing:changed", vec![json!({ "voiceAvailable": st.voice_agent_active })]);
    }
}

/// Only web, mail and «open a note» of Obsidian: `open` would also launch files and apps, and
/// Obsidian's other actions create and change notes. The same rule as `lib/sources.ts`.
fn opens_outside(url: &str) -> bool {
    let lower = url.to_ascii_lowercase();
    ["http://", "https://", "mailto:", "obsidian://open?"].iter().any(|p| lower.starts_with(p))
}

// ── Send ────────────────────────────────────────────────────────────────────

pub fn on_send(app: &AppHandle, st: &mut State, label: &str, channel: &str, args: Vec<Value>) {
    let a = |i: usize| arg(&args, i);
    match channel {
        "voice:state" => {
            let state = a(0).as_str().unwrap_or("").to_string();
            if state != st.voice_state {
                st.voice_state = state;
                broadcast_state(app, st);
            }
        }
        "app:relaunch" => relaunch(app, st),
        "link:open" => {
            let url = a(0).as_str().unwrap_or("").to_string();
            if opens_outside(&url) {
                let _ = std::process::Command::new("open").arg(&url).spawn();
            }
        }
        "window:drag" => {
            let (Some(dx), Some(dy)) = (a(0)["dx"].as_f64(), a(0)["dy"].as_f64()) else { return };
            if let Some(w) = win(app, label) {
                if let Some(b) = host::bounds(&w) {
                    let _ = w.set_position(tauri::LogicalPosition::new((b.x + dx).round(), (b.y + dy).round()));
                }
            }
        }
        "window:drag-start" => {
            if let Some(w) = win(app, label) {
                host::start_drag(app, &w);
            }
        }
        "window:drag-end" => windows::drag_end(app, st, label),
        "input:expand" => {
            // Asked by the window itself = the user is about to type. It never activates the
            // app on click (`_setPreventsActivation:`), so take the keyboard here: otherwise,
            // back from another app, the keys keep going there. Not on startup (`focus` false).
            windows::expand_input(app, st);
            if let Some(w) = win(app, "input").filter(|_| a(0)["focus"] != false) {
                let _ = w.set_focus();
            }
        }
        // Typing instead of talking, in the bar the voice shortcut brought.
        "input:focus" if st.called_bar.is_some() && !windows::bar_typing(st) => windows::call_bar(app, st),
        "input:focus" => {
            // Typing in the compact view: the keyboard, without growing to the normal window.
            if let Some(w) = win(app, "input") {
                let _ = w.set_focus();
            }
        }
        "input:collapse" => windows::collapse_input(app, st),
        "capture:done" => {
            if windows::bar_typing(st) {
                windows::end_bar(app, st, "back");
            }
        }
        "input:fit" => {
            if let Some(height) = a(0).as_f64() {
                windows::fit_compact(app, st, height);
            }
        }
        "input:muted" => super::airpods::set_muted(a(0).as_bool().unwrap_or(false)),
        "input:capture" => super::airpods::set_capture(a(0).as_bool().unwrap_or(false)),
        "media:hold" => super::media::set_held(a(0).as_bool().unwrap_or(false)),
        "bar:talk" => windows::talk(app, st),
        "bar:done" => windows::end_bar(app, st, a(0).as_str().unwrap_or("")),
        "path:open" => {
            super::apps::open(&crate::content::expand_home(a(0).as_str().unwrap_or("")));
            windows::end_bar(app, st, "opened");
        }
        "window:close" => match panel_of(label).filter(|id| st.hosted.contains(id)) {
            Some(id) => sessions::close_panel(app, st, &id), // a box has no window of its own
            None => windows::close(app, st, label),
        },
        "message:send" => sessions::message_send(app, st, a(0), a(1)),
        "agent:rpc-result" => {
            if let Some(tx) = a(0).as_u64().and_then(|id| st.notice_replies.remove(&id)) {
                let _ = tx.send(a(1));
            }
        }
        // The orb owns the LiveKit room: it reports its state, Settings shows it and drives it.
        "livekit:status" => {
            st.livekit_status = a(0);
            if win(app, "settings").is_some() {
                emit(app, "settings", "livekit:status", vec![a(0)]);
            }
        }
        // Shared tools (add-shared-client-tools): the orb reports Eurus's catalog and what this
        // client enabled; Settings shows it and sends a new list back to the orb.
        "shared:state" => {
            st.shared_tools = a(0);
            if win(app, "settings").is_some() {
                emit(app, "settings", "shared:state", vec![a(0)]);
            }
        }
        "shared:set-enabled" => emit(app, "input", "shared:set-enabled", vec![a(0)]),
        "livekit:command" => {
            let action = a(0).as_str().unwrap_or("").to_string();
            if matches!(action.as_str(), "connect" | "disconnect" | "reconnect") {
                livekit_command(app, st, &action);
            }
        }
        "launcher:command" => {
            let (target, action) = (a(0).as_str().unwrap_or("").to_string(), a(1).as_str().unwrap_or("").to_string());
            if matches!(target.as_str(), "server" | "agent") && matches!(action.as_str(), "start" | "restart" | "stop") {
                let launch = app.clone();
                tauri::async_runtime::spawn_blocking(move || crate::launcher::command(launch, &target, &action));
            }
        }
        "voice:set-active" => {
            let next = a(0).as_bool().unwrap_or(false);
            if next == st.voice_agent_active {
                return;
            }
            st.voice_agent_active = next;
            for id in st.panel_order.clone() {
                if ready(st, &panel_label(&id)) {
                    emit(app, &panel_label(&id), "voice:active-changed", vec![json!(next)]);
                }
            }
            broadcast_routing(app, st);
        }
        "brain:event" => emit(app, "input", "brain:event", vec![a(0)]),
        "chat:new" => sessions::new_chat(app, st, s(&a(0)), label == "agents"),
        "acp:edit-respond" => {
            let p = a(0);
            let Some(id) = s(&p["requestId"]) else { return };
            if st.pending_edits.remove(&id).is_some() {
                core_link::send("respond", json!({ "request": id, "accepted": p["accepted"] == true, "content": p["editedContent"] }));
            }
        }
        "panel:close" => {
            if let Some(id) = s(&a(0)) {
                sessions::close_panel(app, st, &id);
            }
        }
        // Deleting a session from the sidebar: closing its panel only hides it, this ends it.
        "panel:end" => {
            if let Some(id) = s(&a(0)) {
                if panel_open(app, st, &id) {
                    sessions::close_panel(app, st, &id);
                }
                core_link::send("end", json!({ "id": id }));
            }
        }
        // A box in the `agents` window was focused: it is now the session the user is using.
        "panel:focused" => {
            if let Some(id) = panel_of(label).filter(|id| st.panels.get(id).map_or(false, |p| p.data["isChat"] == true)) {
                st.active_chat_panel = Some(id.clone());
                sessions::broadcast_active_panel(app, st);
                windows::layer_focus(app, st, &id);
                core_link::send("active", json!({ "id": id }));
            }
        }
        // Eurus published the session it is bridged to (or none).
        "acp:bridge" => {
            st.bridge_session = s(&a(0));
            emit(app, "agents", "agents:bridge", vec![a(0)]);
        }
        // The main window goes back to Eurus' conversation.
        "agent-view:end" => sessions::end_view(app, st),
        "routine:show" => {
            if let Some(id) = s(&a(0)) {
                let app = app.clone();
                spawn(async move { sessions::show_routine(&app, id).await });
            }
        }
        "panel:show" => {
            if let Some(id) = s(&a(0)) {
                if a(1) == true {
                    sessions::show_in_mosaic(app, st, &id);
                } else {
                    sessions::show_panel(app, st, &id, false);
                }
            }
        }
        "content:update" => {
            if let Some(id) = s(&a(0)) {
                content::update(app, st, &id, &a(1));
            }
        }
        // The orb's Eurus transcript, already merged into messages (restore-desktop-state).
        "transcript:set" => {
            desktop_state::set_messages(st, &a(0));
            desktop_state::mark_dirty(app, st);
        }
        "content:close" => {
            if let Some(id) = s(&a(0)) {
                windows::close(app, st, &id);
            }
        }
        "content:resize" => {
            if let Some(id) = s(&a(0)) {
                content::resize(app, &id, a(1).as_f64().unwrap_or(0.0), a(2).as_f64().unwrap_or(0.0));
            }
        }
        "content:pause" => {
            if let Some(id) = s(&a(0)) {
                content::set_state(app, st, &id, "paused");
            }
        }
        "content:resume" => {
            if let Some(id) = s(&a(0)) {
                content::set_state(app, st, &id, "open");
            }
        }
        "content:editor-context" => {
            if let Some(id) = s(&a(0)) {
                content::editor_context(st, &id, a(1));
            }
        }
        "content:command-result" => {
            if let Some(tx) = a(0).as_u64().and_then(|id| st.window_requests.remove(&id)) {
                let _ = tx.send(a(1));
            }
        }
        "settings:open-window" => windows::create_settings(app, st),
        "flows:open-window" => windows::create_flows(app, st, s(&a(0)), s(&a(1))),
        "context:open-window" => windows::create_context(app, st),
        // `contextEvent` RPC from Eurus, already joined: the «Contexto en vivo» window and the
        // main window's right bar apply it.
        "context:event" => {
            emit(app, "context", "context:event", vec![a(0)]);
            emit(app, "input", "context:event", vec![a(0)]);
        }
        // Eurus' `eurus.flows` attribute ({rev, runs}): the «Flujos» window re-reads on a new rev;
        // the right bar lists the runs.
        "flows:state" => {
            emit(app, "flows", "flows:state", vec![a(0)]);
            emit(app, "input", "flows:state", vec![a(0)]);
        }
        // Eurus' `eurus.settings` attribute: a switch changed (voice or RPC); «Agente» re-reads.
        "settings:state" => emit(app, "settings", "settings:state", vec![a(0)]),
        "notice:show" => notice::show(app, st, a(0)),
        "viewer:focus" => emit(app, "input", "viewer:focus", vec![a(0)]),
        "confirmation:respond" => {
            let id = a(0)["requestId"].as_str().unwrap_or("").to_string();
            if confirm::questions(st).iter().any(|q| q["source"] == "question" && q["id"] == id.as_str()) {
                match (s(&a(0)["optionId"]), s(&a(0)["text"])) {
                    (None, None) => confirm::put_away(app, st, &id),
                    (option, text) => confirm::answer_question(app, id, option, text, s(&a(0)["model"]), a(0)),
                }
            } else {
                confirm::respond(app, st, &id, s(&a(0)["optionId"]));
            }
        }
        "confirmation:cancel-current" => confirm::resolve_current(app, st),
        "confirmation:panel" => {
            if let Some(id) = a(0)["session"].as_str() {
                confirm::set_panel_in_view(app, st, label, id, a(0)["inView"] == true);
            }
        }
        "confirmation:surface" => confirm::set_surface(app, st, a(0)["chat"] == true),
        "tasks:open" => {
            windows::show_input(app, st);
            emit(app, "input", "tasks:open", vec![a(0)]);
        }
        // Renderer errors land in the terminal running the app (src/api.ts).
        "__renderer-error" => eprintln!("[renderer {label}] {}", a(0).as_str().unwrap_or("")),
        // The slash menu window is retired.
        "slash:show" | "slash:hide" | "slash:item-clicked" => {}
        other => eprintln!("[ipc] canal sin handler (send): {other}"),
    }
}

// ── Invoke ──────────────────────────────────────────────────────────────────

pub fn on_invoke(app: &AppHandle, st: &mut State, label: &str, channel: &str, args: Vec<Value>) -> Reply {
    let a = |i: usize| arg(&args, i);
    let app2 = app.clone();
    let panel = panel_of(label);
    match channel {
        "state:get" => ok(json!({ "assistantState": st.assistant_state, "voiceState": st.voice_state, "clipboardHistory": st.clipboard })),
        "presentation:get" => ok(json!(store::presentation())),
        "presentation:set" => ok(windows::apply_presentation(app, st, a(0).as_str().unwrap_or(""))),
        "agents:list" => {
            let mut hosted: Vec<Value> = sessions::sessions_list(app, st, false).into_iter()
                .filter(|x| x["session"].as_str().map_or(false, |id| st.hosted.contains(id))).collect();
            // A new box (`chat:new`) is not in the ACP host's list yet: it only opens its session once
            // mounted, so it is listed from its panel data meanwhile (its project = the asked cwd).
            for id in &st.hosted {
                if !hosted.iter().any(|x| x["session"].as_str() == Some(id.as_str())) {
                    if let Some(p) = st.panels.get(id) {
                        hosted.push(json!({ "session": id, "cwd": p.data["cwd"], "state": "idle" }));
                    }
                }
            }
            ok(json!({ "panels": hosted, "bridge": st.bridge_session }))
        }
        "panel:get-data" => ok(s(&a(0)).and_then(|id| st.panels.get(&id).map(|p| p.data.clone())).unwrap_or(Value::Null)),
        "window:set-pinned" => ok(json!(windows::set_pinned(app, st, label, a(0).as_bool().unwrap_or(false)))),
        "window:get-pinned" => ok(json!(IS_MAC && st.pinned.contains(label))),
        "routing:get" => ok(json!({ "voiceAvailable": st.voice_agent_active })),
        "voice:get-active" => ok(json!(st.voice_agent_active)),
        "acp:cancel" => {
            if let Some(id) = panel {
                sessions::sessions_cancel(app, st, &id);
            }
            ok(Value::Null)
        }
        // Any window → Eurus RPC through the orb (eurus-agent/docs/agent-config.md).
        "update:check" => later(update::check(app2)),
        "update:get" => ok(update::state()),
        "update:install" => later(update::install(app2)),
        "agent:rpc" => {
            let (method, payload) = (a(0), a(1));
            // Compacting waits for the model; opening a conversation, for the running tools; a
            // routine's session, for its agent.
            let secs = if matches!(method.as_str(), Some("conversationCompact" | "conversationResume" | "routineSession")) { 60 } else { 10 };
            later(async move { Ok(confirm::ask_input(&app2, "agent:rpc", vec![method, payload], secs).await) })
        }
        "acp:cancel-session" => ok(sessions::sessions_cancel(app, st, a(0).as_str().unwrap_or(""))),
        "acp:initialize" => {
            let Some(id) = panel else { return Reply::Now(Err("No panel".into())) };
            if label.starts_with("view-") {
                sessions::start_view(app, st, &id);
                return later(async move { sessions::attach_view(&app2, &id).await });
            }
            let cwd = s(&a(0));
            later(async move {
                let result = sessions::initialize_panel(&app2, &id, cwd).await?;
                main(&app2, move |_, st| {
                    if let Some(acp) = st.panels.get_mut(&id).and_then(|p| p.acp.as_mut()) {
                        acp.attached = true;
                        acp.renderer_ready = true;
                    }
                }).await;
                Ok(result)
            })
        }
        "acp:sendMessage" => {
            let view = label.starts_with("view-");
            let Some(id) = panel.filter(|id| view || st.panels.get(id).map_or(false, |p| p.acp.is_some())) else {
                return Reply::Now(Err("No ACP instance for this panel".into()));
            };
            // A reloaded panel re-reads panelData: the initial prompt goes out once.
            if let Some(p) = st.panels.get_mut(&id) {
                if let Some(o) = p.data.as_object_mut() {
                    o.remove("initialMessage");
                }
            }
            let (content, turn) = (a(0), s(&a(1)["turnId"]));
            let sub = if view { sessions::VIEW.to_string() } else { id.clone() };
            later(async move { sessions::send_message(&app2, &id, &sub, content, turn).await })
        }
        "acp:setModel" => {
            let Some(id) = panel else { return Reply::Now(Err("No ACP instance for this panel".into())) };
            let model = a(0).as_str().unwrap_or("").to_string();
            later(async move { sessions::set_model(&app2, &id, &model).await })
        }
        "acp:setConfigOption" => {
            let Some(id) = panel else { return Reply::Now(Err("No ACP instance for this panel".into())) };
            let (config, value) = (a(0).as_str().unwrap_or("").to_string(), a(1));
            later(async move { sessions::set_config_option(&app2, &id, &config, value).await })
        }
        "acp:selectDirectory" => later(async move {
            Ok(tauri::async_runtime::spawn_blocking(move || host::pick_folder(&app2)).await.ok().flatten().map(Value::String).unwrap_or(Value::Null))
        }),
        "files:audio" => {
            let path = a(0).as_str().unwrap_or("").to_string();
            later(async move { Ok(files::audio_url(&path).await) })
        }
        // Paths dropped on a window, or none to open the file picker.
        "files:attach" => {
            let paths: Option<Vec<String>> = serde_json::from_value(a(0)).ok();
            later(async move {
                let paths = match paths {
                    Some(p) => p,
                    None => tauri::async_runtime::spawn_blocking(move || host::pick_files(&app2)).await.unwrap_or_default(),
                };
                Ok(files::attachments(paths).await)
            })
        }
        "app:home" => ok(json!(super::home())),
        "acp:getCwd" => ok(json!(st.current_cwd)),
        "acp:getCommands" => ok(st.active_chat_panel.as_ref().and_then(|id| st.panels.get(id)).and_then(|p| p.acp.as_ref())
            .map(|x| Value::Array(x.commands.clone())).unwrap_or(json!([]))),
        "acp:listAgentSessions" => {
            let Some(id) = panel else { return ok(json!([])) };
            let cwd = s(&a(0));
            later(async move { Ok(Value::Array(sessions::list_agent_sessions(&id, cwd).await)) })
        }
        "acp:loadAgentSession" => {
            let Some(id) = panel else { return Reply::Now(Err("No ACP instance for this panel".into())) };
            let sid = a(0).as_str().unwrap_or("").to_string();
            later(async move { sessions::load_agent_session(&id, &sid).await })
        }
        "acp:resetSession" => {
            let Some(id) = panel else { return Reply::Now(Err("No ACP instance for this panel".into())) };
            later(async move { sessions::reset_session(&id).await })
        }
        "sessions:reference" => {
            let id = a(0).as_str().unwrap_or("").to_string();
            let summary = st.core_sessions.iter().find(|s| s["session"] == id.as_str()).cloned().unwrap_or(json!({ "session": id }));
            later(async move { sessions::reference(summary).await.map(Value::String) })
        }
        "panels:list" => ok(Value::Array(sessions::sessions_list(app, st, a(0) == true))),
        "app-windows:list" => ok(Value::Array(windows::APP_WINDOWS.iter().filter(|(id, _)| win(app, id).is_some())
            .map(|(id, title)| json!({ "id": id, "title": title, "focused": focused(app, id) })).collect())),
        "app-windows:close" => {
            let id = a(0).as_str().unwrap_or("").to_string();
            let label = id.clone();
            if !windows::APP_WINDOWS.iter().any(|(w, _)| *w == id) || win(app, &label).is_none() {
                return ok(json!({ "ok": false, "code": "not_open" }));
            }
            windows::close(app, st, &label);
            ok(json!({ "ok": true, "code": "closed" }))
        }
        "app-windows:show" => {
            let id = a(0).as_str().unwrap_or("").to_string();
            if windows::open_app_window_by_id(app, st, &id) {
                ok(json!({ "ok": true, "code": "shown" }))
            } else {
                ok(json!({ "ok": false, "code": "unknown_window" }))
            }
        }
        "acp:readFile" => {
            let path = a(0).as_str().unwrap_or("").to_string();
            later(async move { tokio::fs::read_to_string(&path).await.map(Value::String).map_err(|e| e.to_string()) })
        }
        "files:search" => {
            let (root, query) = (crate::content::expand_home(a(0).as_str().unwrap_or("~")), s(&a(1)).unwrap_or_default());
            later(async move {
                tauri::async_runtime::spawn_blocking(move || super::file_search::search(&root, &query)).await.map_err(|e| e.to_string())
            })
        }
        "apps:list" => later(async move {
            tauri::async_runtime::spawn_blocking(super::apps::list).await.map_err(|e| e.to_string())
        }),
        "apps:icon" => {
            let path = a(0).as_str().unwrap_or("").to_string();
            later(async move {
                tauri::async_runtime::spawn_blocking(move || super::apps::icon(&path)).await.map_err(|e| e.to_string())
            })
        }
        "acp:listDir" => {
            let path = crate::content::expand_home(a(0).as_str().unwrap_or(""));
            later(async move {
                let mut rd = tokio::fs::read_dir(&path).await.map_err(|e| e.to_string())?;
                let mut entries = Vec::new();
                while let Ok(Some(e)) = rd.next_entry().await {
                    let dir = e.file_type().await.map_or(false, |t| t.is_dir());
                    entries.push((dir, e.file_name().to_string_lossy().to_string()));
                }
                entries.sort_by(|x, y| y.0.cmp(&x.0).then_with(|| x.1.to_lowercase().cmp(&y.1.to_lowercase())));
                Ok(Value::Array(entries.into_iter().map(|(d, n)| json!({ "name": n, "isDirectory": d })).collect()))
            })
        }
        // Settings: an option of a session by id (the voice brain `eurus-llm` has no panel).
        "acp:setSessionOption" => {
            let (id, config, value) = (s(&a(0)), a(1).as_str().unwrap_or("").to_string(), a(2));
            later(async move { core_link::call("set_option", json!({ "id": id, "configId": config, "value": value })).await })
        }
        "acp:auth" => {
            let (profile, login) = (s(&a(0)), a(1));
            later(async move { core_link::call("auth", json!({ "profile": profile, "login": login })).await })
        }
        // The MCP servers of one session, and switching one for it (the agent loads it again).
        "acp:getSessionMcp" => {
            let id = s(&a(0));
            later(async move { core_link::call("mcp", json!({ "id": id })).await })
        }
        "acp:setSessionMcp" => {
            let (id, name, on) = (s(&a(0)), a(1), a(2));
            later(async move { core_link::call("set_mcp", json!({ "id": id, "name": name, "on": on })).await })
        }
        "acp:getSessionOptions" => {
            let id = s(&a(0));
            later(async move { core_link::call("options", json!({ "id": id })).await })
        }
        // Tool `acp.show` of the manifest: Eurus puts that session on this screen.
        "acp:show" => {
            let id = s(&a(0)).unwrap_or_default();
            ok(json!({ "ok": sessions::show_panel(app, st, &id, true), "session": id }))
        }
        "git:subscribe" => {
            let cwd = a(0).as_str().unwrap_or("").to_string();
            if let Some(old) = st.git_subs.remove(label) {
                git::unsubscribe(&old, label);
            }
            let label = label.to_string();
            later(async move {
                if !git::is_git_repo(&cwd).await {
                    return Ok(json!({ "ok": false, "reason": "not-a-repo" }));
                }
                let app3 = app2.clone();
                let emitter: git::Emit = std::sync::Arc::new(move |l: &str, snap: Value| emit(&app3, l, "git:status", vec![snap]));
                let model = git::subscribe(&cwd, &label, emitter).await;
                let (l2, c2) = (label.clone(), cwd.clone());
                main(&app2, move |_, st| { st.git_subs.insert(l2, c2); }).await;
                Ok(json!({ "ok": true, "snapshot": model.snapshot() }))
            })
        }
        "git:unsubscribe" => {
            if let Some(cwd) = st.git_subs.remove(label) {
                git::unsubscribe(&cwd, label);
            }
            ok(json!({ "ok": true }))
        }
        "git:get-diff" | "git:get-file-contents" | "git:apply-hunk" | "git:revert-file" => {
            let Some(model) = st.git_subs.get(label).and_then(|cwd| git::model(cwd)) else {
                return ok(json!({ "ok": false, "reason": "not-subscribed" }));
            };
            let (ch, x, y) = (channel.to_string(), a(0).as_str().unwrap_or("").to_string(), a(1).as_str().unwrap_or("").to_string());
            later(async move {
                let res = match ch.as_str() {
                    "git:get-diff" => model.diff(&x).await.map(|d| json!({ "ok": true, "diff": d })),
                    "git:get-file-contents" => {
                        let c = model.file_contents(&x).await;
                        Ok(json!({ "ok": true, "original": c["original"], "current": c["current"] }))
                    }
                    "git:apply-hunk" => model.apply_hunk(&x, &y).await.map(|_| json!({ "ok": true })),
                    _ => model.revert_file(&x).await.map(|_| json!({ "ok": true })),
                };
                Ok(res.unwrap_or_else(|e| json!({ "ok": false, "reason": e })))
            })
        }
        "setup:check" => {
            let dir = s(&a(0));
            later(async move { tauri::async_runtime::spawn_blocking(move || crate::setup::check(dir)).await.map_err(|e| e.to_string()) })
        }
        "setup:install" => {
            let (id, dir) = (a(0).as_str().unwrap_or("").to_string(), s(&a(1)));
            later(async move { tauri::async_runtime::spawn_blocking(move || crate::setup::install(&app2, &id, dir)).await.map_err(|e| e.to_string()) })
        }
        "setup:pick-folder" => later(async move {
            Ok(tauri::async_runtime::spawn_blocking(move || host::pick_folder(&app2)).await.ok().flatten().map(Value::String).unwrap_or(Value::Null))
        }),
        "setup:config" => {
            let (dir, input) = (a(0).as_str().unwrap_or("").to_string(), a(1));
            later(async move {
                let op = if input.is_null() { "get" } else { "set" };
                tauri::async_runtime::spawn_blocking(move || crate::setup::agent_config(&dir, op, Some(&input).filter(|v| !v.is_null())))
                    .await.map_err(|e| e.to_string())?
            })
        }
        "setup:voices" => {
            let (dir, req) = (a(0).as_str().unwrap_or("").to_string(), json!({ "op": "voices", "provider": a(1), "keys": a(2) }));
            let app = app.clone();
            later(async move { tauri::async_runtime::spawn_blocking(move || crate::setup::voice_request(&app, &dir, req)).await.map_err(|e| e.to_string())? })
        }
        "setup:say" => {
            let (dir, req, app) = (a(0).as_str().unwrap_or("").to_string(), a(1), app.clone());
            later(async move { tauri::async_runtime::spawn_blocking(move || crate::setup::say(&app, &dir, req).map(|id| json!(id))).await.map_err(|e| e.to_string())? })
        }
        "setup:hush" => {
            let (dir, app) = (a(0).as_str().unwrap_or("").to_string(), app.clone());
            tauri::async_runtime::spawn_blocking(move || crate::setup::hush(&app, &dir));
            ok(Value::Null)
        }
        "setup:finish" => {
            store_changed(app, crate::setup::finish(a(0).as_str().unwrap_or(""), &a(1)));
            if win(app, "input").is_none() {
                windows::create_input(app, st);
            }
            let launch = app.clone();
            tauri::async_runtime::spawn_blocking(move || crate::launcher::sync(launch));
            ok(Value::Null)
        }
        "settings:get" => ok(store::read()),
        "launcher:status" => ok(crate::launcher::status()),
        "launcher:ensure" => {
            let launch = app.clone();
            later(async move {
                tauri::async_runtime::spawn_blocking(move || json!(crate::launcher::ensure(launch))).await.map_err(|e| e.to_string())
            })
        }
        "settings:save" => {
            let before = windows::current_vibrancy();
            let grain_before = windows::current_grain();
            store_changed(app, store::save_settings(&a(0)));
            let launch = app.clone();
            tauri::async_runtime::spawn_blocking(move || crate::launcher::sync(launch));
            // Re-applying swaps every window's blur view; only do it when the material changed
            // (MCP edits from Eurus save settings too and must leave the windows alone).
            if windows::current_vibrancy() != before {
                windows::apply_vibrancy_to_all(app);
            } else if windows::current_grain() != grain_before {
                windows::apply_grain_to_all(app);
            }
            broadcast(app, "settings:changed", vec![store::read()]);
            ok(Value::Null)
        }
        "shortcut:set" => ok(super::shortcut::set(app, a(0).as_str().unwrap_or(""), a(1).as_str().unwrap_or(""), a(2) == true)),
        "settings:get-brain-config" => ok(store::brain_config()),
        "settings:set-brain-config" => {
            let value = a(0);
            store_changed(app, store::set_brain_config(&value));
            sessions::teardown_default_assistant(app, st);
            if value["acpProfileId"].is_string() {
                sessions::spawn_default_assistant(app, st);
            }
            ok(json!({ "success": true }))
        }
        "mcp:probe" => {
            let config = a(0);
            later(async move { Ok(crate::mcp::probe(&config).await) })
        }
        "voice-agents:list" => later(crate::voice_agents::list()),
        "voice-agents:set" => {
            let (id, on) = (a(0).as_str().unwrap_or("").to_string(), a(1) == true);
            later(async move { crate::voice_agents::set(&id, on).await })
        }
        // OAuth connections (oauth.rs): sign in, paste the redirect, sign out, status, token.
        c if c.starts_with("oauth:") => {
            crate::oauth::set_app(app);
            let id = s(&a(0)["id"]).unwrap_or_default();
            match c {
                "oauth:status" => ok(if id.is_empty() { crate::oauth::status_all() } else { crate::oauth::status(&id) }),
                "oauth:connect" => later(crate::oauth::connect(id, a(0)["clientSecret"].as_str().map(String::from))),
                "oauth:paste" => ok(crate::oauth::paste(&id, a(0)["url"].as_str().unwrap_or(""))),
                "oauth:disconnect" => ok(crate::oauth::disconnect(&id)),
                "oauth:token" => {
                    let refresh = a(0)["refresh"] == true;
                    later(async move { Ok(crate::oauth::token(&id, refresh).await) })
                }
                _ => Reply::Now(Err(format!("unknown channel {c}"))),
            }
        }
        "transcript:get" => ok(Value::Array(st.messages.clone())),
        "windows:get" => ok(st.last_snapshot.clone().unwrap_or_else(|| windows::layer_snapshot(st))),
        "place:get" => ok(super::place_json(st)),
        "window:action" => ok(windows::window_action(app, st, a(0).as_str().unwrap_or(""), a(1).as_str().unwrap_or(""), &a(2))),
        "confirmation:request-from-brain" => {
            let p = a(0);
            let id = s(&p["requestId"]).unwrap_or_else(|| format!("brain-{}-{}", now_ms(), rand36(4)));
            let mut req = confirm::build_voice_agent_request(&id, &p["question"], &p["toolCall"], &p["options"]);
            if p["card"].is_object() {
                req["card"] = p["card"].clone();
            }
            let (tx, rx) = oneshot::channel();
            confirm::enqueue(app, st, req, Box::new(move |o| { let _ = tx.send(o); }));
            later(async move {
                let option = rx.await.ok().flatten();
                Ok(json!({ "decision": if option.is_some() { "answered" } else { "cancelled" }, "optionId": option }))
            })
        }
        "confirmation:card" => {
            let p = a(0);
            later(async move { Ok(confirm::change_card(p).await) })
        }
        "confirmation:questions" => ok(json!(confirm::questions(st))),
        "confirm:show" => {
            let q = a(0).as_str().map(String::from).or_else(|| a(0)["question"].as_str().map(String::from)).unwrap_or_default();
            later(async move { Ok(json!(tauri::async_runtime::spawn_blocking(move || host::confirm(&app2, &q)).await.unwrap_or(false))) })
        }
        "content:show" => {
            let data = a(0);
            later(async move {
                match content::show(&app2, data).await {
                    Ok(id) => Ok(id.map(Value::String).unwrap_or(Value::Null)),
                    Err(code) => Err(code),
                }
            })
        }
        "content:get-data" => ok(s(&a(0)).and_then(|id| st.contents.get(&id).map(|c| c.data.clone())).unwrap_or(Value::Null)),
        "content:list" => ok(content::list(app, st)),
        "content:save-file" => {
            let (path, text) = (a(0).as_str().unwrap_or("").to_string(), a(1).as_str().unwrap_or("").to_string());
            later(async move { canvas::write_atomic(&path, &text).await.map(|_| json!({ "success": true })) })
        }
        "canvas:show" => {
            let (name, path) = (s(&a(0)), s(&a(1)));
            later(async move { canvas::show(&app2, name, path).await })
        }
        "canvas:open-ref" => {
            let (diagram, r) = (a(0).as_str().unwrap_or("").to_string(), a(1).as_str().unwrap_or("").to_string());
            later(async move { canvas::open_ref(&app2, &diagram, &r).await })
        }
        "canvas:command" => {
            let (id, cmd) = (a(0).as_str().unwrap_or("").to_string(), a(1));
            later(async move { Ok(content::window_command(&app2, &id, "canvas", cmd).await) })
        }
        "canvas:broken-refs" => {
            let refs: Vec<String> = a(1).as_array().into_iter().flatten().filter_map(|v| v.as_str().map(String::from)).collect();
            ok(json!(canvas::broken_refs(a(0).as_str().unwrap_or(""), &refs)))
        }
        // (windowId, dest?, text?): no dest asks with the save dialog. The window follows the new file.
        "content:save-as" => {
            let (id, dest, text) = (a(0).as_str().unwrap_or("").to_string(), s(&a(1)), a(2).as_str().map(String::from));
            // A temp file proposes its project folder, not .eurus/tmp.
            let default = st.contents.get(&id).and_then(|c| c.data["path"].as_str().map(|p| p.replace("/.eurus/tmp/", "/")));
            later(async move {
                let dest = match dest {
                    Some(d) => Some(d),
                    None => {
                        let app3 = app2.clone();
                        tauri::async_runtime::spawn_blocking(move || host::save_file(&app3, default.as_deref())).await.ok().flatten()
                    }
                };
                let Some(dest) = dest else { return Ok(json!({ "success": false, "filePath": null })) };
                match content::save_as(&app2, &id, &dest, text).await {
                    Ok(path) => Ok(json!({ "success": true, "filePath": path })),
                    Err(e) => Ok(json!({ "success": false, "filePath": null, "error": e })),
                }
            })
        }
        "editor:get-active-context" => ok(sessions::editor_get_context(app, st)),
        "content:close-by-source" => ok(content::close_by_source(app, st, a(0).as_str().unwrap_or(""))),
        "shared:get-state" => ok(if st.shared_tools.is_null() { json!({ "tools": null, "enabled": [] }) } else { st.shared_tools.clone() }),
        "livekit:get-status" => ok(if st.livekit_status.is_null() { json!({ "status": "disconnected", "error": null }) } else { st.livekit_status.clone() }),
        "livekit:get-connection-details" => {
            let resume = std::mem::take(&mut st.resume_next) || a(0) == "resume";
            let last_room = if a(0) == "rejoin" { st.room.clone() } else { None };
            let rejoin = st.rejoin.take().or(last_room);
            let rejoined = rejoin.is_some();
            let room = rejoin.unwrap_or_else(crate::bridge::fresh_room);
            st.room = Some(room.clone());
            Reply::Now(crate::bridge::livekit_connection_details(resume, rejoined, room))
        }
        other => Reply::Now(Err(format!("No handler registered for '{other}'"))),
    }
}

#[cfg(test)]
mod tests {
    use super::opens_outside;

    #[test]
    fn opens_outside_lets_only_web_mail_and_obsidians_open() {
        for url in ["https://x.dev", "HTTP://x.dev", "mailto:a@b.c", "obsidian://open?vault=v&file=n"] {
            assert!(opens_outside(url), "{url}");
        }
        for url in ["obsidian://new?file=x", "obsidian://open", "file:///etc/hosts", "/Applications/Calculator.app"] {
            assert!(!opens_outside(url), "{url}");
        }
    }
}
