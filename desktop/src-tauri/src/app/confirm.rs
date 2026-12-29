//! The confirmation window's queue: code-agent permissions from the core (answered with
//! `respond`; Eurus may answer them first by voice) and Eurus' own confirmations.

use super::*;
use std::time::Duration;

// ── Queue ───────────────────────────────────────────────────────────────────

/// Cards (an agent's question, or a confirmation of Eurus that brings one) are answered in the main
/// window's chat while it is in view, or in their session's panel while that is; everything else,
/// and those with no chat to show them, here. `panels`: session → window that has it in view.
fn head(queue: &[Value], chat: bool, panels: &HashMap<String, String>) -> Option<usize> {
    let in_panel = |r: &Value| r["source"] == "question" && r["panelId"].as_str().map_or(false, |id| panels.contains_key(id));
    queue.iter().position(|r| !(in_chat(r) && (chat || in_panel(r) || r["putAway"] == true)))
}

fn in_chat(r: &Value) -> bool {
    r["source"] == "question" || r["card"].is_object()
}

/// Adds a request; `resolver` gets the chosen option id (None = cancelled).
pub fn enqueue(app: &AppHandle, st: &mut State, request: Value, resolver: Resolver) {
    let id = request["id"].as_str().unwrap_or("").to_string();
    st.confirmation_queue.push(request);
    sessions::notify_panels_changed(app);
    st.confirmation_lookup.insert(id, resolver);
    notify_questions(app, st);
    if head(&st.confirmation_queue, st.chat_surface, &st.panels_in_view) == Some(st.confirmation_queue.len() - 1) {
        show_window(app, st);
    } else {
        send_current(app, st);
    }
}

pub fn questions(st: &State) -> Vec<Value> {
    st.confirmation_queue.iter().filter(|r| in_chat(r)).cloned().collect()
}

pub fn notify_questions(app: &AppHandle, st: &State) {
    broadcast(app, "questions:state", vec![json!(questions(st))]);
}

pub fn send_current(app: &AppHandle, st: &State) {
    let Some(i) = head(&st.confirmation_queue, st.chat_surface, &st.panels_in_view) else { return };
    if win(app, "confirmation").is_none() {
        return;
    }
    let current = &st.confirmation_queue[i];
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

fn hide(app: &AppHandle) {
    if let Some(w) = win(app, "confirmation").filter(|w| w.is_visible().unwrap_or(false)) {
        let _ = w.hide();
    }
}

pub fn has_head(st: &State) -> bool {
    head(&st.confirmation_queue, st.chat_surface, &st.panels_in_view).is_some()
}

/// After the queue changed: shows what is left, or hides.
fn settle(app: &AppHandle, st: &State) {
    notify_questions(app, st);
    if has_head(st) {
        send_current(app, st);
    } else {
        hide(app);
    }
}

fn take(app: &AppHandle, st: &mut State, id: &str) -> Option<Resolver> {
    let i = st.confirmation_queue.iter().position(|r| r["id"] == id)?;
    st.confirmation_queue.remove(i);
    sessions::notify_panels_changed(app);
    st.confirmation_lookup.remove(id)
}

/// Cancels what the window shows. A question is only put away: silence never answers it.
pub fn resolve_current(app: &AppHandle, st: &mut State) {
    let Some(current) = head(&st.confirmation_queue, st.chat_surface, &st.panels_in_view).map(|i| st.confirmation_queue[i].clone()) else { return };
    if current["source"] == "question" {
        return put_away(app, st, current["id"].as_str().unwrap_or(""));
    }
    respond(app, st, current["id"].as_str().unwrap_or(""), None);
}

/// `confirmation:respond`: the user's choice for a request.
pub fn respond(app: &AppHandle, st: &mut State, request_id: &str, option: Option<String>) {
    let Some(resolve) = take(app, st, request_id) else { return };
    resolve(option);
    settle(app, st);
}

/// «Cancelar» on a question: it stays open, out of the window until the view changes.
pub fn put_away(app: &AppHandle, st: &mut State, id: &str) {
    if let Some(r) = st.confirmation_queue.iter_mut().find(|r| r["id"] == id) {
        r["putAway"] = json!(true);
    }
    settle(app, st);
}

/// What the ACP host holds of a card with fields; null in the others.
fn form(from: &Value) -> Value {
    if !from["rev"].is_number() {
        return Value::Null;
    }
    json!({ "rev": from["rev"], "values": from["values"], "selected": from["selected"], "history": from["history"] })
}

/// Puts a newer version of a card with fields in the queue. True if it changed.
fn update_form(queue: &mut [Value], msg: &Value) -> bool {
    let Some(r) = queue.iter_mut().find(|r| r["source"] == "question" && r["id"] == msg["request"]) else { return false };
    if msg["rev"].as_i64() <= r["form"]["rev"].as_i64() {
        return false;
    }
    r["form"] = form(msg);
    true
}

/// Somebody changed an open card: it is redrawn where it is, never brought to the front.
pub fn card_changed(app: &AppHandle, st: &mut State, msg: &Value) {
    if update_form(&mut st.confirmation_queue, msg) {
        notify_questions(app, st);
        send_current(app, st);
    }
}

/// `confirmation:card`: the user's changes on a card with fields; its `card` event redraws it.
pub async fn change_card(p: Value) -> Value {
    match core_link::call("card", json!({ "request": p["requestId"], "rev": p["rev"], "ops": p["ops"], "by": "user", "via": "screen" })).await {
        Ok(r) => r,
        Err(e) => json!({ "ok": false, "error": e }),
    }
}

/// The answer to a question card goes to the ACP host; its `resolved` event closes it
/// everywhere. One the host refuses stays open.
pub fn answer_question(app: &AppHandle, request_id: String, option: Option<String>, text: Option<String>, model: Option<String>, last: Value) {
    let app = app.clone();
    spawn(async move {
        let sent = core_link::call("respond", json!({ "request": request_id, "option": option, "text": text, "model": model, "by": "user", "via": "screen", "ops": last["ops"], "rev": last["rev"] })).await;
        if !matches!(&sent, Ok(r) if r["ok"] != false) {
            eprintln!("[acp-host] respond: {sent:?}");
            on_main(&app, |app, st| settle(app, st));
        }
    });
}

/// The main window says whether its chat is in view: questions move between it and this window.
pub fn set_surface(app: &AppHandle, st: &mut State, chat: bool) {
    if std::mem::replace(&mut st.chat_surface, chat) == chat {
        return;
    }
    view_changed(app, st);
}

/// A panel says whether its session is in view in `window`: its question is answered there.
pub fn set_panel_in_view(app: &AppHandle, st: &mut State, window: &str, session: &str, seen: bool) {
    let had = st.panels_in_view.contains_key(session);
    if seen {
        st.panels_in_view.insert(session.to_string(), window.to_string());
    } else if st.panels_in_view.get(session).map_or(false, |w| w == window) {
        st.panels_in_view.remove(session); // not if another window took the session meanwhile
    }
    if st.panels_in_view.contains_key(session) != had {
        view_changed(app, st);
    }
}

/// A window is gone, and with it the sessions it had in view.
pub fn window_gone(app: &AppHandle, st: &mut State, window: &str) {
    let before = st.panels_in_view.len();
    st.panels_in_view.retain(|_, w| w != window);
    if st.panels_in_view.len() != before && !st.quitting {
        view_changed(app, st);
    }
}

fn view_changed(app: &AppHandle, st: &mut State) {
    for r in st.confirmation_queue.iter_mut().filter(|r| r["putAway"] == true) {
        r["putAway"] = json!(false);
    }
    if !has_head(st) {
        hide(app);
    } else if visible(app, "confirmation") {
        send_current(app, st); // already up: another panel coming or going never takes the focus
    } else {
        show_window(app, st);
    }
    notify_questions(app, st);
}

/// Request `id` was answered elsewhere: it leaves the queue without answering again.
pub fn drop_request(app: &AppHandle, st: &mut State, id: &str) {
    if take(app, st, id).is_some() {
        settle(app, st);
    }
}

pub fn build_question_request(request: &Value) -> Value {
    json!({
        "id": request["id"], "source": "question", "panelId": request["session"],
        "question": request["card"]["title"], "card": request["card"], "details": Value::Null,
        "options": request["card"]["options"].as_array().into_iter().flatten().map(|o| json!({
            "id": o["id"], "label": o["label"], "effect": o["effect"], "recommended": o["recommended"], "intent": "neutral",
        })).collect::<Vec<_>>(),
        "form": form(request), "voice": null,
    })
}

fn yes_no(id: &str, question: &str) -> Value {
    build_voice_agent_request(id, &json!(question), &Value::Null, &json!([
        { "optionId": "yes", "name": "Sí", "kind": "allow_once" },
        { "optionId": "no", "name": "No", "kind": "reject_once" },
    ]))
}

/// `eurus_confirm`: a yes/no in the same queue as every other card.
pub async fn ask(app: &AppHandle, question: String) -> bool {
    let (tx, rx) = oneshot::channel();
    main(app, move |app, st| {
        let req = yes_no(&format!("confirm-{}-{}", now_ms(), rand36(4)), &question);
        enqueue(app, st, req, Box::new(move |o| { let _ = tx.send(o); }));
    }).await;
    rx.await.ok().flatten().as_deref() == Some("yes")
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

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn questions_wait_in_the_chat_while_it_is_in_view() {
        let queue = vec![json!({ "source": "question" }), json!({ "source": "acp-tool" })];
        let none = HashMap::new();
        assert_eq!(head(&queue, true, &none), Some(1)); // permissions still open the window
        assert_eq!(head(&queue[..1], true, &none), None);
        assert_eq!(head(&queue[..1], false, &none), Some(0)); // minimised: the window takes it
    }

    #[test]
    fn a_question_waits_in_its_panel_while_it_is_in_view() {
        let queue = vec![json!({ "source": "question", "panelId": "acp-1" }), json!({ "source": "question", "panelId": "acp-2" })];
        let seen = HashMap::from([("acp-1".to_string(), "agents".to_string())]);
        assert_eq!(head(&queue[..1], false, &seen), None);
        assert_eq!(head(&queue, false, &seen), Some(1)); // the other session's has no chat in view
        let permission = vec![json!({ "source": "acp-tool", "panelId": "acp-1" })];
        assert_eq!(head(&permission, false, &seen), Some(0)); // the panel does not show permissions
    }

    #[test]
    fn a_confirmation_with_a_card_is_asked_in_the_chat() {
        let queue = vec![json!({ "source": "voice-agent", "card": { "title": "Completar" } })];
        assert_eq!(head(&queue, true, &HashMap::new()), None);
        assert_eq!(head(&queue, false, &HashMap::new()), Some(0));
    }

    #[test]
    fn a_question_put_away_lets_the_next_request_through() {
        let queue = vec![json!({ "source": "question", "putAway": true }), json!({ "source": "acp-tool" })];
        assert_eq!(head(&queue, false, &HashMap::new()), Some(1));
    }

    #[test]
    fn a_question_card_keeps_its_options() {
        let built = build_question_request(&json!({ "id": "q-1", "session": "acp-2", "card": {
            "title": "¿Cómo?", "kind": "choice", "options": [{ "id": "a", "label": "A", "recommended": true }] } }));
        assert_eq!(built["panelId"], "acp-2");
        assert_eq!(built["options"][0]["recommended"], true);
    }

    #[test]
    fn a_card_with_fields_takes_only_newer_versions() {
        let card = json!({ "title": "Publicar", "kind": "form", "options": [], "parts": [{ "id": "canal" }] });
        let built = build_question_request(&json!({ "id": "q-1", "card": card, "rev": 0, "values": {} }));
        assert_eq!(built["form"]["rev"], 0);
        let mut queue = vec![built];
        let msg = |rev: i64| json!({ "request": "q-1", "rev": rev, "values": { "canal": "Beta" } });
        assert!(update_form(&mut queue, &msg(2)));
        assert!(!update_form(&mut queue, &msg(1)));
        assert_eq!(queue[0]["form"]["values"]["canal"], "Beta");
        assert!(!update_form(&mut queue, &json!({ "request": "q-2", "rev": 9 })));
        assert!(build_question_request(&json!({ "id": "q-3", "card": {} }))["form"].is_null());
    }

    #[test]
    fn a_confirmation_offers_yes_and_no() {
        let built = yes_no("c-1", "¿Borro?");
        assert_eq!(built["question"], "¿Borro?");
        assert_eq!(built["options"][0]["id"], "yes");
        assert_eq!(built["options"][1]["intent"], "deny");
    }
}
