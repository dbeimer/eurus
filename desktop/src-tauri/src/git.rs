//! Per-cwd git repo model.
//!
//! Subprocess `git` plus a file watcher with a 500 ms debounce. One model per cwd, shared by
//! every subscribed window and torn down when the last one leaves.

use serde_json::{json, Value};
use std::collections::{HashMap, HashSet};
use std::path::{Path, PathBuf};
use std::sync::{Arc, Mutex, OnceLock};
use std::time::Duration;

const DEBOUNCE_MS: u64 = 500;

/// `git <args>` in `cwd`; stdout on success. Index auto-refresh and optional locks are off so
/// reads don't fight an in-flight commit.
pub async fn run_git(cwd: &Path, args: &[&str], input: Option<&str>) -> Result<String, String> {
    use tokio::io::AsyncWriteExt;
    let mut cmd = tokio::process::Command::new("git");
    cmd.arg("-c").arg("diff.autoRefreshIndex=false").args(args).current_dir(cwd)
        .env("GIT_OPTIONAL_LOCKS", "0")
        .stdin(if input.is_some() { std::process::Stdio::piped() } else { std::process::Stdio::null() })
        .stdout(std::process::Stdio::piped()).stderr(std::process::Stdio::piped());
    let mut child = cmd.spawn().map_err(|e| e.to_string())?;
    if let Some(text) = input {
        let mut stdin = child.stdin.take().unwrap();
        stdin.write_all(text.as_bytes()).await.map_err(|e| e.to_string())?;
        drop(stdin);
    }
    let out = child.wait_with_output().await.map_err(|e| e.to_string())?;
    if out.status.success() {
        Ok(String::from_utf8_lossy(&out.stdout).into_owned())
    } else {
        Err(format!("git {} exited {}: {}", args.join(" "), out.status.code().unwrap_or(-1), String::from_utf8_lossy(&out.stderr).trim()))
    }
}

/// `git status --porcelain=2 -z --untracked-files=all` records.
pub fn parse_porcelain_v2(output: &str) -> Vec<Value> {
    let mut records = Vec::new();
    let mut fields = output.split('\0').peekable();
    while let Some(line) = fields.next() {
        if line.is_empty() {
            continue;
        }
        let parts: Vec<&str> = line.split(' ').collect();
        let xy = parts.get(1).copied().unwrap_or("  ");
        let (x, y) = (xy.get(0..1).unwrap_or(" "), xy.get(1..2).unwrap_or(" "));
        match &line[..1] {
            "1" => records.push(json!({ "path": parts.get(8..).map(|p| p.join(" ")).unwrap_or_default(), "x": x, "y": y, "kind": "changed" })),
            "2" => {
                let orig = fields.next().unwrap_or("");
                records.push(json!({ "path": parts.get(9..).map(|p| p.join(" ")).unwrap_or_default(), "origPath": orig, "x": x, "y": y, "kind": "renamed" }));
            }
            "u" => records.push(json!({ "path": parts.get(10..).map(|p| p.join(" ")).unwrap_or_default(), "x": x, "y": y, "kind": "unmerged" })),
            "?" => records.push(json!({ "path": &line[2..], "x": "?", "y": "?", "kind": "untracked" })),
            "!" => records.push(json!({ "path": &line[2..], "x": "!", "y": "!", "kind": "ignored" })),
            _ => {}
        }
    }
    records
}

/// Sends a snapshot to a window (label) — provided by the app.
pub type Emit = Arc<dyn Fn(&str, Value) + Send + Sync>;

#[derive(Default)]
struct ModelState {
    status: Option<Vec<Value>>,
    branch: Option<String>,
    head: Option<String>,
    subscribers: HashSet<String>,
    refreshing: bool,
    refresh_again: bool,
    stamp: u64,
}

pub struct RepoModel {
    cwd: PathBuf,
    state: Mutex<ModelState>,
    watcher: Mutex<Option<notify::RecommendedWatcher>>,
    emit: Emit,
}

impl RepoModel {
    pub fn snapshot(&self) -> Value {
        let s = self.state.lock().unwrap();
        json!({ "cwd": self.cwd.to_string_lossy(), "branch": s.branch, "head": s.head, "files": s.status.clone().unwrap_or_default() })
    }

    fn record(&self, file: &str) -> Option<Value> {
        self.state.lock().unwrap().status.as_ref()?.iter().find(|f| f["path"] == file).cloned()
    }

    async fn refresh(self: &Arc<Self>) {
        {
            let mut s = self.state.lock().unwrap();
            if s.refreshing {
                s.refresh_again = true; // coalesce with the pass in flight
                return;
            }
            s.refreshing = true;
        }
        let (status, branch, head) = tokio::join!(
            run_git(&self.cwd, &["status", "--porcelain=2", "-z", "--untracked-files=all"], None),
            run_git(&self.cwd, &["rev-parse", "--abbrev-ref", "HEAD"], None),
            run_git(&self.cwd, &["rev-parse", "HEAD"], None),
        );
        let nonempty = |r: Result<String, String>| r.ok().map(|s| s.trim().to_string()).filter(|s| !s.is_empty());
        let again = {
            let mut s = self.state.lock().unwrap();
            s.status = Some(parse_porcelain_v2(&status.unwrap_or_default()));
            s.branch = nonempty(branch);
            s.head = nonempty(head);
            s.refreshing = false;
            std::mem::take(&mut s.refresh_again)
        };
        let snapshot = self.snapshot();
        let subs: Vec<String> = self.state.lock().unwrap().subscribers.iter().cloned().collect();
        for label in subs {
            (self.emit)(&label, snapshot.clone());
        }
        if again {
            self.schedule_refresh();
        }
    }

    pub fn schedule_refresh(self: &Arc<Self>) {
        let stamp = {
            let mut s = self.state.lock().unwrap();
            s.stamp += 1;
            s.stamp
        };
        let me = self.clone();
        tauri::async_runtime::spawn(async move {
            tokio::time::sleep(Duration::from_millis(DEBOUNCE_MS)).await;
            if me.state.lock().unwrap().stamp == stamp {
                me.refresh().await;
            }
        });
    }

    /// Skip noisy paths but keep the bits of .git that change status.
    fn ignored(cwd: &Path, full: &Path) -> bool {
        let Ok(rel) = full.strip_prefix(cwd) else { return false };
        let rel = rel.to_string_lossy();
        if rel == "node_modules" || rel.starts_with("node_modules/") {
            return true;
        }
        if let Some(sub) = rel.strip_prefix(".git/") {
            return !(matches!(sub, "index" | "HEAD" | "ORIG_HEAD" | "MERGE_HEAD") || sub.starts_with("refs/"));
        }
        false
    }

    fn watch(self: &Arc<Self>) {
        use notify::Watcher;
        let weak = Arc::downgrade(self);
        let cwd = self.cwd.clone();
        let watcher = notify::recommended_watcher(move |res: notify::Result<notify::Event>| {
            let Ok(event) = res else { return };
            if event.paths.iter().all(|p| Self::ignored(&cwd, p)) {
                return;
            }
            if let Some(me) = weak.upgrade() {
                me.schedule_refresh();
            }
        });
        if let Ok(mut w) = watcher {
            if w.watch(&self.cwd, notify::RecursiveMode::Recursive).is_ok() {
                *self.watcher.lock().unwrap() = Some(w);
            }
        }
    }

    /// Unified diff for one file vs HEAD; untracked files against /dev/null.
    pub async fn diff(&self, file: &str) -> Result<String, String> {
        if self.record(file).map_or(false, |r| r["kind"] == "untracked") {
            // `git diff --no-index` exits 1 when there are differences: take its stdout anyway.
            let out = tokio::process::Command::new("git").args(["diff", "--no-index", "--no-color", "--", "/dev/null", file])
                .current_dir(&self.cwd).output().await.map_err(|e| e.to_string())?;
            return Ok(String::from_utf8_lossy(&out.stdout).into_owned());
        }
        run_git(&self.cwd, &["diff", "--no-color", "HEAD", "--", file], None).await
    }

    /// `{ original, current }`: HEAD blob (empty if new) and the working-tree text.
    pub async fn file_contents(&self, file: &str) -> Value {
        let current = tokio::fs::read_to_string(self.cwd.join(file)).await.unwrap_or_default();
        if self.record(file).map_or(false, |r| r["kind"] == "untracked") {
            return json!({ "original": "", "current": current });
        }
        let original = run_git(&self.cwd, &["show", &format!("HEAD:{file}")], None).await.unwrap_or_default();
        json!({ "original": original, "current": current })
    }

    /// One-hunk patch to the index ("stage"/"unstage") or the working tree ("discard").
    pub async fn apply_hunk(self: &Arc<Self>, patch: &str, mode: &str) -> Result<(), String> {
        if patch.is_empty() {
            return Err("applyHunk requires a patch text".into());
        }
        let mut args = vec!["apply", "--whitespace=nowarn", "--unidiff-zero"];
        match mode {
            "stage" => args.push("--cached"),
            "discard" => args.push("--reverse"),
            "unstage" => args.extend(["--cached", "--reverse"]),
            other => return Err(format!("unknown applyHunk mode: {other}")),
        }
        run_git(&self.cwd, &args, Some(patch)).await?;
        self.schedule_refresh();
        Ok(())
    }

    pub async fn revert_file(self: &Arc<Self>, file: &str) -> Result<(), String> {
        if self.record(file).map_or(false, |r| r["kind"] == "untracked") {
            tokio::fs::remove_file(self.cwd.join(file)).await.map_err(|e| e.to_string())?;
        } else {
            run_git(&self.cwd, &["checkout", "HEAD", "--", file], None).await?;
        }
        self.schedule_refresh();
        Ok(())
    }
}

fn registry() -> &'static Mutex<HashMap<PathBuf, Arc<RepoModel>>> {
    static R: OnceLock<Mutex<HashMap<PathBuf, Arc<RepoModel>>>> = OnceLock::new();
    R.get_or_init(Default::default)
}

/// The model for `cwd` with `label` subscribed; created and watched on first use.
pub async fn subscribe(cwd: &str, label: &str, emit: Emit) -> Arc<RepoModel> {
    let key = PathBuf::from(cwd);
    let existing = registry().lock().unwrap().get(&key).cloned();
    let model = match existing {
        Some(m) => m,
        None => {
            let m = Arc::new(RepoModel { cwd: key.clone(), state: Default::default(), watcher: Mutex::new(None), emit });
            registry().lock().unwrap().insert(key, m.clone());
            m.refresh().await; // first snapshot before watching
            m.watch();
            m
        }
    };
    model.state.lock().unwrap().subscribers.insert(label.to_string());
    model
}

/// Drops `label` from `cwd`'s model and disposes the model when nobody is left.
pub fn unsubscribe(cwd: &str, label: &str) {
    let key = PathBuf::from(cwd);
    let mut reg = registry().lock().unwrap();
    if let Some(m) = reg.get(&key) {
        let empty = {
            let mut s = m.state.lock().unwrap();
            s.subscribers.remove(label);
            s.subscribers.is_empty()
        };
        if empty {
            m.watcher.lock().unwrap().take();
            reg.remove(&key);
        }
    }
}

pub fn model(cwd: &str) -> Option<Arc<RepoModel>> {
    registry().lock().unwrap().get(Path::new(cwd)).cloned()
}

pub async fn is_git_repo(cwd: &str) -> bool {
    run_git(Path::new(cwd), &["rev-parse", "--is-inside-work-tree"], None).await.map_or(false, |o| o.trim() == "true")
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn porcelain_v2() {
        let out = "1 .M N... 100644 100644 100644 abc abc src/a b.rs\02 R. N... 100644 100644 100644 abc abc R100 new.rs\0old.rs\0? notes.md\0";
        let r = parse_porcelain_v2(out);
        assert_eq!(r[0]["path"], "src/a b.rs");
        assert_eq!((r[0]["x"].as_str(), r[0]["y"].as_str()), (Some("."), Some("M")));
        assert_eq!((r[1]["path"].as_str(), r[1]["origPath"].as_str()), (Some("new.rs"), Some("old.rs")));
        assert_eq!(r[2]["kind"], "untracked");
        assert!(RepoModel::ignored(Path::new("/r"), Path::new("/r/.git/objects/ab")));
        assert!(!RepoModel::ignored(Path::new("/r"), Path::new("/r/.git/refs/heads/main")));
    }
}
