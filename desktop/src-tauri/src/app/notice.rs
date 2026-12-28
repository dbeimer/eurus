//! Desktop notifications for proactive notices (eurus-agent docs/notifications.md).
//!
//! Eurus sends `proactiveNotice` once it finished saying a notice; `show` notifies only if no
//! Eurus window (orb, panels, agents…) is focused. A click focuses `input` (+ the ACP panel) and
//! goes back to Eurus as `noticeOpened`. Focusing any Eurus window clears the notification center.

use super::*;

const BODY_MAX: usize = 160;
const APP_ID: &str = "io.github.dbeimer.eurus";

pub fn show(app: &AppHandle, st: &mut State, payload: Value) {
    #[cfg(target_os = "macos")]
    {
        if app.webview_windows().values().any(|w| w.is_focused().unwrap_or(false)) {
            eprintln!("[notice] skipped (Eurus focused) | key={}", payload["key"]);
            return;
        }
        eprintln!("[notice] shown | key={}", payload["key"]);
        let text = payload["text"].as_str().unwrap_or("");
        let body: String = if text.chars().count() > BODY_MAX {
            text.chars().take(BODY_MAX - 1).chain(std::iter::once('…')).collect()
        } else {
            text.to_string()
        };
        st.notice_keys.push(payload["key"].to_string());
        let app = app.clone();
        // `send` blocks until the user reacts (or it is dismissed): one light thread each.
        std::thread::spawn(move || {
            let _ = mac_notification_sys::set_application(APP_ID);
            let sent = mac_notification_sys::Notification::new()
                .title("Eurus")
                .message(&body)
                .wait_for_click(true)
                .send();
            if let Ok(mac_notification_sys::NotificationResponse::Click) = sent {
                on_main(&app, move |app, st| clicked(app, st, payload));
            }
        });
    }
    #[cfg(not(target_os = "macos"))]
    let _ = (app, st, payload);
}

#[cfg(target_os = "macos")]
fn clicked(app: &AppHandle, st: &mut State, payload: Value) {
    eprintln!("[notice] clicked | key={}", payload["key"]);
    windows::show_input(app, st);
    if let Some(w) = win(app, "input") {
        let _ = w.set_focus();
    }
    // A task's own session is reached through its task.
    let task = st.core_sessions.iter()
        .find(|s| s["session"] == payload["ref"] && s["kind"] == "task")
        .map(|s| s["task"].clone());
    if let Some(task) = task {
        emit(app, "input", "tasks:open", vec![json!({ "ref": task, "focus": "question" })]);
    } else if payload["source"] == "acp" {
        if let Some(id) = payload["ref"].as_str().filter(|id| st.panels.contains_key(*id)) {
            sessions::show_panel(app, st, id, true);
        }
    }
    if let Some(task) = payload["ref"].as_str().and_then(|r| r.strip_prefix("task:")) {
        emit(app, "input", "tasks:open", vec![json!({ "ref": task, "focus": "question" })]);
    }
    emit(app, "input", "notice:opened", vec![payload]);
}

/// An Eurus window got the focus: take Eurus' delivered notifications out of the notification center.
pub fn clear(st: &mut State) {
    if st.notice_keys.is_empty() {
        return;
    }
    st.notice_keys.clear();
    #[cfg(target_os = "macos")]
    unsafe {
        use objc::{class, msg_send, runtime::Object, sel, sel_impl};
        // ponytail: deprecated API, but it is what mac-notification-sys posts through.
        let center: *mut Object = msg_send![class!(NSUserNotificationCenter), defaultUserNotificationCenter];
        if !center.is_null() {
            let _: () = msg_send![center, removeAllDeliveredNotifications];
        }
    }
}
