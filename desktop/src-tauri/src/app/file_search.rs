//! `@` in the text boxes: fuzzy search over a folder's files and folders, like code editors.
//! The list comes from `git ls-files` (respects .gitignore), or a walk that also respects it when
//! the folder is not a repo; it is kept a few seconds per folder so each keystroke only matches.
//! Matching is Helix's (`nucleo-matcher`).

use nucleo_matcher::pattern::{CaseMatching, Normalization, Pattern};
use nucleo_matcher::{Config, Matcher, Utf32Str};
use serde_json::{json, Value};
use std::collections::{BTreeSet, HashMap, HashSet};
use std::io::{BufRead, BufReader};
use std::path::Path;
use std::process::{Command, Stdio};
use std::sync::{Arc, Mutex};
use std::time::{Duration, Instant};

const FRESH: Duration = Duration::from_secs(20);
/// A folder that is not a repo (home, for Eurus) is walked this far at most.
const WALK_MAX: usize = 30_000;
const WALK_DEPTH: usize = 6;
const SKIP: &[&str] = &["Library", "node_modules", "target", "dist", "build", ".git"];
const LIMIT: usize = 30;
const SPOTLIGHT_MAX: usize = 2_000;
const SPOTLIGHT_MIN_CHARS: usize = 3;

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
    let index = index(root);
    if !super::IS_MAC || root != super::home() {
        return Value::Array(rank(&index, query));
    }
    let mut paths = spotlight(root, query);
    let found: HashSet<String> = paths.iter().cloned().collect();
    paths.extend(index.iter().filter(|p| !found.contains(*p)).cloned());
    Value::Array(rank(&paths, query))
}

fn spotlight(root: &str, query: &str) -> Vec<String> {
    let Some(filter) = spotlight_filter(query) else { return Vec::new() };
    let Ok(mut child) = Command::new("mdfind").args(["-onlyin", root, &filter])
        .stdout(Stdio::piped()).stderr(Stdio::null()).spawn() else { return Vec::new() };
    let paths = child.stdout.take().map_or_else(Vec::new, |out| {
        BufReader::new(out).lines().map_while(Result::ok).filter_map(|p| listed(root, &p)).take(SPOTLIGHT_MAX).collect()
    });
    let _ = child.kill();
    let _ = child.wait();
    paths
}

fn spotlight_filter(query: &str) -> Option<String> {
    let words: Vec<String> = query.split_whitespace()
        .map(|w| w.replace(['"', '\\', '*'], "")).filter(|w| !w.is_empty()).collect();
    let chars: usize = words.iter().map(|w| w.chars().count()).sum();
    (chars >= SPOTLIGHT_MIN_CHARS).then(|| {
        words.iter().map(|w| format!("kMDItemFSName == \"*{w}*\"cd")).collect::<Vec<_>>().join(" && ")
    })
}

fn listed(root: &str, path: &str) -> Option<String> {
    let relative = Path::new(path).strip_prefix(root).ok()?;
    let skipped = relative.iter().map(|part| part.to_string_lossy())
        .any(|part| part.starts_with('.') || part.ends_with(".app") || SKIP.contains(&part.as_ref()));
    let relative = relative.to_string_lossy();
    (!skipped && !relative.is_empty())
        .then(|| if Path::new(path).is_dir() { format!("{relative}/") } else { relative.into_owned() })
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

    #[test]
    fn spotlight_filter_asks_for_every_word_and_drops_its_own_syntax() {
        assert_eq!(spotlight_filter("fac dic\"*").unwrap(), "kMDItemFSName == \"*fac*\"cd && kMDItemFSName == \"*dic*\"cd");
        assert!(spotlight_filter("ab").is_none());
        assert!(spotlight_filter(" \"\" ").is_none());
    }

    #[test]
    fn spotlight_results_follow_the_same_skips_as_the_walk() {
        assert_eq!(listed("/u/me", "/u/me/Documents/a b.pdf").unwrap(), "Documents/a b.pdf");
        for skipped in ["/u/me", "/u/me/Library/x", "/u/me/p/node_modules/a.js", "/u/me/.zsh/a", "/u/me/Applications/X.app", "/other/a"] {
            assert!(listed("/u/me", skipped).is_none(), "{skipped}");
        }
    }
}
