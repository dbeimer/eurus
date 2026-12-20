//! Updates: Tauri's updater reads `latest.json` from the latest GitHub release and checks it with
//! the updater's own key (`plugins.updater.pubkey`; the private half signs in release.yml), not
//! the Developer ID that signs the .app. Checked once per start; Settings → «Buscar
//! actualizaciones» checks again. Installing replaces the .app and restarts it.

use super::{confirm, desktop_state, main, spawn};
use serde_json::json;
use tauri::AppHandle;
use tauri_plugin_updater::{Update, UpdaterExt};
use tokio::sync::oneshot;

/// Looks for a newer release; if there is one, its notice goes to the confirmation window (the
/// answer comes later). Its version, or `None` if this is already the latest.
pub async fn check(app: AppHandle) -> Result<Option<String>, String> {
    let updater = app.updater().map_err(|e| e.to_string())?;
    let Some(update) = updater.check().await.map_err(|e| e.to_string())? else { return Ok(None) };
    let version = update.version.clone();
    spawn(async move {
        if let Err(e) = offer(app, update).await {
            eprintln!("[update] {e}");
        }
    });
    Ok(Some(version))
}

/// The notice: version, the release's notes and «Actualizar y reiniciar» / «Más tarde».
async fn offer(app: AppHandle, update: Update) -> Result<(), String> {
    let request = json!({
        "id": format!("update-{}", update.version),
        "source": "update",
        "question": format!("Eurus {} está disponible. Tienes la {}.", update.version, update.current_version),
        "notes": summary(update.body.as_deref().unwrap_or("")),
        "options": [
            { "id": "install", "label": "Actualizar y reiniciar", "intent": "allow" },
            { "id": "later", "label": "Más tarde", "intent": "neutral" },
        ],
        "voice": null,
    });
    let (tx, rx) = oneshot::channel();
    main(&app, move |app, st| {
        confirm::enqueue(app, st, request, Box::new(move |option| { let _ = tx.send(option); }))
    })
    .await;
    if rx.await.ok().flatten().as_deref() != Some("install") {
        return Ok(());
    }
    // Download and signature check first: a failure leaves the running app as it was.
    update.download_and_install(|_, _| {}, || {}).await.map_err(|e| e.to_string())?;
    main(&app, |app, st| {
        desktop_state::flush(app, st); // the windows and sessions to bring back
        st.quitting = true;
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
/// from the merged PRs) as a few lines for the notice: "* Title by @user in URL" → "Title".
fn summary(body: &str) -> Vec<String> {
    body.lines()
        .filter_map(|l| l.trim().strip_prefix("* ").or_else(|| l.trim().strip_prefix("- ")))
        .map(|l| l.split(" by @").next().unwrap_or(l).trim().to_string())
        .take(6) // ponytail: a notice, not a changelog; the release page has the rest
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
