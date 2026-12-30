use serde_json::{json, Value};
use std::collections::HashSet;
use std::path::{Path, PathBuf};
use std::process::Command;

const FOLDERS: [&str; 5] = [
    "/Applications",
    "~/Applications",
    "/System/Applications",
    "/System/Cryptexes/App/System/Applications",
    "/System/Library/CoreServices/Applications",
];
const FINDER: &str = "/System/Library/CoreServices/Finder.app";
const DEPTH: usize = 2;
const ICON_PX: f64 = 64.0;

pub fn list() -> Value {
    let mut seen = HashSet::new();
    let found = FOLDERS.iter()
        .flat_map(|folder| apps_in(Path::new(&crate::content::expand_home(folder)), DEPTH))
        .chain(Some(PathBuf::from(FINDER)).filter(|p| p.exists()));
    Value::Array(found.map(|path| entry(&path)).filter(|app| seen.insert(app["file"].to_string())).collect())
}

fn apps_in(folder: &Path, depth: usize) -> Vec<PathBuf> {
    let Ok(entries) = std::fs::read_dir(folder) else { return Vec::new() };
    entries.flatten().flat_map(|e| {
        let path = e.path();
        if path.extension().is_some_and(|x| x == "app") {
            vec![path]
        } else if depth > 0 && path.is_dir() {
            apps_in(&path, depth - 1)
        } else {
            Vec::new()
        }
    }).collect()
}

fn entry(path: &Path) -> Value {
    let path = path.to_string_lossy();
    let file = without_extension(&super::basename(&path));
    let name = crate::host::display_name(&path).map_or_else(|| file.clone(), |n| without_extension(&n));
    json!({ "name": name, "file": file, "path": path })
}

fn without_extension(name: &str) -> String {
    name.strip_suffix(".app").unwrap_or(name).to_string()
}

/// Its icon as a data URL, sharp at the size the list draws it.
pub fn icon(path: &str) -> Value {
    use base64::Engine;
    if !Path::new(path).is_absolute() {
        return Value::Null;
    }
    crate::host::file_icon(path, ICON_PX)
        .map_or(Value::Null, |png| json!(format!("data:image/png;base64,{}", base64::engine::general_purpose::STANDARD.encode(png))))
}

pub fn open(path: &str) {
    if Path::new(path).is_absolute() {
        let _ = Command::new("open").arg(path).spawn();
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[cfg(target_os = "macos")]
    #[test]
    fn an_app_has_a_small_icon() {
        let icon = icon(FINDER);
        let url = icon.as_str().unwrap();
        assert!(url.starts_with("data:image/png;base64,") && url.len() < 60_000, "{}", url.len());
        assert_eq!(super::icon("Finder.app"), Value::Null);
    }

    #[test]
    fn finds_apps_in_subfolders_but_not_inside_other_apps() {
        let root = std::env::temp_dir().join(format!("eurus-apps-{}", std::process::id()));
        for dir in ["Safari.app/Contents/Helper.app", "Utilities/Terminal.app", "Notes", "a/b/c/Deep.app"] {
            std::fs::create_dir_all(root.join(dir)).unwrap();
        }
        let mut names: Vec<String> = apps_in(&root, DEPTH).iter().map(|p| entry(p)["file"].as_str().unwrap().to_string()).collect();
        names.sort();
        std::fs::remove_dir_all(&root).unwrap();
        assert_eq!(names, ["Safari", "Terminal"]);
    }
}
