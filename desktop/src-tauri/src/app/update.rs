//! Updates: Tauri's updater reads `latest.json` from the latest GitHub release and checks it with
//! the updater's own key (`plugins.updater.pubkey`; the private half signs in release.yml), not
//! the Developer ID that signs the .app. Checked once per start; Settings → «Buscar
//! actualizaciones» checks again. Installing replaces the .app and restarts it.

use super::{desktop_state, main, spawn};
use tauri::AppHandle;
use tauri_plugin_updater::UpdaterExt;

/// Looks for a newer release; if there is one, asks and installs it. `Ok(None)`: already the latest.
pub async fn check(app: AppHandle) -> Result<Option<String>, String> {
    let updater = app.updater().map_err(|e| e.to_string())?;
    let Some(update) = updater.check().await.map_err(|e| e.to_string())? else { return Ok(None) };
    let version = update.version.clone();
    let notes = summary(update.body.as_deref().unwrap_or(""));
    let question = format!(
        "Eurus {version} está disponible (tienes la {}).{}\n\n¿Actualizar ahora? La app se reinicia al terminar.",
        update.current_version,
        if notes.is_empty() { String::new() } else { format!("\n\nNovedades:\n{notes}") }
    );
    let app2 = app.clone();
    let yes = tauri::async_runtime::spawn_blocking(move || crate::host::confirm(&app2, &question))
        .await
        .unwrap_or(false);
    if yes {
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
    Ok(Some(version))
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
/// from the merged PRs) as a few lines for the dialog: "* Title by @user in URL" → "• Title".
fn summary(body: &str) -> String {
    let items: Vec<String> = body
        .lines()
        .filter_map(|l| l.trim().strip_prefix("* ").or_else(|| l.trim().strip_prefix("- ")))
        .map(|l| format!("• {}", l.split(" by @").next().unwrap_or(l).trim()))
        .take(8) // ponytail: a dialog, not a changelog; the release page has the rest
        .collect();
    items.join("\n")
}

#[cfg(test)]
mod tests {
    #[test]
    fn summary_keeps_pr_titles() {
        let body = "## What's Changed\n* feat: cursor by @dbeimer in https://x/pull/2\n- fix: voz\n\n**Full Changelog**: v0.1.0...v0.2.0\nEurus Desktop for macOS";
        assert_eq!(super::summary(body), "• feat: cursor\n• fix: voz");
        assert_eq!(super::summary("Eurus Desktop for macOS"), "");
    }
}
