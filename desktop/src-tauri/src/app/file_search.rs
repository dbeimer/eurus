//! `@` in the text boxes: fuzzy search over a folder's files and folders, like code editors.
//! The list comes from `git ls-files` (respects .gitignore), or a walk that also respects it when
//! the folder is not a repo; it is kept a few seconds per folder so each keystroke only matches.
//! Matching is Helix's (`nucleo-matcher`).

use nucleo_matcher::pattern::{CaseMatching, Normalization, Pattern};
use nucleo_matcher::{Config, Matcher, Utf32Str};
use serde_json::{json, Value};
use std::collections::{BTreeSet, HashMap};
use std::path::Path;
use std::process::Command;
use std::sync::{Arc, Mutex};
use std::time::{Duration, Instant};

const FRESH: Duration = Duration::from_secs(20);
/// A folder that is not a repo (home, for Eurus) is walked this far at most.
const WALK_MAX: usize = 30_000;
const WALK_DEPTH: usize = 6;
const SKIP: &[&str] = &["Library", "node_modules", "target", "dist", "build", ".git"];
const LIMIT: usize = 30;

type Index = Arc<Vec<String>>; // relative paths; folders end with `/`
static CACHE: Mutex<Option<HashMap<String, (Instant, Index)>>> = Mutex::new(None);
/// One build at a time: keystrokes that arrive while it runs wait and take its result.
/// ponytail: one lock for every folder; per-folder locks if two big folders ever race.
static BUILDING: Mutex<()> = Mutex::new(());

fn cached(root: &str) -> Option<Index> {
    let mut cache = CACHE.lock().unwrap();
    let map = cache.get_or_insert_with(HashMap::new);
    map.retain(|_, (at, _)| at.elapsed() < FRESH); // stale folders go, the map stays small
    map.get(root).map(|(_, list)| list.clone())
}

fn index(root: &str) -> Index {
    if let Some(list) = cached(root) {
        return list;
    }
    let _building = BUILDING.lock().unwrap();
    if let Some(list) = cached(root) {
        return list; // built while this one waited
    }
    let list = Arc::new(git_files(root).unwrap_or_else(|| walk(root)));
    CACHE.lock().unwrap().get_or_insert_with(HashMap::new).insert(root.to_string(), (Instant::now(), list.clone()));
    list
}

fn git_files(root: &str) -> Option<Vec<String>> {
    let out = Command::new("git").args(["-C", root, "ls-files", "-co", "--exclude-standard", "-z"]).output().ok()?;
    if !out.status.success() {
        return None;
    }
    let files: Vec<String> = out.stdout.split(|b| *b == 0).filter(|p| !p.is_empty())
        .map(|p| String::from_utf8_lossy(p).into_owned()).collect();
    // Folders are the files' parents.
    let mut dirs = BTreeSet::new();
    for f in &files {
        let mut p = Path::new(f).parent();
        while let Some(d) = p.filter(|d| !d.as_os_str().is_empty()) {
            if !dirs.insert(format!("{}/", d.display())) {
                break;
            }
            p = d.parent();
        }
    }
    Some(dirs.into_iter().chain(files).collect())
}

fn walk(root: &str) -> Vec<String> {
    let base = Path::new(root);
    ignore::WalkBuilder::new(root).max_depth(Some(WALK_DEPTH))
        .filter_entry(|e| !SKIP.contains(&e.file_name().to_string_lossy().as_ref()))
        .build().flatten().skip(1).take(WALK_MAX)
        .filter_map(|e| {
            let rel = e.path().strip_prefix(base).ok()?.display().to_string();
            Some(if e.file_type().is_some_and(|t| t.is_dir()) { format!("{rel}/") } else { rel })
        })
        .collect()
}

/// The best `LIMIT` paths for `query`, each with the matched character positions.
fn rank(paths: &[String], query: &str) -> Vec<Value> {
    let mut matcher = Matcher::new(Config::DEFAULT.match_paths());
    let pattern = Pattern::parse(query, CaseMatching::Smart, Normalization::Smart);
    let mut hits = pattern.match_list(paths.iter(), &mut matcher);
    // Same score: the shorter path first (`src/x` before `src/a/b/x`).
    hits.sort_by(|a, b| b.1.cmp(&a.1).then(a.0.len().cmp(&b.0.len())));
    let (mut buf, mut idx) = (Vec::new(), Vec::new());
    hits.into_iter().take(LIMIT).map(|(path, _)| {
        idx.clear();
        pattern.indices(Utf32Str::new(path, &mut buf), &mut matcher, &mut idx);
        idx.sort_unstable();
        idx.dedup();
        json!({ "path": path, "dir": path.ends_with('/'), "marks": idx })
    }).collect()
}

pub fn search(root: &str, query: &str) -> Value {
    Value::Array(rank(&index(root), query))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn ranks_fuzzy_paths() {
        let paths: Vec<String> = ["README.md", "src/", "src/components/", "src/components/Foo.tsx", "src/compose.ts", "docs/component-notes.md"]
            .map(String::from).to_vec();
        let hits = rank(&paths, "comfoo");
        assert_eq!(hits[0]["path"], "src/components/Foo.tsx");
        let hits = rank(&paths, "compose");
        assert_eq!(hits[0]["path"], "src/compose.ts");
        assert_eq!(hits[0]["marks"].as_array().unwrap().len(), 7);
        assert!(rank(&paths, "zzz").is_empty());
    }
}
