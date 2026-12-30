//! The shortcuts the user chooses, for the bar and to talk: any combination they record.
//! Spotlight's works only while Spotlight does not have it, so it is turned off with their yes and
//! given back when they choose another one.

use super::{windows, State};
use crate::store;
use serde_json::{json, Value};
use std::process::Command;
use tauri::AppHandle;
use tauri_plugin_global_shortcut::{Code, GlobalShortcutExt, Modifiers, Shortcut};

const HOTKEYS: &str = "com.apple.symbolichotkeys";
const ACTIVATE: &str = "/System/Library/PrivateFrameworks/SystemAdministration.framework/Resources/activateSettings";
const SPACE_KEY: i64 = 49;
const SHIFT: i64 = 1 << 17;
const CONTROL: i64 = 1 << 18;
const OPTION: i64 = 1 << 19;
const COMMAND: i64 = 1 << 20;
/// Its two entries, «Show Spotlight search» and «Show Finder search window», as macOS has them.
const SPOTLIGHT: [(&str, i64); 2] = [("64", COMMAND), ("65", OPTION | COMMAND)];

pub struct Chosen {
    /// Its setting, and the one with the Spotlight entry it took.
    pub key: &'static str,
    freed: &'static str,
    run: fn(&AppHandle, &mut State),
}
pub const BAR: Chosen = Chosen { key: "barShortcut", freed: "spotlightFreed", run: windows::call_bar };
pub const VOICE: Chosen = Chosen { key: "voiceShortcut", freed: "spotlightFreedByVoice", run: windows::talk };

pub fn bind_all(app: &AppHandle) {
    bind(app, &BAR);
    bind(app, &VOICE);
}

fn bind(app: &AppHandle, chosen: &Chosen) {
    let accel = store::text(chosen.key);
    if !accel.is_empty() {
        super::bind_shortcut(app, &accel, chosen.run);
    }
}

/// `{}`, or `error`: `spotlight` (ask, then `free`), `taken`, `denied` or `invalid`.
pub fn set(app: &AppHandle, key: &str, accel: &str, free: bool) -> Value {
    let Some(chosen) = [BAR, VOICE].into_iter().find(|c| c.key == key) else { return json!({ "error": "invalid" }) };
    if !accel.is_empty() && accel.parse::<Shortcut>().is_err() {
        return json!({ "error": "invalid" });
    }
    let hotkeys = if super::IS_MAC { hotkeys() } else { Value::Null };
    let taken = if super::IS_MAC { spotlight_entry(&hotkeys, accel) } else { None };
    if taken.is_some() && !free {
        return json!({ "error": "spotlight" });
    }
    if taken.is_some_and(|id| !give_spotlight(&hotkeys, id, false)) {
        return json!({ "error": "denied" });
    }
    let (before, freed) = (store::text(chosen.key), store::text(chosen.freed));
    if !before.is_empty() {
        let _ = app.global_shortcut().unregister(before.as_str());
    }
    if !accel.is_empty() && !super::bind_shortcut(app, accel, chosen.run) {
        bind(app, &chosen);
        if let Some(id) = taken {
            give_spotlight(&hotkeys, id, true);
        }
        return json!({ "error": "taken" });
    }
    let still = !freed.is_empty() && spotlight_mask(accel).is_some_and(|mask| mask == mask_of(&hotkeys, &freed));
    if !freed.is_empty() && !still && taken != Some(freed.as_str()) {
        give_spotlight(&hotkeys, &freed, true);
    }
    let freed = taken.map(String::from).unwrap_or(if still { freed } else { String::new() });
    super::store_changed(app, store::save_settings(&json!({ chosen.key: accel, chosen.freed: freed })));
    if let Ok(menu) = super::menu::build(app) {
        let _ = app.set_menu(menu);
    }
    super::broadcast(app, "settings:changed", vec![store::read()]);
    json!({})
}

fn hotkeys() -> Value {
    let read = format!("defaults export {HOTKEYS} - | plutil -extract AppleSymbolicHotKeys json -o - -");
    Command::new("sh").args(["-c", &read]).output().ok()
        .and_then(|out| serde_json::from_slice(&out.stdout).ok()).unwrap_or(Value::Null)
}

/// The modifiers of a combination with Space, the only key Spotlight's come with.
fn spotlight_mask(accel: &str) -> Option<i64> {
    let shortcut = accel.parse::<Shortcut>().ok().filter(|s| s.key == Code::Space)?;
    let masks = [(Modifiers::SHIFT, SHIFT), (Modifiers::CONTROL, CONTROL), (Modifiers::ALT, OPTION), (Modifiers::SUPER, COMMAND)];
    Some(masks.iter().filter(|(m, _)| shortcut.mods.contains(*m)).map(|(_, bit)| bit).sum())
}

/// What the entry is set to; -1 when it is another key.
fn mask_of(hotkeys: &Value, id: &str) -> i64 {
    match hotkeys[id]["value"]["parameters"].as_array() {
        Some(p) if p.len() == 3 && p[1] == SPACE_KEY => p[2].as_i64().unwrap_or(-1) & (SHIFT | CONTROL | OPTION | COMMAND),
        Some(_) => -1,
        None => SPOTLIGHT.iter().find(|(known, _)| *known == id).map_or(-1, |(_, mask)| *mask),
    }
}

fn spotlight_entry(hotkeys: &Value, accel: &str) -> Option<&'static str> {
    let mask = spotlight_mask(accel)?;
    SPOTLIGHT.iter().map(|(id, _)| *id)
        .find(|id| hotkeys[id]["enabled"] != false && hotkeys[id]["enabled"] != 0 && mask_of(hotkeys, id) == mask)
}

fn entry_plist(hotkeys: &Value, id: &str, on: bool) -> String {
    let mask = mask_of(hotkeys, id);
    let known = hotkeys[id]["value"]["parameters"].as_array()
        .and_then(|p| p.iter().map(Value::as_i64).collect::<Option<Vec<_>>>());
    let numbers: String = known.unwrap_or_else(|| vec![65535, SPACE_KEY, mask]).iter().map(|n| format!("<integer>{n}</integer>")).collect();
    format!("<dict><key>enabled</key><{on}/><key>value</key><dict><key>parameters</key><array>{numbers}</array><key>type</key><string>standard</string></dict></dict>")
}

/// As its checkbox in System Settings → Keyboard → Keyboard Shortcuts → Spotlight.
fn give_spotlight(hotkeys: &Value, id: &str, on: bool) -> bool {
    let run = |program: &str, args: &[&str]| Command::new(program).args(args).status().is_ok_and(|s| s.success());
    run("defaults", &["write", HOTKEYS, "AppleSymbolicHotKeys", "-dict-add", id, &entry_plist(hotkeys, id, on)])
        && run(ACTIVATE, &["-u"])
}

#[cfg(test)]
mod tests {
    use super::*;

    fn entry(on: bool, key: i64, mask: i64) -> Value {
        json!({ "enabled": on, "value": { "type": "standard", "parameters": [65535, key, mask] } })
    }

    #[test]
    fn only_a_combination_spotlight_has_now_is_its_own() {
        let mac = json!({ "64": entry(true, 49, COMMAND), "65": entry(true, 49, COMMAND | OPTION) });
        assert_eq!(spotlight_entry(&mac, "CommandOrControl+Space"), Some("64"));
        assert_eq!(spotlight_entry(&mac, "Alt+Command+Space"), Some("65"));
        for other in ["Alt+Space", "Command+Shift+KeyS", ""] {
            assert_eq!(spotlight_entry(&mac, other), None, "{other}");
        }
        assert_eq!(spotlight_entry(&json!({ "64": entry(false, 49, COMMAND) }), "Command+Space"), None);
        assert_eq!(spotlight_entry(&json!({ "64": entry(true, 1, COMMAND) }), "Command+Space"), None); // changed by the user
        assert_eq!(spotlight_entry(&Value::Null, "Command+Space"), Some("64")); // never touched: the default
    }

    #[test]
    fn turning_it_off_keeps_its_keys() {
        let off = entry_plist(&json!({ "64": entry(true, 49, COMMAND) }), "64", false);
        assert!(off.contains("<false/>") && off.contains("<integer>65535</integer><integer>49</integer><integer>1048576</integer>"));
        assert_eq!(off.replace("<false/>", "<true/>"), entry_plist(&Value::Null, "64", true));
    }
}
