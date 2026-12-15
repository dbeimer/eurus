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
    json!({ "acpProfileId": null, "modelId": null, "cwd": null, "mcpServerIds": [] })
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
            "mcpServerIds": [],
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

pub fn update_brain_config(patch: &Value) -> Notify {
    let s = read();
    with("brainConfig", merge(&merge(&default_brain(), &s["brainConfig"]), patch), Notify::Changed)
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

pub fn pdf_last_page(path: &str) -> Option<i64> {
    read()["pdfLastPage"][path].as_i64()
}

pub fn save_pdf_last_page(path: &str, page: i64) -> Notify {
    let mut s = read();
    if !s["pdfLastPage"].is_object() {
        s["pdfLastPage"] = json!({});
    }
    s["pdfLastPage"][path] = json!(page);
    put(s, Notify::Quiet)
}

pub fn presentation() -> String {
    read()["presentation"].as_str().unwrap_or("orb").to_string()
}

pub fn set_presentation(mode: &str) -> Notify {
    with("presentation", json!(mode), Notify::Quiet)
}

/// `"agents"` (boxes in one window, the default) or `"floating"` (one window per session).
pub fn sessions_view() -> String {
    read()["sessionsView"].as_str().unwrap_or("agents").to_string()
}

pub fn set_sessions_view(mode: &str) -> Notify {
    with("sessionsView", json!(mode), Notify::Quiet)
}

// ── Profiles ────────────────────────────────────────────────────────────────

fn generate_profile_id(name: &str) -> String {
    let re = regex::Regex::new(r"[^a-z0-9]+").unwrap();
    let base = re.replace_all(&name.to_lowercase(), "-").trim_matches('-').to_string();
    let base = if base.is_empty() { "profile".to_string() } else { base };
    let ms = SystemTime::now().duration_since(SystemTime::UNIX_EPOCH).map(|d| d.as_millis()).unwrap_or(0);
    format!("{base}-{}", radix36(ms))
}

fn radix36(mut n: u128) -> String {
    const D: &[u8] = b"0123456789abcdefghijklmnopqrstuvwxyz";
    if n == 0 {
        return "0".into();
    }
    let mut out = Vec::new();
    while n > 0 {
        out.push(D[(n % 36) as usize]);
        n /= 36;
    }
    out.reverse();
    String::from_utf8(out).unwrap()
}

pub fn create_profile(profile: &Value) -> Result<(String, Notify), String> {
    let mut s = read();
    let id = profile["id"].as_str().map(String::from).unwrap_or_else(|| generate_profile_id(profile["name"].as_str().unwrap_or("profile")));
    let profiles = s["profiles"].as_array_mut().ok_or("bad store")?;
    if profiles.iter().any(|p| p["id"] == id.as_str()) {
        return Err(format!("Profile id \"{id}\" already exists"));
    }
    profiles.push(json!({
        "id": id,
        "name": profile["name"].as_str().unwrap_or("profile"),
        "command": profile["command"].as_str().unwrap_or(""),
        "args": if profile["args"].is_array() { profile["args"].clone() } else { json!([]) },
        "env": if profile["env"].is_object() { profile["env"].clone() } else { json!({}) },
    }));
    Ok((id, put(s, Notify::Changed)))
}

pub fn update_profile(id: &str, patch: &Value) -> Result<Notify, String> {
    let mut s = read();
    let profiles = s["profiles"].as_array_mut().ok_or("bad store")?;
    let p = profiles.iter_mut().find(|p| p["id"] == id).ok_or(format!("Profile \"{id}\" not found"))?;
    let mut next = merge(p, patch);
    next["id"] = json!(id);
    *p = next;
    Ok(put(s, Notify::Changed))
}

pub fn delete_profile(id: &str) -> (bool, Notify) {
    let mut s = read();
    let before = s["profiles"].as_array().map(|a| a.len()).unwrap_or(0);
    let profiles: Vec<Value> = s["profiles"].as_array().cloned().unwrap_or_default().into_iter().filter(|p| p["id"] != id).collect();
    if profiles.len() == before {
        return (false, Notify::Quiet);
    }
    if s["activeProfileId"] == id {
        s["activeProfileId"] = profiles.first().map(|p| p["id"].clone()).unwrap_or(Value::Null);
    }
    if s["brainConfig"]["acpProfileId"] == id {
        s["brainConfig"]["acpProfileId"] = Value::Null;
    }
    s["profiles"] = Value::Array(profiles);
    (true, put(s, Notify::Changed))
}

pub fn set_active_profile(id: &str) -> Result<Notify, String> {
    let s = read();
    if !s["profiles"].as_array().map_or(false, |a| a.iter().any(|p| p["id"] == id)) {
        return Err(format!("Profile \"{id}\" not found"));
    }
    Ok(with("activeProfileId", json!(id), Notify::Changed))
}

// ── MCP servers ─────────────────────────────────────────────────────────────

pub fn set_mcp_server(id: &str, config: Value) -> Result<Notify, String> {
    if id.is_empty() {
        return Err("serverId required".into());
    }
    let mut s = read();
    s["mcpServers"][id] = config;
    Ok(put(s, Notify::Changed))
}

pub fn update_mcp_server(id: &str, patch: &Value) -> Result<Notify, String> {
    let mut s = read();
    let current = s["mcpServers"][id].clone();
    if !current.is_object() {
        return Err(format!("MCP server \"{id}\" not found"));
    }
    s["mcpServers"][id] = merge(&current, patch);
    Ok(put(s, Notify::Changed))
}

fn retarget_brain_mcp(s: &mut Value, f: impl Fn(&str) -> Option<String>) {
    if let Some(ids) = s["brainConfig"]["mcpServerIds"].as_array() {
        let next: Vec<Value> = ids.iter().filter_map(|v| v.as_str()).filter_map(|id| f(id).map(Value::String)).collect();
        s["brainConfig"]["mcpServerIds"] = Value::Array(next);
    }
}

pub fn remove_mcp_server(id: &str) -> (bool, Notify) {
    let mut s = read();
    let Some(servers) = s["mcpServers"].as_object_mut() else { return (false, Notify::Quiet) };
    if servers.remove(id).is_none() {
        return (false, Notify::Quiet);
    }
    retarget_brain_mcp(&mut s, |sid| (sid != id).then(|| sid.to_string()));
    (true, put(s, Notify::Changed))
}

pub fn rename_mcp_server(old: &str, new: &str) -> Result<Notify, String> {
    if old == new {
        return Ok(Notify::Quiet);
    }
    let mut s = read();
    let servers = s["mcpServers"].as_object_mut().ok_or("bad store")?;
    if servers.contains_key(new) {
        return Err(format!("MCP server \"{new}\" already exists"));
    }
    let current = servers.remove(old).ok_or(format!("MCP server \"{old}\" not found"))?;
    servers.insert(new.to_string(), current);
    retarget_brain_mcp(&mut s, |sid| Some(if sid == old { new.to_string() } else { sid.to_string() }));
    Ok(put(s, Notify::Changed))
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

    #[test]
    fn profile_ids_are_slugged() {
        assert!(generate_profile_id("My Agent!").starts_with("my-agent-"));
        assert_eq!(radix36(35), "z");
    }
}
