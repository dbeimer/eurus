//! File-backed content: MIME lookup, base64 and attachments.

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

/// `~/x` → `$HOME/x` (the `@` menu of Eurus' box starts at home).
pub fn expand_home(path: &str) -> String {
    match (path.strip_prefix('~'), std::env::var("HOME")) {
        (Some(rest), Ok(home)) if rest.is_empty() || rest.starts_with('/') => format!("{home}{rest}"),
        _ => path.to_string(),
    }
}

/// An audio file as a data URL, for a card to play where it is. Null for anything else.
pub async fn audio_url(path: &str) -> Value {
    let path = expand_home(path);
    let ext = Path::new(&path).extension().and_then(|e| e.to_str()).unwrap_or("").to_lowercase();
    let audio = ["mp3", "wav", "m4a", "aac", "ogg", "oga", "opus", "flac", "aif", "aiff"].contains(&ext.as_str());
    let fits = tokio::fs::metadata(&path).await.is_ok_and(|m| m.is_file() && m.len() <= MEDIA_MAX_BYTES);
    if !audio || !fits {
        return Value::Null;
    }
    match (tokio::fs::read(&path).await, mime_from_path("audio", &path)) {
        (Ok(buf), Some(mime)) => json!(format!("data:{mime};base64,{}", b64(&buf))),
        _ => Value::Null,
    }
}

/// Dropped or picked files as attachments: `{name, path}`, plus `{data, mimeType}` (base64)
/// for images. Missing paths are left out, and folders too unless written with a final `/`
/// (only the `@` menu does, to attach a whole folder; drops and the picker never do).
pub async fn attachments(paths: Vec<String>) -> Value {
    let mut out = vec![];
    for path in paths {
        let path = expand_home(&path);
        let Ok(meta) = tokio::fs::metadata(&path).await else { continue };
        if !meta.is_file() && !(meta.is_dir() && path.ends_with('/')) {
            continue;
        }
        let p = Path::new(&path);
        let name = p.file_name().map(|n| n.to_string_lossy().to_string()).unwrap_or_else(|| path.clone());
        let mut item = json!({ "name": name, "path": path });
        let ext = p.extension().and_then(|e| e.to_str()).unwrap_or("").to_lowercase();
        if meta.is_file() && ATTACH_IMAGES.contains(&ext.as_str()) && meta.len() <= ATTACH_IMAGE_MAX {
            if let Ok(buf) = tokio::fs::read(&path).await {
                item["data"] = json!(b64(&buf));
                item["mimeType"] = json!(mime_from_path("image", &path));
            }
        }
        out.push(item);
    }
    Value::Array(out)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn mime() {
        assert_eq!(mime_from_path("image", "/a/b.JPG"), Some("image/jpeg"));
        assert_eq!(mime_from_path("audio", "x.unknown"), Some("audio/mpeg"));
    }
}
