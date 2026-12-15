//! Content windows: text, markdown, diff, media, 3D and PDF viewers. Shared by IPC, the voice agent and the MCP bridge.

use super::*;
use crate::content as files;
use crate::host::{Rect, WindowSpec};
use std::time::Duration;

const MAX_CONTENT_WINDOWS: usize = 10;

fn generate_id(st: &mut State) -> String {
    st.content_counter += 1;
    format!("content-{}-{}", now_ms(), st.content_counter)
}

fn create_window(app: &AppHandle, st: &mut State, id: &str) -> bool {
    if st.contents.len() > MAX_CONTENT_WINDOWS {
        eprintln!("[ContentWindow] Max content windows reached, ignoring create");
        return false;
    }
    let offset = (st.contents.len() as f64 - 1.0).max(0.0) * 30.0;
    let b = host::primary_display(app).bounds;
    let canvas = st.contents.get(id).map_or(false, |c| c.data["type"] == "canvas");
    let (w, h) = if canvas { (1100.0, 720.0) } else { (480.0, 360.0) };
    let rect = Rect { x: (b.x + (b.width - w) / 2.0).round() + offset, y: (b.y + (b.height - h) / 2.0).round() + offset, width: w, height: h };
    let mut spec = WindowSpec::new(id, &format!("window=content&id={id}"), rect);
    spec.min = Some((280.0, 180.0));
    spec.vibrancy = windows::current_vibrancy();
    spec.native_titlebar = true;
    windows::open(app, spec).is_some()
}

/// Reads what the window shows. `Err` carries not_pdf | not_found | too_large for PDFs, and
/// `Ok(None)` a missing/oversized file for the rest.
async fn load(mut data: Value) -> Result<Option<Value>, String> {
    if let Some(p) = data["path"].as_str() {
        data["path"] = json!(resolve_path(Some(p)));
    }
    // A diagram always opens in the design window (add-architecture-canvas).
    if data["path"].as_str().map_or(false, |p| p.ends_with(".excalidraw")) {
        data["type"] = json!("canvas");
    }
    let kind = data["type"].as_str().unwrap_or("").to_string();
    if kind == "pdf" {
        let path = data["path"].as_str().unwrap_or("").to_string();
        data["content"] = json!(files::read_pdf(&path)?);
        data["mimeType"] = json!("application/pdf");
        let (page, resumed) = files::start_page(&data["page"], store::pdf_last_page(&path));
        data["page"] = json!(page);
        data["resumed"] = json!(resumed);
        store::save_pdf_last_page(&path, page);
    }
    if kind == "image" {
        if let Some(c) = data["content"].as_str().filter(|c| !c.starts_with("data:") && (c.starts_with('/') || c.starts_with('~'))) {
            if data["path"].is_null() {
                data["path"] = json!(resolve_path(Some(c)));
            }
            data["content"] = Value::Null;
        }
    }
    if kind == "gallery" {
        // Same loading as a single image, per path; missing files are left out.
        let mut images = vec![];
        for p in data["paths"].as_array().cloned().unwrap_or_default().iter().filter_map(|p| p.as_str()) {
            let Some(path) = resolve_path(Some(p)) else { continue };
            let Ok(buf) = tokio::fs::read(&path).await else {
                eprintln!("[ContentWindow] File not found: {path}");
                continue;
            };
            let mime = files::mime_from_path("image", &path).unwrap_or("image/png");
            images.push(json!(format!("data:{mime};base64,{}", files::b64(&buf))));
        }
        if images.is_empty() {
            return Ok(None);
        }
        data["images"] = json!(images);
        return Ok(Some(data));
    }
    let path = data["path"].as_str().map(String::from);
    let has_content = data["content"].as_str().map_or(false, |c| !c.is_empty());
    if let (Some(path), false) = (path, has_content) {
        let Ok(meta) = tokio::fs::metadata(&path).await else {
            eprintln!("[ContentWindow] File not found: {path}");
            return Ok(None);
        };
        match kind.as_str() {
            "text" | "markdown" | "canvas" => data["content"] = json!(tokio::fs::read_to_string(&path).await.unwrap_or_default()),
            "image" | "audio" | "video" => {
                if kind != "image" && meta.len() > files::MEDIA_MAX_BYTES {
                    eprintln!("[ContentWindow] Media too large ({} bytes): {path}", meta.len());
                    return Ok(None);
                }
                let buf = tokio::fs::read(&path).await.unwrap_or_default();
                let mime = data["mimeType"].as_str().map(String::from).or_else(|| files::mime_from_path(&kind, &path).map(String::from)).unwrap_or_default();
                data["mimeType"] = json!(mime);
                data["content"] = json!(format!("data:{mime};base64,{}", files::b64(&buf)));
            }
            "3d" => {
                let buf = tokio::fs::read(&path).await.unwrap_or_default();
                let mime = data["mimeType"].as_str().map(String::from).or_else(|| files::mime_from_path("3d", &path).map(String::from)).unwrap_or_default();
                data["mimeType"] = json!(mime);
                data["content"] = json!(files::b64(&buf));
            }
            _ => {}
        }
    }
    Ok(Some(data))
}

/// Opens a content window. `Ok(None)` when nothing could be shown. Inline text first becomes a
/// temp file: every text window follows a file, and whoever edits that file updates the window.
pub async fn show(app: &AppHandle, mut data: Value) -> Result<Option<String>, String> {
    let inline = matches!(data["type"].as_str(), Some("text" | "markdown" | "stream")) && data["content"].as_str().map_or(false, |c| !c.is_empty());
    if inline {
        let probe = data.clone();
        let dir = main(app, move |_, st| tmp_dir(st, &probe)).await;
        write_temp(&dir, &mut data).await?;
    }
    let Some(data) = load(data).await? else { return Ok(None) };
    let id = main(app, move |app, st| {
        let id = generate_id(st);
        let mut stored = data;
        stored["id"] = json!(id);
        stored["state"] = json!("open");
        stored["createdAt"] = json!(now_ms() as u64);
        st.contents.insert(id.clone(), ContentEntry { data: stored.clone(), watchers: vec![] });
        st.content_order.push(id.clone());
        if !create_window(app, st, &id) {
            st.contents.remove(&id);
            st.content_order.retain(|x| *x != id);
            return None;
        }
        broadcast(app, "content:opened", vec![json!({ "id": id, "type": stored["type"], "title": stored["title"] })]);
        watch_file(app, st, &id, &stored);
        Some(id)
    }).await;
    Ok(id)
}

const TMP_MAX_AGE: Duration = Duration::from_secs(7 * 24 * 3600);

/// Where inline text lands: `<project>/.eurus/tmp` for the project at hand (the caller's `cwd`,
/// the panel that opened it, or the session Eurus is bridged to), else `~/.eurus/tmp`.
fn tmp_dir(st: &State, data: &Value) -> std::path::PathBuf {
    let panel_cwd = |p: &Panel| p.acp.as_ref().and_then(|a| a.cwd.clone()).or_else(|| p.data["cwd"].as_str().map(String::from));
    let from_source = || {
        (data["source"]["sourceType"] == "panel").then_some(())?;
        st.panels.get(data["source"]["sourceId"].as_str()?).and_then(panel_cwd)
    };
    let from_bridge = || {
        let s = st.bridge_session.as_deref()?;
        st.panels.values().find(|p| p.acp.as_ref().and_then(|a| a.session_id.as_deref()) == Some(s)).and_then(panel_cwd)
    };
    let project = data["cwd"].as_str().map(String::from).or_else(from_source).or_else(from_bridge).unwrap_or_else(home);
    std::path::Path::new(&project).join(".eurus").join("tmp")
}

pub fn is_temp(path: &str) -> bool {
    path.contains("/.eurus/tmp/")
}

/// Writes `content` to a new file in `dir` and points `path` at it (a `path` given with inline
/// content only lends its extension, as `eurus_show_text` uses it for the language).
async fn write_temp(dir: &std::path::Path, data: &mut Value) -> Result<(), String> {
    tokio::fs::create_dir_all(dir).await.map_err(|e| e.to_string())?;
    let dir2 = dir.to_path_buf();
    tauri::async_runtime::spawn_blocking(move || {
        sweep(&dir2);
        exclude_from_git(&dir2);
    });
    let ext = data["path"].as_str().and_then(|p| std::path::Path::new(p).extension()).map(|e| e.to_string_lossy().to_string())
        .unwrap_or_else(|| if data["type"] == "markdown" { "md".into() } else { "txt".into() });
    let slug: String = data["title"].as_str().unwrap_or("contenido").to_lowercase().chars()
        .map(|c| if c.is_alphanumeric() { c } else { '-' }).collect::<String>()
        .split('-').filter(|s| !s.is_empty()).take(6).collect::<Vec<_>>().join("-");
    let path = dir.join(format!("{}-{}.{ext}", if slug.is_empty() { "contenido" } else { &slug }, rand36(4)));
    tokio::fs::write(&path, data["content"].as_str().unwrap_or("")).await.map_err(|e| e.to_string())?;
    data["path"] = json!(path.to_string_lossy());
    Ok(())
}

/// Temp files untouched for a week go. ponytail: swept when something new lands in that folder,
/// not on a timer; a project never shown again keeps its old files until then.
fn sweep(dir: &std::path::Path) {
    for e in std::fs::read_dir(dir).into_iter().flatten().flatten() {
        let old = e.metadata().and_then(|m| m.modified()).ok().and_then(|t| t.elapsed().ok()).map_or(false, |age| age > TMP_MAX_AGE);
        if old {
            let _ = std::fs::remove_file(e.path());
        }
    }
}

/// `.eurus/tmp/` out of git through `info/exclude` (worktrees included), never the repo's .gitignore.
fn exclude_from_git(dir: &std::path::Path) {
    let Some(project) = dir.parent().and_then(|d| d.parent()) else { return };
    let out = std::process::Command::new("git").arg("-C").arg(project).args(["rev-parse", "--path-format=absolute", "--git-path", "info/exclude"]).output();
    let Some(file) = out.ok().filter(|o| o.status.success()).map(|o| String::from_utf8_lossy(&o.stdout).trim().to_string()) else { return };
    let current = std::fs::read_to_string(&file).unwrap_or_default();
    if current.lines().any(|l| l.trim() == ".eurus/tmp/") {
        return;
    }
    if let Some(parent) = std::path::Path::new(&file).parent() {
        let _ = std::fs::create_dir_all(parent);
    }
    let sep = if current.is_empty() || current.ends_with('\n') { "" } else { "\n" };
    let _ = std::fs::write(&file, format!("{current}{sep}.eurus/tmp/\n"));
}

/// Moves what a text window shows to `dest` (its temp file goes) and the window follows it from
/// then on. `text`: the editor's unsaved text, else what the window holds.
pub async fn save_as(app: &AppHandle, id: &str, dest: &str, text: Option<String>) -> Result<String, String> {
    let dest = resolve_path(Some(dest)).ok_or("invalid_path")?;
    let id2 = id.to_string();
    let (old, held) = main(app, move |_, st| {
        let c = st.contents.get(&id2).filter(|c| matches!(c.data["type"].as_str(), Some("text" | "markdown" | "stream")))?;
        Some((c.data["path"].as_str().map(String::from), c.data["content"].as_str().unwrap_or("").to_string()))
    }).await.ok_or("not_a_text_window")?;
    let text = text.unwrap_or(held);
    if tokio::fs::metadata(std::path::Path::new(&dest).parent().unwrap_or(std::path::Path::new("/"))).await.is_err() {
        return Err("destination folder does not exist".into());
    }
    super::canvas::write_atomic(&dest, &text).await?;
    if let Some(old) = old.filter(|o| is_temp(o) && *o != dest) {
        let _ = tokio::fs::remove_file(old).await;
    }
    let (id2, dest2) = (id.to_string(), dest.clone());
    main(app, move |app, st| {
        let Some(c) = st.contents.get_mut(&id2) else { return };
        c.data["path"] = json!(dest2);
        c.data["content"] = json!(text);
        let stored = c.data.clone();
        watch_file(app, st, &id2, &stored);
        emit(app, &id2, "content:update", vec![json!({ "path": dest2, "content": text })]);
    }).await;
    Ok(dest)
}

/// Text and markdown follow their file; a PDF and its comments too (a code agent may rewrite them).
fn watch_file(app: &AppHandle, st: &mut State, id: &str, stored: &Value) {
    use notify::Watcher;
    let Some(path) = stored["path"].as_str().map(String::from) else { return };
    let kind = stored["type"].as_str().unwrap_or("").to_string();
    if !matches!(kind.as_str(), "text" | "markdown" | "pdf" | "canvas") {
        return;
    }
    let mut watchers = Vec::new();
    let mut add = |file: String, comments: bool| {
        let (app, id, path, kind) = (app.clone(), id.to_string(), path.clone(), kind.clone());
        let target = file.clone();
        let w = notify::recommended_watcher(move |res: notify::Result<notify::Event>| {
            let Ok(ev) = res else { return };
            if !(ev.kind.is_modify() || ev.kind.is_create()) || !ev.paths.iter().any(|p| p.to_string_lossy() == target) {
                return;
            }
            let (app, id, path, kind) = (app.clone(), id.clone(), path.clone(), kind.clone());
            if comments {
                emit(&app, &id, "content:pdf-comments-changed", vec![]);
                return;
            }
            spawn(async move {
                // Wait for the writer to finish before reading.
                tokio::time::sleep(Duration::from_millis(if kind == "pdf" { 300 } else { 100 })).await;
                let content = if kind == "pdf" { files::read_pdf(&path).ok() } else { tokio::fs::read_to_string(&path).await.ok() };
                let Some(content) = content else { return };
                on_main(&app, move |app, st| {
                    if let Some(c) = st.contents.get_mut(&id) {
                        if c.data["content"] == content.as_str() {
                            return;
                        }
                        c.data["content"] = json!(content);
                        emit(app, &id, "content:update", vec![json!({ "content": content })]);
                    }
                });
            });
        });
        if let Ok(mut w) = w {
            // Watch the folder: editors replace files by rename, which drops a file watch.
            let dir = std::path::Path::new(&file).parent().map(|p| p.to_path_buf()).unwrap_or_default();
            if w.watch(&dir, notify::RecursiveMode::NonRecursive).is_ok() {
                watchers.push(w);
            }
        }
    };
    add(path.clone(), false);
    if kind == "pdf" {
        add(files::comments_path(&path), true);
    }
    if let Some(c) = st.contents.get_mut(id) {
        c.watchers = watchers;
    }
}

pub fn update(app: &AppHandle, st: &mut State, id: &str, partial: &Value) {
    if let Some(c) = st.contents.get_mut(id) {
        for (k, v) in partial.as_object().into_iter().flatten() {
            if !v.is_null() {
                c.data[k] = v.clone();
            }
        }
    }
    if let Some(t) = partial["title"].as_str() {
        windows::layer_update(app, st, id, Some(t), None);
    }
    if win(app, id).is_some() {
        emit(app, id, "content:update", vec![partial.clone()]);
    }
}

pub fn list(app: &AppHandle, st: &State) -> Value {
    let windows: Vec<Value> = st.content_order.iter().filter_map(|id| {
        let d = &st.contents.get(id)?.data;
        win(app, id)?;
        Some(json!({
            "id": id, "type": d["type"], "title": d["title"], "state": d["state"], "source": d["source"],
            "path": d["path"], "sourceLabel": source_label(st, &d["source"]), "createdAt": d["createdAt"],
        }))
    }).collect();
    json!({ "windows": windows, "activeContentWindowId": st.active_content })
}

fn source_label(st: &State, source: &Value) -> Value {
    match source["sourceType"].as_str() {
        Some("livekit") => json!("assistant"),
        Some("panel") => {
            let id = source["sourceId"].as_str().unwrap_or("");
            let p = st.panels.get(id);
            let cwd = p.and_then(|p| p.acp.as_ref().and_then(|a| a.cwd.clone())).or_else(|| p.and_then(|p| p.data["cwd"].as_str().map(String::from)));
            cwd.map(|c| json!(basename(&c))).unwrap_or(Value::Null)
        }
        _ => Value::Null,
    }
}

pub fn close_by_source(app: &AppHandle, st: &mut State, source_id: &str) -> Value {
    let ids: Vec<String> = st.contents.iter().filter(|(_, c)| c.data["source"]["sourceId"] == source_id).map(|(k, _)| k.clone()).collect();
    let mut closed = 0;
    for id in ids {
        if win(app, &id).is_some() {
            windows::close(app, st, &id);
            closed += 1;
        }
    }
    json!({ "closedCount": closed })
}

pub fn on_closed(app: &AppHandle, st: &mut State, id: &str) {
    st.contents.remove(id); // drops its file watchers
    st.content_order.retain(|x| x != id);
    if let Some(ctx) = st.editor_contexts.remove(id) {
        remember_pdf_page(st, &ctx);
    }
    if st.active_content.as_deref() == Some(id) {
        st.active_content = None;
    }
    broadcast(app, "content:closed", vec![json!({ "id": id })]);
}

pub fn resize(app: &AppHandle, id: &str, width: f64, height: f64) {
    let Some(w) = win(app, id) else { return };
    let Some(b) = host::bounds(&w) else { return };
    let area = host::display_matching(app, &b).work_area;
    let w2 = width.round().min((area.width * 0.85).round()).max(200.0);
    let h2 = height.round().min((area.height * 0.85).round()).max(150.0);
    // Top-left stays (a bare resize keeps the bottom edge on macOS) and the result stays on screen.
    host::set_bounds(&w, &host::on_screen(app, Rect { x: b.x, y: b.y, width: w2, height: h2 }));
}

pub fn set_state(app: &AppHandle, st: &mut State, id: &str, state: &str) {
    if let Some(c) = st.contents.get_mut(id) {
        c.data["state"] = json!(state);
    }
    if win(app, id).is_some() {
        emit(app, id, "content:state-change", vec![json!({ "id": id, "state": state })]);
    }
}

/// A closing PDF window saves its page now (and cancels a pending debounced save).
pub fn remember_pdf_page(st: &mut State, ctx: &Value) {
    let (Some(path), Some(page)) = (ctx["path"].as_str(), ctx["editor"]["page"].as_i64()) else { return };
    if ctx["language"].as_str().map(str::to_lowercase).as_deref() != Some("pdf") || page < 1 {
        return;
    }
    *st.pdf_page_stamp.entry(path.to_string()).or_insert(0) += 1;
    store::save_pdf_last_page(path, page);
}

/// `content:editor-context`: what the window's editor shows. A PDF's page is saved once it
/// settles for a second.
pub fn editor_context(app: &AppHandle, st: &mut State, id: &str, ctx: Value) {
    st.editor_contexts.insert(id.to_string(), ctx.clone());
    let (Some(path), Some(page)) = (ctx["path"].as_str().map(String::from), ctx["editor"]["page"].as_i64()) else { return };
    if ctx["language"].as_str().map(str::to_lowercase).as_deref() != Some("pdf") || page < 1 {
        return;
    }
    let stamp = st.pdf_page_stamp.get(&path).copied().unwrap_or(0) + 1;
    st.pdf_page_stamp.insert(path.clone(), stamp);
    let app = app.clone();
    spawn(async move {
        tokio::time::sleep(Duration::from_secs(1)).await;
        on_main(&app, move |_, st| {
            if st.pdf_page_stamp.get(&path) == Some(&stamp) {
                store::save_pdf_last_page(&path, page);
            }
        });
    });
}

/// Forwards `{page?, find?, highlight?, text?}` to a PDF window and waits (≤20 s) for its answer.
pub async fn pdf_command(app: &AppHandle, id: &str, cmd: Value) -> Value {
    window_command(app, id, "pdf", cmd).await
}

/// Same round trip for any content window type `kind` (`content:<kind>-command`, answered on
/// `content:pdf-result`, which only routes by request id).
pub async fn window_command(app: &AppHandle, id: &str, kind: &'static str, cmd: Value) -> Value {
    let (tx, rx) = oneshot::channel();
    let id2 = id.to_string();
    let sent = main(app, move |app, st| {
        let is_kind = st.contents.get(&id2).map_or(false, |c| c.data["type"] == kind);
        if !is_kind || win(app, &id2).is_none() {
            return false;
        }
        st.pdf_seq += 1;
        let req = st.pdf_seq;
        st.pdf_requests.insert(req, tx);
        emit(app, &id2, &format!("content:{kind}-command"), vec![json!(req), cmd]);
        true
    }).await;
    if !sent {
        return json!({ "ok": false, "code": format!("not_a_{kind}_window") });
    }
    match tokio::time::timeout(Duration::from_secs(20), rx).await {
        Ok(Ok(v)) => v,
        _ => json!({ "ok": false, "code": "timeout" }),
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[tokio::test]
    async fn inline_text_lands_in_a_git_excluded_temp_file() {
        let project = std::env::temp_dir().join(format!("eurus-tmp-test-{}", rand36(6)));
        std::fs::create_dir_all(&project).unwrap();
        assert!(std::process::Command::new("git").arg("init").arg("-q").arg(&project).status().unwrap().success());
        let dir = project.join(".eurus").join("tmp");
        let mut data = json!({ "type": "text", "title": "Mi Resumen: v2", "content": "hola", "path": "x/script.py" });
        write_temp(&dir, &mut data).await.unwrap();
        let path = data["path"].as_str().unwrap().to_string();
        assert!(is_temp(&path) && path.contains("/mi-resumen-v2-") && path.ends_with(".py"), "{path}");
        assert_eq!(std::fs::read_to_string(&path).unwrap(), "hola");
        // The exclusion runs in the background; a second write must not duplicate it.
        tokio::time::sleep(Duration::from_millis(500)).await;
        exclude_from_git(&dir);
        let exclude = std::fs::read_to_string(project.join(".git/info/exclude")).unwrap();
        assert_eq!(exclude.lines().filter(|l| *l == ".eurus/tmp/").count(), 1);
        let _ = std::fs::remove_dir_all(&project);
    }
}
