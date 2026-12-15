//! File-backed content: MIME lookup, PDF loading and `<name>.comments.json`.

use base64::Engine;
use serde_json::{json, Value};
use std::path::Path;

// ponytail: audio/video load whole as data URLs; serve them through a protocol with Range
// requests if big files show up.
pub const MEDIA_MAX_BYTES: u64 = 100 * 1024 * 1024;

pub fn mime_from_path(kind: &str, path: &str) -> Option<&'static str> {
    let ext = Path::new(path).extension().and_then(|e| e.to_str()).unwrap_or("").to_lowercase();
    let (table, fallback): (&[(&str, &'static str)], &'static str) = match kind {
        "image" => (&[("png", "image/png"), ("jpg", "image/jpeg"), ("jpeg", "image/jpeg"), ("gif", "image/gif"),
            ("webp", "image/webp"), ("svg", "image/svg+xml"), ("bmp", "image/bmp"), ("ico", "image/x-icon")], "image/png"),
        "3d" => (&[("glb", "model/gltf-binary"), ("gltf", "model/gltf+json"), ("obj", "model/obj"),
            ("fbx", "application/octet-stream")], "model/gltf-binary"),
        "audio" => (&[("mp3", "audio/mpeg"), ("wav", "audio/wav"), ("m4a", "audio/mp4"), ("aac", "audio/aac"),
            ("ogg", "audio/ogg"), ("oga", "audio/ogg"), ("opus", "audio/ogg"), ("flac", "audio/flac"),
            ("webm", "audio/webm"), ("aif", "audio/aiff"), ("aiff", "audio/aiff")], "audio/mpeg"),
        "video" => (&[("mp4", "video/mp4"), ("m4v", "video/mp4"), ("mov", "video/quicktime"), ("webm", "video/webm"),
            ("ogv", "video/ogg")], "video/mp4"),
        _ => return None,
    };
    Some(table.iter().find(|(e, _)| *e == ext).map(|(_, m)| *m).unwrap_or(fallback))
}

pub fn b64(data: &[u8]) -> String {
    base64::engine::general_purpose::STANDARD.encode(data)
}

/// Images the agents and Eurus take as images (bigger ones go as plain files).
const ATTACH_IMAGES: &[&str] = &["png", "jpg", "jpeg", "gif", "webp"];
const ATTACH_IMAGE_MAX: u64 = 20 * 1024 * 1024;

/// Dropped or picked files as attachments: `{name, path}`, plus `{data, mimeType}` (base64)
/// for images. Folders and missing paths are left out.
pub async fn attachments(paths: Vec<String>) -> Value {
    let mut out = vec![];
    for path in paths {
        let Ok(meta) = tokio::fs::metadata(&path).await else { continue };
        if !meta.is_file() {
            continue;
        }
        let p = Path::new(&path);
        let name = p.file_name().map(|n| n.to_string_lossy().to_string()).unwrap_or_else(|| path.clone());
        let mut item = json!({ "name": name, "path": path });
        let ext = p.extension().and_then(|e| e.to_str()).unwrap_or("").to_lowercase();
        if ATTACH_IMAGES.contains(&ext.as_str()) && meta.len() <= ATTACH_IMAGE_MAX {
            if let Ok(buf) = tokio::fs::read(&path).await {
                item["data"] = json!(b64(&buf));
                item["mimeType"] = json!(mime_from_path("image", &path));
            }
        }
        out.push(item);
    }
    Value::Array(out)
}

/// A PDF as base64. Errors: not_pdf | not_found | too_large.
pub fn read_pdf(path: &str) -> Result<String, String> {
    if !path.to_lowercase().ends_with(".pdf") {
        return Err("not_pdf".into());
    }
    let meta = std::fs::metadata(path).map_err(|_| "not_found".to_string())?;
    if !meta.is_file() {
        return Err("not_found".into());
    }
    if meta.len() > MEDIA_MAX_BYTES {
        return Err("too_large".into());
    }
    let buf = std::fs::read(path).map_err(|_| "not_found".to_string())?;
    if !buf.starts_with(b"%PDF-") {
        return Err("not_pdf".into());
    }
    Ok(b64(&buf))
}

/// Explicit page wins; otherwise resume the remembered one; otherwise page 1.
pub fn start_page(requested: &Value, remembered: Option<i64>) -> (i64, bool) {
    let req = requested.as_f64().or_else(|| requested.as_str().and_then(|s| s.parse().ok()));
    if let Some(r) = req.filter(|r| r.fract() == 0.0 && *r >= 1.0) {
        return (r as i64, false);
    }
    match remembered {
        Some(m) if m >= 1 => (m, true),
        _ => (1, false),
    }
}

// ── Comments ────────────────────────────────────────────────────────────────

const ABOUT: &str = "Comentarios del visor de Eurus. Para aplicar una corrección: cambia el PDF \
(guarda antes <nombre>.orig.pdf si no existe), añade al hilo {author: 'agent', at, text} \
con lo que cambiaste y pon status: 'applied'. Si no pudiste, deja status: 'open' y explica por qué en el hilo.";
const KINDS: [&str; 2] = ["comment", "correction"];
const STATUSES: [&str; 3] = ["open", "applied", "resolved"];
const AUTHORS: [&str; 3] = ["user", "assistant", "agent"];

pub fn comments_path(pdf: &str) -> String {
    let re = regex::Regex::new(r"(?i)\.pdf$").unwrap();
    format!("{}.comments.json", re.replace(pdf, ""))
}

/// Local time, seconds precision, no zone: the shape Python's isoformat gives.
fn now() -> String {
    chrono::Local::now().format("%Y-%m-%dT%H:%M:%S").to_string()
}

pub fn read_comments(pdf: &str) -> Result<Value, String> {
    let raw = match std::fs::read_to_string(comments_path(pdf)) {
        Ok(raw) => raw,
        Err(e) if e.kind() == std::io::ErrorKind::NotFound => {
            let name = Path::new(pdf).file_name().and_then(|n| n.to_str()).unwrap_or("");
            return Ok(json!({ "version": 1, "pdf": name, "about": ABOUT, "lastId": 0, "comments": [] }));
        }
        Err(e) => return Err(e.to_string()),
    };
    match serde_json::from_str::<Value>(&raw) {
        Ok(data) if data["comments"].is_array() => Ok(data),
        _ => Err("bad_comments_file".into()),
    }
}

/// Re-read, apply `f`, write `.tmp` and rename over the file.
// ponytail: no lock; two writers in the same instant can lose one change.
fn mutate(pdf: &str, f: impl FnOnce(&mut Value) -> Result<(), String>) -> Result<Value, String> {
    let mut data = read_comments(pdf)?;
    f(&mut data)?;
    data["about"] = json!(ABOUT);
    let file = comments_path(pdf);
    let tmp = format!("{file}.tmp");
    let text = serde_json::to_string_pretty(&data).map_err(|e| e.to_string())? + "\n";
    std::fs::write(&tmp, text).map_err(|e| e.to_string())?;
    std::fs::rename(&tmp, &file).map_err(|e| e.to_string())?;
    Ok(data)
}

/// Ids are c1, c2… and never reused, even after a delete (`lastId` keeps the count).
fn next_id(data: &mut Value) -> String {
    let max = data["comments"].as_array().unwrap().iter()
        .map(|c| c["id"].as_str().and_then(|s| s.get(1..)).and_then(|n| n.parse::<i64>().ok()).unwrap_or(0))
        .fold(data["lastId"].as_i64().unwrap_or(0), i64::max);
    data["lastId"] = json!(max + 1);
    format!("c{}", max + 1)
}

fn valid_anchor(a: &Value) -> bool {
    let nonblank = |v: &Value| v.as_str().map_or(false, |s| !s.trim().is_empty());
    match a["type"].as_str() {
        Some("text") => nonblank(&a["quote"]),
        Some("image") => a["index"].as_i64().map_or(false, |i| i >= 1) && a["index"].is_i64(),
        Some("region") => a["rect"].as_array().map_or(false, |r| r.len() == 4) || nonblank(&a["text"]),
        _ => false,
    }
}

fn find<'a>(data: &'a mut Value, id: &Value) -> Result<&'a mut Value, String> {
    data["comments"].as_array_mut().unwrap().iter_mut().find(|c| c["id"] == *id).ok_or("not_found".to_string())
}

/// IPC `content:pdf-comments`: load | add | reply | set_status | delete.
pub fn comments_action(pdf: &str, action: &str, args: &Value) -> Value {
    let author = args["author"].as_str().filter(|a| AUTHORS.contains(a)).unwrap_or("user").to_string();
    let text = args["text"].as_str().unwrap_or("").trim().to_string();
    let result = if action == "load" {
        read_comments(pdf)
    } else {
        mutate(pdf, |d| {
            match action {
                "add" => {
                    let kind = args["kind"].as_str().unwrap_or("");
                    let proposal = args["proposal"].as_str().unwrap_or("").trim().to_string();
                    if !KINDS.contains(&kind) { return Err("bad_kind".into()); }
                    if !valid_anchor(&args["anchor"]) { return Err("bad_anchor".into()); }
                    let page = args["page"].as_i64().filter(|p| *p >= 1 && args["page"].is_i64()).ok_or("bad_page")?;
                    if text.is_empty() && proposal.is_empty() { return Err("empty".into()); }
                    let id = next_id(d);
                    let mut c = json!({ "id": id, "kind": kind, "status": "open", "page": page, "anchor": args["anchor"] });
                    if kind == "correction" && !proposal.is_empty() {
                        c["proposal"] = json!(proposal);
                    }
                    c["thread"] = if text.is_empty() { json!([]) } else { json!([{ "author": author, "at": now(), "text": text }]) };
                    d["comments"].as_array_mut().unwrap().push(c);
                }
                "reply" => {
                    if text.is_empty() { return Err("empty".into()); }
                    let c = find(d, &args["id"])?;
                    if !c["thread"].is_array() { c["thread"] = json!([]); }
                    c["thread"].as_array_mut().unwrap().push(json!({ "author": author, "at": now(), "text": text }));
                }
                "set_status" => {
                    let status = args["status"].as_str().unwrap_or("");
                    if !STATUSES.contains(&status) { return Err("bad_status".into()); }
                    find(d, &args["id"])?["status"] = json!(status);
                }
                "delete" => {
                    find(d, &args["id"])?;
                    d["comments"].as_array_mut().unwrap().retain(|c| c["id"] != args["id"]);
                }
                _ => return Err("bad_action".into()),
            }
            Ok(())
        })
    };
    match result {
        Ok(data) => json!({ "ok": true, "data": data }),
        Err(code) => json!({ "ok": false, "code": code }),
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn mime_and_pages() {
        assert_eq!(mime_from_path("image", "/a/b.JPG"), Some("image/jpeg"));
        assert_eq!(mime_from_path("audio", "x.unknown"), Some("audio/mpeg"));
        assert_eq!(start_page(&json!(3), Some(9)), (3, false));
        assert_eq!(start_page(&Value::Null, Some(9)), (9, true));
        assert_eq!(start_page(&json!(0), None), (1, false));
        assert_eq!(comments_path("/x/Doc.PDF"), "/x/Doc.comments.json");
    }

    #[test]
    fn comments_round_trip() {
        let dir = std::env::temp_dir().join(format!("eurus-comments-{}", fastrand::u64(..)));
        std::fs::create_dir_all(&dir).unwrap();
        let pdf = dir.join("a.pdf").to_string_lossy().to_string();
        let add = |text: &str| comments_action(&pdf, "add", &json!({ "kind": "comment", "page": 1, "anchor": { "type": "text", "quote": "q" }, "text": text }));
        assert_eq!(add("one")["ok"], true);
        assert_eq!(add("two")["data"]["comments"][1]["id"], "c2");
        assert_eq!(comments_action(&pdf, "delete", &json!({ "id": "c2" }))["ok"], true);
        // ids never come back after a delete
        assert_eq!(add("three")["data"]["comments"][1]["id"], "c3");
        assert_eq!(comments_action(&pdf, "set_status", &json!({ "id": "c1", "status": "nope" }))["code"], "bad_status");
        assert_eq!(comments_action(&pdf, "add", &json!({ "kind": "comment", "page": 1, "anchor": {} , "text": "x"}))["code"], "bad_anchor");
        let _ = std::fs::remove_dir_all(dir);
    }
}
