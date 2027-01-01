//! Settings persisted in `acp-settings.json`: profiles, MCP servers, LiveKit keys and window
//! positions. The document stays a JSON value: keys this code does not know survive every write.

use serde_json::{json, Map, Value};
use std::path::PathBuf;
use std::time::SystemTime;

pub fn store_path() -> PathBuf {
    let home = std::env::var("HOME").unwrap_or_default();
    #[cfg(target_os = "macos")]
    let base = PathBuf::from(&home).join("Library").join("Application Support");
    #[cfg(target_os = "windows")]
    let base = PathBuf::from(std::env::var("APPDATA").unwrap_or_else(|_| format!("{home}/AppData/Roaming")));
    #[cfg(all(not(target_os = "macos"), not(target_os = "windows")))]
    let base = std::env::var("XDG_CONFIG_HOME").map(PathBuf::from).unwrap_or_else(|_| PathBuf::from(&home).join(".config"));
    base.join("eurus").join("acp-settings.json")
}

fn default_profile() -> Value {
    json!({ "id": "default", "name": "opencode", "command": "opencode", "args": ["acp"], "env": {} })
}

fn default_brain() -> Value {
    json!({ "acpProfileId": null, "modelId": null, "cwd": null })
}

fn default_appearance() -> Value {
    json!({ "backgroundIntensity": 0.35, "noiseIntensity": 0.25, "vibrancy": "under-window" })
}

fn defaults() -> Value {
    json!({
        "profiles": [default_profile()],
        "activeProfileId": "default",
        // No built-in server: voice is optional, set up in Settings → LiveKit.
        "livekit": { "serverUrl": "", "apiKey": "", "apiSecret": "", "agentName": "", "voiceAgents": [], "localServer": false },
        "mcpServers": {},
        "windowPositions": {},
        "pinnedWindows": { "input": false },
        "brainConfig": default_brain(),
        "appearance": default_appearance(),
        "presentation": "orb",
        "barShortcut": "Alt+Space",
        "voiceShortcut": "Alt+Shift+Space",
        "worktrees": [],
    })
}

/// `{...a, ...b}` for objects (shallow).
fn merge(a: &Value, b: &Value) -> Value {
    let mut out = a.as_object().cloned().unwrap_or_default();
    if let Some(b) = b.as_object() {
        for (k, v) in b {
            out.insert(k.clone(), v.clone());
        }
    }
    Value::Object(out)
}

fn migrate_brain(stored: &mut Map<String, Value>) {
    if stored.contains_key("brainConfig") {
        return;
    }
    let brain = match stored.get("defaultAssistantAcp") {
        Some(legacy) if legacy.is_object() => json!({
            "acpProfileId": legacy.get("profileId").cloned().unwrap_or(Value::Null),
            "modelId": legacy.get("modelId").cloned().unwrap_or(Value::Null),
            "cwd": legacy.get("cwd").cloned().unwrap_or(Value::Null),
        }),
        _ => default_brain(),
    };
    stored.insert("brainConfig".into(), brain);
    stored.remove("defaultAssistantAcp");
}

pub fn read() -> Value {
    let d = defaults();
    let Ok(raw) = std::fs::read_to_string(store_path()) else { return d };
    let Ok(Value::Object(mut stored)) = serde_json::from_str::<Value>(&raw) else { return d };
    migrate_brain(&mut stored);
    let stored = Value::Object(stored);
    let mut out = merge(&d, &stored);
    let o = out.as_object_mut().unwrap();
    o.insert("livekit".into(), merge(&d["livekit"], &stored["livekit"]));
    o.insert("mcpServers".into(), if stored["mcpServers"].is_object() { stored["mcpServers"].clone() } else { json!({}) });
    o.insert("brainConfig".into(), merge(&default_brain(), &stored["brainConfig"]));
    o.insert("appearance".into(), merge(&default_appearance(), &stored["appearance"]));
    o.insert("pinnedWindows".into(), merge(&d["pinnedWindows"], &stored["pinnedWindows"]));
    out
}

pub fn mtime() -> Option<SystemTime> {
    std::fs::metadata(store_path()).and_then(|m| m.modified()).ok()
}

fn write(data: &Value) {
    let path = store_path();
    if let Some(dir) = path.parent() {
        let _ = std::fs::create_dir_all(dir);
    }
    if let Ok(text) = serde_json::to_string_pretty(data) {
        let _ = std::fs::write(&path, text);
    }
}

/// What a write means for listeners: `Changed` re-broadcasts `config:changed`, `Quiet` is UI
/// metadata (positions, pinning, PDF pages) that would only spam them.
#[derive(PartialEq, Eq, Debug)]
pub enum Notify {
    Changed,
    Quiet,
}

/// Writes and returns whether listeners must hear about it.
fn put(data: Value, notify: Notify) -> Notify {
    write(&data);
    notify
}

fn with(key: &str, value: Value, notify: Notify) -> Notify {
    let mut s = read();
    s[key] = value;
    put(s, notify)
}

pub fn save_settings(patch: &Value) -> Notify {
    put(merge(&read(), patch), Notify::Changed)
}

pub fn profile_by_id(id: &str) -> Option<Value> {
    if id.is_empty() {
        return None;
    }
    read()["profiles"].as_array()?.iter().find(|p| p["id"] == id).cloned()
}

pub fn brain_config() -> Value {
    let b = read()["brainConfig"].clone();
    if b.is_object() { b } else { default_brain() }
}

pub fn set_brain_config(value: &Value) -> Notify {
    with("brainConfig", merge(&default_brain(), value), Notify::Changed)
}

pub fn window_position(key: &str) -> Option<Value> {
    let v = read()["windowPositions"][key].clone();
    if v.is_object() { Some(v) } else { None }
}

pub fn save_window_position(key: &str, bounds: Value) -> Notify {
    let mut s = read();
    if !s["windowPositions"].is_object() {
        s["windowPositions"] = json!({});
    }
    s["windowPositions"][key] = bounds;
    put(s, Notify::Quiet)
}

pub fn save_input_pinned(pinned: bool) -> Notify {
    let mut s = read();
    s["pinnedWindows"]["input"] = json!(pinned);
    put(s, Notify::Quiet)
}

pub fn presentation() -> String {
    read()["presentation"].as_str().unwrap_or("orb").to_string()
}

/// A setting that is a text; empty without one.
pub fn text(key: &str) -> String {
    read()[key].as_str().unwrap_or("").to_string()
}

pub fn set_presentation(mode: &str) -> Notify {
    with("presentation", json!(mode), Notify::Quiet)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn merge_keeps_unknown_and_overrides() {
        let m = merge(&json!({ "a": 1, "b": 2 }), &json!({ "b": 3, "c": 4 }));
        assert_eq!(m, json!({ "a": 1, "b": 3, "c": 4 }));
    }

    #[test]
    fn legacy_brain_is_migrated() {
        let mut stored = json!({ "defaultAssistantAcp": { "profileId": "p1", "cwd": "~/x" } }).as_object().cloned().unwrap();
        migrate_brain(&mut stored);
        assert_eq!(stored["brainConfig"]["acpProfileId"], "p1");
        assert!(!stored.contains_key("defaultAssistantAcp"));
    }

}
