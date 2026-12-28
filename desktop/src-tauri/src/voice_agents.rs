//! Ajustes → MCP → «Voz de Eurus en otros agentes»: puts Eurus' MCP server (its ears and voice) in
//! each agent's own user configuration and takes it out, with the agent's CLI. Only Claude
//! Code's hook, which has no command, is written here (docs/external-voice.md).

use serde_json::{json, Value};
use std::path::{Path, PathBuf};
use std::time::Duration;

const NAME: &str = "eurus"; // of the MCP server in every agent
/// With the seconds Claude Code waits for it; meanwhile its permission question is on screen too.
const HOOK_EVENTS: [(&str, u32); 3] = [("PreToolUse", 3), ("PostToolUseFailure", 3), ("PermissionRequest", 600)];
const OLD_EVENT: &str = "MessageDisplay"; // the first version's, only to take it out
/// Nothing starts unless an agent has the voice; it never fails, Claude Code waits for it.
const HOOK: &str = "f=~/.eurus/voice-hook; [ -f $f ] && \"$(head -1 $f)\" --eurus-voice-hook || true";
const HOOK_FLAG: &str = "--eurus-voice-hook";

struct Agent {
    id: &'static str,
    name: &'static str,
    add: &'static [&'static str],
    remove: &'static [&'static str],
}

/// `add` ends where the server's command goes. The id is the CLI's name.
const AGENTS: [Agent; 3] = [
    Agent { id: "claude", name: "Claude Code",
        add: &["mcp", "add", "--scope", "user", NAME, "--", "{exe}", "--eurus-mcp"], remove: &["mcp", "remove", "--scope", "user", NAME] },
    Agent { id: "codex", name: "Codex",
        add: &["mcp", "add", NAME, "--", "{exe}", "--eurus-mcp"], remove: &["mcp", "remove", NAME] },
    Agent { id: "gemini", name: "Gemini CLI",
        add: &["mcp", "add", "--scope", "user", NAME, "{exe}", "--", "--eurus-mcp"], remove: &["mcp", "remove", "--scope", "user", NAME] },
];

fn home() -> PathBuf {
    PathBuf::from(crate::app::home())
}

fn claude_dir() -> Option<PathBuf> {
    std::env::var_os("CLAUDE_CONFIG_DIR").map(PathBuf::from)
}

fn claude_settings() -> PathBuf {
    claude_dir().unwrap_or_else(|| home().join(".claude")).join("settings.json")
}

fn exe() -> Result<String, String> {
    std::env::current_exe().map(|p| p.to_string_lossy().to_string()).map_err(|e| e.to_string())
}

fn has_cli(bin: &str) -> bool {
    std::env::var_os("PATH").is_some_and(|p| std::env::split_paths(&p).any(|d| d.join(bin).is_file()))
}

async fn cli(bin: &str, args: &[&str]) -> Result<String, String> {
    let run = tokio::process::Command::new(bin).args(args).current_dir(home())
        .stdin(std::process::Stdio::null()).kill_on_drop(true).output();
    let out = tokio::time::timeout(Duration::from_secs(30), run).await
        .map_err(|_| format!("{bin} no respondió"))?.map_err(|e| e.to_string())?;
    if out.status.success() {
        return Ok(String::from_utf8_lossy(&out.stdout).into_owned());
    }
    let err = String::from_utf8_lossy(&out.stderr).trim().to_string();
    Err(if err.is_empty() { format!("{bin} falló") } else { err })
}

/// A JSON file; `{}` when there is none, an error when it cannot be read as one.
fn read_json(path: &Path) -> Result<Value, String> {
    match std::fs::read_to_string(path) {
        Ok(raw) if raw.trim().is_empty() => Ok(json!({})),
        Ok(raw) => serde_json::from_str(&raw).map_err(|e| format!("{}: {e}", path.display())),
        Err(e) if e.kind() == std::io::ErrorKind::NotFound => Ok(json!({})),
        Err(e) => Err(format!("{}: {e}", path.display())),
    }
}

/// The executable the agent's `eurus` server starts, if it has one.
async fn configured(agent: &Agent) -> Option<String> {
    let entry = match agent.id {
        "claude" => read_json(&claude_dir().unwrap_or_else(home).join(".claude.json")).ok()?["mcpServers"][NAME].take(),
        "gemini" => read_json(&home().join(".gemini").join("settings.json")).ok()?["mcpServers"][NAME].take(),
        _ => serde_json::from_str::<Value>(&cli(agent.id, &["mcp", "get", NAME, "--json"]).await.ok()?).ok()?["transport"].take(),
    };
    entry.is_object().then(|| entry["command"].as_str().unwrap_or("").to_string())
}

fn is_ours(hook: &Value) -> bool {
    hook["command"].as_str().is_some_and(|c| c.contains(HOOK_FLAG))
}

fn hooks_in<'a>(settings: &'a Value, event: &str) -> impl Iterator<Item = &'a Value> {
    settings["hooks"][event].as_array().into_iter().flatten().flat_map(|g| g["hooks"].as_array().into_iter().flatten())
}

/// Our hook, as it is now, in its events and in no other.
fn has_hook(settings: &Value) -> bool {
    HOOK_EVENTS.iter().all(|(e, _)| hooks_in(settings, e).any(|h| h["command"] == HOOK))
        && !hooks_in(settings, OLD_EVENT).any(is_ours)
}

/// `settings` with or without our hook; everything else stays as it was.
fn with_hook(mut settings: Value, on: bool) -> Result<Value, String> {
    let root = settings.as_object_mut().ok_or("settings.json no es un objeto")?;
    if !on && !root.contains_key("hooks") {
        return Ok(settings);
    }
    let hooks = root.entry("hooks").or_insert_with(|| json!({})).as_object_mut().ok_or("hooks no es un objeto")?;
    for (event, timeout) in HOOK_EVENTS.into_iter().chain([(OLD_EVENT, 0)]) {
        let mut groups = match hooks.get(event) {
            None => vec![],
            Some(v) => v.as_array().cloned().ok_or(format!("{event} no es una lista"))?,
        };
        groups.retain_mut(|g| match g["hooks"].as_array_mut() {
            Some(list) if list.iter().any(is_ours) => {
                list.retain(|h| !is_ours(h));
                !list.is_empty()
            }
            _ => true,
        });
        if on && event != OLD_EVENT {
            groups.push(json!({ "hooks": [{ "type": "command", "timeout": timeout, "command": HOOK }] }));
        }
        if groups.is_empty() {
            hooks.shift_remove(event);
        } else {
            hooks.insert(event.into(), json!(groups));
        }
    }
    if hooks.is_empty() {
        root.shift_remove("hooks");
    }
    Ok(settings)
}

fn set_hook(path: &Path, on: bool) -> Result<(), String> {
    let old = read_json(path)?;
    let new = with_hook(old.clone(), on)?;
    if new == old {
        return Ok(());
    }
    // A settings.json linked from a dotfiles repo keeps its link: write where it points.
    let path = std::fs::canonicalize(path).unwrap_or_else(|_| path.to_path_buf());
    if let Some(dir) = path.parent() {
        std::fs::create_dir_all(dir).map_err(|e| e.to_string())?;
    }
    let tmp = path.with_extension("json.eurus-tmp");
    let text = serde_json::to_string_pretty(&new).map_err(|e| e.to_string())? + "\n";
    std::fs::write(&tmp, text).map_err(|e| e.to_string())?;
    if let Ok(meta) = std::fs::metadata(&path) {
        let _ = std::fs::set_permissions(&tmp, meta.permissions());
    }
    std::fs::rename(&tmp, &path).map_err(|e| e.to_string())
}

/// `absent`, `installed` or `outdated` (another copy of Eurus, or without its hook).
fn state(configured: Option<&str>, exe: &str, hook_ok: bool) -> &'static str {
    match configured {
        None => "absent",
        Some(c) if c == exe && hook_ok => "installed",
        Some(_) => "outdated",
    }
}

/// `{ command, agents: [{ id, name, available, state }] }`; `command` is what to paste
/// in any other agent.
pub async fn list() -> Result<Value, String> {
    let exe = exe()?;
    let mut agents = vec![];
    for agent in &AGENTS {
        let available = has_cli(agent.id);
        let found = if available { configured(agent).await } else { None };
        let hook_ok = agent.id != "claude" || read_json(&claude_settings()).is_ok_and(|s| has_hook(&s));
        agents.push(json!({ "id": agent.id, "name": agent.name, "available": available,
            "state": state(found.as_deref(), &exe, hook_ok) }));
    }
    let other = json!({ "mcpServers": { NAME: { "command": exe, "args": ["--eurus-mcp"] } } });
    Ok(json!({ "command": serde_json::to_string_pretty(&other).unwrap_or_default(), "agents": agents }))
}

/// Installs, updates or reinstalls (`on`), or removes. The agent takes it on its next session.
pub async fn set(id: &str, on: bool) -> Result<Value, String> {
    let agent = AGENTS.iter().find(|a| a.id == id).ok_or("Agente desconocido")?;
    if agent.id == "claude" {
        set_hook(&claude_settings(), on)?; // first: an unreadable file stops here, nothing changed
    }
    if configured(agent).await.is_some() {
        cli(agent.id, agent.remove).await?;
    }
    if on {
        let exe = exe()?;
        let args: Vec<&str> = agent.add.iter().map(|a| if *a == "{exe}" { exe.as_str() } else { *a }).collect();
        cli(agent.id, &args).await?;
    }
    list().await
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn the_hook_comes_and_goes_without_touching_the_rest() {
        let user = json!({ "model": "opus", "hooks": {
            "Stop": [{ "hooks": [{ "type": "command", "command": "say hi" }] }],
            "PreToolUse": [{ "matcher": "", "hooks": [{ "type": "command", "command": "log" }] }],
        } });
        let on = with_hook(user.clone(), true).unwrap();
        assert!(has_hook(&on) && !has_hook(&user));
        assert_eq!(with_hook(on.clone(), true).unwrap(), on); // twice is once
        assert_eq!(with_hook(on.clone(), false).unwrap(), user);
        assert_eq!(with_hook(json!({ "a": 1 }), false).unwrap(), json!({ "a": 1 }));
        assert_eq!(with_hook(with_hook(json!({}), true).unwrap(), false).unwrap(), json!({}));
        // The first version's, in another event, goes away.
        let mut old = on.clone();
        old["hooks"][OLD_EVENT] = json!([{ "hooks": [{ "command": "x --eurus-voice-hook || true" }] }]);
        assert!(!has_hook(&old));
        assert_eq!(with_hook(old, true).unwrap(), on);
        assert!(with_hook(json!([]), true).is_err());
    }

    #[test]
    fn a_broken_settings_file_is_left_alone() {
        let path = std::env::temp_dir().join(format!("eurus-voice-{}.json", std::process::id()));
        std::fs::write(&path, "{ broken").unwrap();
        assert!(set_hook(&path, true).is_err());
        assert_eq!(std::fs::read_to_string(&path).unwrap(), "{ broken");
        let _ = std::fs::remove_file(path);
    }

    #[test]
    fn state_tells_another_copy_from_this_one() {
        assert_eq!(state(None, "/a", true), "absent");
        assert_eq!(state(Some("/a"), "/a", true), "installed");
        assert_eq!(state(Some("/b"), "/a", true), "outdated");
        assert_eq!(state(Some("/a"), "/a", false), "outdated");
    }
}
