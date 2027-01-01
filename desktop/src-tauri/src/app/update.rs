//! Updates: Tauri's updater reads `latest.json` from the latest GitHub release and checks it with
//! the updater's own key (`plugins.updater.pubkey`; the private half signs in release.yml), not
//! the Developer ID that signs the .app. Checked once per start (quietly: a newer one only shows
//! as the «Actualizar» tag next to Ajustes); Ajustes → Actualizaciones checks again and installs.

use super::{desktop_state, emit, main, spawn};
use serde_json::{json, Value};
use std::sync::Mutex;
use tauri::AppHandle;
use tauri_plugin_updater::{Update, UpdaterExt};

/// The newer release found by the last check, ready to install.
static PENDING: Mutex<Option<Update>> = Mutex::new(None);

/// `{version, current, notes}` of the pending update, or null: the tag next to Ajustes and the
/// Actualizaciones tab show it (`update:get`, `update:state`).
pub fn state() -> Value {
    PENDING.lock().unwrap().as_ref().map_or(Value::Null, |u| json!({
        "version": u.version, "current": u.current_version,
        "notes": summary(u.body.as_deref().unwrap_or("")),
    }))
}

/// Looks for a newer release and tells the windows. Its state (see `state`), null if this is
/// already the latest.
pub async fn check(app: AppHandle) -> Result<Value, String> {
    let updater = app.updater().map_err(|e| e.to_string())?;
    let found = updater.check().await.map_err(|e| e.to_string())?;
    *PENDING.lock().unwrap() = found;
    let st = state();
    for label in ["input", "settings"] {
        emit(&app, label, "update:state", vec![st.clone()]);
    }
    Ok(st)
}

/// «Actualizar»: download, signature check, install and restart. A failure leaves the running
/// app as it was.
pub async fn install(app: AppHandle) -> Result<Value, String> {
    let update = PENDING.lock().unwrap().clone().ok_or("No hay ninguna actualización pendiente")?;
    update.download_and_install(|_, _| {}, || {}).await.map_err(|e| e.to_string())?;
    main(&app, |app, st| {
        desktop_state::flush(app, st); // the windows and sessions to bring back
        st.quitting = true;
        super::media::release();
        crate::launcher::stop();
    })
    .await;
    app.restart();
}

pub fn check_at_start(app: &AppHandle) {
    if cfg!(debug_assertions) {
        return; // `tauri dev`: nothing to replace
    }
    let app = app.clone();
    spawn(async move {
        if let Err(e) = check(app).await {
            eprintln!("[update] {e}");
        }
    });
}

/// The release notes (`latest.json` → `notes`, the GitHub release body that release.yml builds
/// from the merged PRs) as a few lines for Ajustes → Actualizaciones: "* Title by @user in URL" → "Title".
fn summary(body: &str) -> Vec<String> {
    body.lines()
        .filter_map(|l| l.trim().strip_prefix("* ").or_else(|| l.trim().strip_prefix("- ")))
        .map(|l| l.split(" by @").next().unwrap_or(l).trim().to_string())
        .take(6) // ponytail: a summary, not a changelog; the release page has the rest
        .collect()
}

#[cfg(test)]
mod tests {
    #[test]
    fn summary_keeps_pr_titles() {
        let body = "## What's Changed\n* feat: cursor by @dbeimer in https://x/pull/2\n- fix: voz\n\n**Full Changelog**: v0.1.0...v0.2.0\nEurus Desktop for macOS";
        assert_eq!(super::summary(body), ["feat: cursor", "fix: voz"]);
        assert!(super::summary("Eurus Desktop for macOS").is_empty());
    }
}
