//! Desktop state (restore-desktop-state): the Eurus transcript the orb shows and the open
//! windows (kind, origin, bounds), in `desktop-state.json` next to the settings. Written in the
//! background after a short delay and restored on every start.

use super::*;
use std::path::{Path, PathBuf};
use std::sync::atomic::{AtomicUsize, Ordering};
use std::sync::{mpsc, Arc, OnceLock};
use std::time::Duration;

pub const MAX_MESSAGES: usize = 50;
pub const MAX_INLINE_BYTES: usize = 256 * 1024;
const DELAY: Duration = Duration::from_secs(1);

pub fn path() -> PathBuf {
    store::store_path().with_file_name("desktop-state.json")
}

fn empty() -> Value {
    json!({ "version": 1, "messages": [], "windows": [] })
}

pub fn load() -> Value {
    load_from(&path())
}

fn load_from(path: &Path) -> Value {
    std::fs::read_to_string(path).ok().and_then(|t| serde_json::from_str::<Value>(&t).ok()).filter(|v| v.is_object()).unwrap_or_else(empty)
}

/// Temp file + rename: a crash mid-write never leaves half a file.
fn write_file(path: &Path, v: &Value) {
    if let Some(dir) = path.parent() {
        let _ = std::fs::create_dir_all(dir);
    }
    let tmp = path.with_extension("json.tmp");
    if std::fs::write(&tmp, v.to_string()).is_ok() {
        let _ = std::fs::rename(&tmp, path);
    }
}

/// Writes the latest value it was given once `delay` passes without a newer one.
pub struct Writer {
    tx: mpsc::Sender<Value>,
    #[allow(dead_code)] // read by the tests
    pub writes: Arc<AtomicUsize>,
}

impl Writer {
    pub fn spawn(path: PathBuf, delay: Duration) -> Writer {
        let (tx, rx) = mpsc::channel::<Value>();
        let writes = Arc::new(AtomicUsize::new(0));
        let count = writes.clone();
        std::thread::spawn(move || {
            while let Ok(mut latest) = rx.recv() {
                loop {
                    match rx.recv_timeout(delay) {
                        Ok(v) => latest = v,
                        Err(mpsc::RecvTimeoutError::Timeout) => break,
                        Err(mpsc::RecvTimeoutError::Disconnected) => return,
                    }
                }
                write_file(&path, &latest);
                count.fetch_add(1, Ordering::SeqCst);
            }
        });
        Writer { tx, writes }
    }

    pub fn set(&self, v: Value) {
        let _ = self.tx.send(v);
    }
}

static WRITER: OnceLock<Writer> = OnceLock::new();

fn writer() -> &'static Writer {
    WRITER.get_or_init(|| Writer::spawn(path(), DELAY))
}

/// Something changed: the snapshot is taken now (cheap), written later off the main thread.
pub fn mark_dirty(app: &AppHandle, st: &State) {
    if st.quitting {
        return; // windows going away on quit/relaunch are not "closed by the user"
    }
    writer().set(snapshot(app, st));
}

/// Quit/relaunch: written now. The writer also gets it so nothing older lands afterwards.
pub fn flush(app: &AppHandle, st: &State) {
    let snap = snapshot(app, st);
    write_file(&path(), &snap);
    writer().set(snap);
}

pub fn set_messages(st: &mut State, messages: &Value) {
    let all = messages.as_array().cloned().unwrap_or_default();
    let skip = all.len().saturating_sub(MAX_MESSAGES);
    st.messages = all.into_iter().skip(skip).collect();
}

// ── Snapshot ────────────────────────────────────────────────────────────────

fn bounds_of(app: &AppHandle, label: &str) -> Value {
    win(app, label).and_then(|w| host::bounds(&w)).map(|b| b.json()).unwrap_or(Value::Null)
}

pub fn snapshot(app: &AppHandle, st: &State) -> Value {
    let mut ids: Vec<&String> = st.layer.mru.iter().collect();
    ids.extend(st.layer.entries.iter().map(|(id, _)| id).filter(|id| !st.layer.mru.contains(*id)));
    let mut windows = vec![];
    for id in ids {
        let Some((_, e)) = st.layer.entries.iter().find(|(x, _)| x == id) else { continue };
        let entry = match e.kind.as_str() {
            "acp" => st.panels.get(id).and_then(|p| panel_entry(id, p)),
            "content" | "pdf" | "canvas" => st.contents.get(&e.label).and_then(|c| content_entry(&c.data)),
            _ => Some(json!({ "kind": "app", "id": e.label })),
        };
        if let Some(mut entry) = entry {
            entry["bounds"] = if st.hosted.contains(id) { Value::Null } else { bounds_of(app, &e.label) };
            windows.push(entry);
        }
    }
    // `agents` is not in the layer (its boxes are): it comes back if it was showing.
    if visible(app, "agents") {
        windows.push(json!({ "kind": "app", "id": "agents", "bounds": bounds_of(app, "agents") }));
    }
    json!({ "version": 1, "messages": st.messages, "windows": windows })
}

/// Chat panels with a session, as `relaunch` used to save them; the default assistant is spawned anew.
fn panel_entry(id: &str, p: &Panel) -> Option<Value> {
    let a = p.acp.as_ref()?;
    if p.data["isChat"] != true || p.data["isDefaultAssistant"] == true {
        return None;
    }
    Some(json!({
        "kind": "acp", "panelId": id, "profileId": p.data["profileIdOverride"], "cwd": a.cwd, "sessionId": a.session_id.as_ref()?,
        "model": a.options.as_ref().map(|o| o["models"]["currentModelId"].clone()).unwrap_or(Value::Null),
        "busy": a.busy,
    }))
}

/// What reopens a content window: its path when it has one; inline text, markdown and diff up
/// to `MAX_INLINE_BYTES`; media without a path is dropped.
pub fn content_entry(d: &Value) -> Option<Value> {
    let kind = d["type"].as_str()?;
    let mut e = json!({ "kind": "content", "type": kind, "title": d["title"], "source": d["source"] });
    if d["path"].is_string() {
        e["path"] = d["path"].clone();
        if kind == "pdf" {
            e["page"] = d["page"].clone();
        }
    } else if kind == "gallery" && d["paths"].is_array() {
        e["paths"] = d["paths"].clone();
    } else if matches!(kind, "text" | "markdown" | "diff") {
        let len = |k: &str| d[k].as_str().map_or(0, str::len);
        if len("content") + len("oldText") + len("newText") > MAX_INLINE_BYTES {
            return None;
        }
        for k in ["content", "oldText", "newText"] {
            if d[k].is_string() {
                e[k] = d[k].clone();
            }
        }
    } else {
        return None;
    }
    Some(e)
}

// ── Restore ─────────────────────────────────────────────────────────────────

fn rect(v: &Value) -> Option<Rect> {
    Some(Rect { x: v["x"].as_f64()?, y: v["y"].as_f64()?, width: v["width"].as_f64()?, height: v["height"].as_f64()? })
}

/// Saved bounds go through `on_screen`: a monitor that is gone pulls the window into a visible one.
pub fn place(app: &AppHandle, label: &str, bounds: &Value) {
    if let (Some(w), Some(r)) = (win(app, label), rect(bounds)) {
        host::set_bounds(&w, &host::on_screen(app, r));
    }
}

/// Every start: least recent first, so the last one in use ends on top. An entry that cannot
/// be opened is skipped.
pub async fn restore(app: AppHandle, saved: Value) {
    let windows = saved["windows"].as_array().cloned().unwrap_or_default();
    let mut panels = vec![];
    for w in windows.iter().rev() {
        match w["kind"].as_str() {
            Some("app") => {
                let (id, b) = (w["id"].as_str().unwrap_or("").to_string(), w["bounds"].clone());
                main(&app, move |app, st| {
                    if windows::open_app_window_by_id(app, st, &id) {
                        place(app, &id, &b);
                    }
                }).await;
            }
            Some("content") => {
                let mut data = w.clone();
                for k in ["kind", "bounds"] {
                    data.as_object_mut().map(|o| o.remove(k));
                }
                match content::show(&app, data).await {
                    Ok(Some(id)) => {
                        let b = w["bounds"].clone();
                        main(&app, move |app, _| place(app, &id, &b)).await;
                    }
                    other => eprintln!("[restore] content {} not restored: {other:?}", w["title"]),
                }
            }
            Some("acp") => panels.push(w.clone()),
            _ => {}
        }
    }
    // The sessions themselves live in the core: only their windows go back where they were.
    main(&app, move |app, st| {
        for p in panels {
            let (Some(id), bounds) = (p["panelId"].as_str().map(String::from), p["bounds"].clone()) else { continue };
            if st.panels.contains_key(&id) {
                if !st.hosted.contains(&id) {
                    place(app, &panel_label(&id), &bounds);
                }
            } else {
                st.saved_bounds.insert(id, bounds);
            }
        }
    }).await;
}

#[cfg(test)]
mod tests {
    use super::*;

    fn tmp(name: &str) -> PathBuf {
        std::env::temp_dir().join(format!("eurus-desktop-state-{name}-{}.json", now_ms()))
    }

    #[test]
    fn round_trip_and_empty_without_file() {
        let p = tmp("rt");
        assert_eq!(load_from(&p), empty());
        let v = json!({ "version": 1, "messages": [{ "role": "user", "text": "hola", "at": 1 }], "windows": [{ "kind": "app", "id": "settings" }] });
        write_file(&p, &v);
        assert_eq!(load_from(&p), v);
        let _ = std::fs::remove_file(&p);
    }

    #[test]
    fn writer_coalesces_and_flush_is_immediate() {
        let p = tmp("w");
        let w = Writer::spawn(p.clone(), Duration::from_millis(50));
        for i in 0..5 {
            w.set(json!({ "n": i }));
        }
        std::thread::sleep(Duration::from_millis(250));
        assert_eq!(w.writes.load(Ordering::SeqCst), 1);
        assert_eq!(load_from(&p)["n"], 4);
        write_file(&p, &json!({ "n": 9 })); // what `flush` does
        assert_eq!(load_from(&p)["n"], 9);
        let _ = std::fs::remove_file(&p);
    }

    #[test]
    fn messages_keep_the_last_fifty() {
        let mut st = State::default();
        let all: Vec<Value> = (0..60).map(|i| json!({ "role": "user", "text": i.to_string(), "at": i })).collect();
        set_messages(&mut st, &Value::Array(all));
        assert_eq!(st.messages.len(), MAX_MESSAGES);
        assert_eq!(st.messages[0]["text"], "10");
    }

    #[test]
    fn content_filter() {
        let md = json!({ "type": "markdown", "path": "/x/a.md", "title": "a", "content": "x".repeat(300_000) });
        assert_eq!(content_entry(&md).map(|e| (e["path"].clone(), e["content"].clone())), Some((json!("/x/a.md"), Value::Null)));
        let diff = json!({ "type": "diff", "oldText": "a".repeat(10_000), "newText": "b".repeat(10_000), "content": "" });
        assert_eq!(content_entry(&diff).unwrap()["oldText"].as_str().unwrap().len(), 10_000);
        let big = json!({ "type": "text", "content": "x".repeat(300 * 1024) });
        assert!(content_entry(&big).is_none());
        let img = json!({ "type": "image", "content": "data:image/png;base64,AAAA" });
        assert!(content_entry(&img).is_none());
        let pdf = json!({ "type": "pdf", "path": "/x/a.pdf", "page": 7 });
        assert_eq!(content_entry(&pdf).unwrap()["page"], 7);
    }

    #[test]
    fn layer_excludes_confirmation_and_halo() {
        assert!(windows::layer_id("confirmation").is_none());
        assert!(windows::layer_id("halo-1").is_none());
        assert!(windows::layer_id("content-1-1").is_some());
    }
}
