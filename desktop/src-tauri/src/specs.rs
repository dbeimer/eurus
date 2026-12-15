//! Specs window plumbing: OpenSpec trees under a project root,
//! read through the `openspec` CLI, plus a disk watcher per tree.

use serde_json::{json, Value};
use std::collections::HashMap;
use std::path::{Path, PathBuf};
use std::sync::{Arc, Mutex};
use std::time::{Duration, Instant};

const ARTIFACT_FILES: [(&str, &str); 3] = [("proposal", "proposal.md"), ("design", "design.md"), ("tasks", "tasks.md")];

fn is_dir(p: &Path) -> bool { p.is_dir() }
fn is_file(p: &Path) -> bool { p.is_file() }

fn subdirs(dir: &Path) -> Vec<String> {
    let mut out: Vec<String> = std::fs::read_dir(dir).map(|rd| rd.flatten()
        .filter(|e| e.file_type().map_or(false, |t| t.is_dir()))
        .filter_map(|e| e.file_name().to_str().map(String::from)).collect()).unwrap_or_default();
    out.sort();
    out
}

fn is_tree(dir: &Path) -> bool {
    dir.file_name().map_or(false, |n| n == "openspec") && (is_dir(&dir.join("specs")) || is_file(&dir.join("config.yaml")))
}

/// OpenSpec trees directly under `root` (a tab is one project: only its own `openspec/`).
pub fn find_trees(root: &Path) -> Vec<PathBuf> {
    subdirs(root).into_iter().map(|n| root.join(n)).filter(|c| is_tree(c)).collect()
}

/// `openspec <args> --json` in `cwd`.
pub async fn run_cli(args: &[&str], cwd: &Path) -> Result<Value, String> {
    let label = args.join(" ");
    let fut = tokio::process::Command::new("openspec").args(args).arg("--json").current_dir(cwd).output();
    let out = match tokio::time::timeout(Duration::from_secs(30), fut).await {
        Err(_) => return Err(format!("openspec {label}: timeout")),
        Ok(Err(e)) if e.kind() == std::io::ErrorKind::NotFound => return Err("openspec CLI not found on PATH".into()),
        Ok(Err(e)) => return Err(format!("openspec {label}: {e}")),
        Ok(Ok(out)) => out,
    };
    if !out.status.success() {
        let text = if out.stderr.is_empty() { &out.stdout } else { &out.stderr };
        let text = String::from_utf8_lossy(text);
        let last = text.trim().lines().last().unwrap_or("failed").chars().take(200).collect::<String>();
        return Err(format!("openspec {label}: {last}"));
    }
    match serde_json::from_slice::<Value>(&out.stdout) {
        Ok(v) if v.is_object() || v.is_array() => Ok(v),
        Ok(_) => Err(format!("openspec {label}: not an object")),
        Err(e) => Err(format!("openspec {label}: {e}")),
    }
}

fn created_date(change_dir: &Path) -> Value {
    let re = regex::Regex::new(r#"(?m)^created:\s*['"]?(\d{4}-\d{2}-\d{2})"#).unwrap();
    std::fs::read_to_string(change_dir.join(".openspec.yaml")).ok()
        .and_then(|t| re.captures(&t).map(|c| json!(c[1].to_string()))).unwrap_or(Value::Null)
}

fn artifacts(change_dir: &Path) -> Vec<String> {
    let mut found: Vec<String> = ARTIFACT_FILES.iter().filter(|(_, f)| is_file(&change_dir.join(f))).map(|(k, _)| k.to_string()).collect();
    for name in subdirs(&change_dir.join("specs")) {
        if is_file(&change_dir.join("specs").join(&name).join("spec.md")) {
            found.push(format!("spec:{name}"));
        }
    }
    found
}

fn change_row(entry: &Value, changes_dir: &Path, archived: bool) -> Value {
    let raw = entry["name"].as_str().map(String::from).unwrap_or_else(|| entry["name"].to_string());
    let dir = if archived { changes_dir.join("archive").join(&raw) } else { changes_dir.join(&raw) };
    let re = regex::Regex::new(r"^(\d{4}-\d{2}-\d{2})-(.+)$").unwrap();
    let (name, archived_on) = match re.captures(&raw).filter(|_| archived) {
        Some(c) => (c[2].to_string(), json!(c[1].to_string())),
        None => (raw.clone(), Value::Null),
    };
    let num = |v: &Value| v.as_f64().or_else(|| v.as_str().and_then(|s| s.parse().ok())).unwrap_or(0.0) as i64;
    let done = num(&entry["completedTasks"]);
    let total = num(&entry["totalTasks"]);
    let status = entry["status"].as_str().filter(|s| !s.is_empty()).map(String::from).unwrap_or_else(|| {
        if total == 0 { "no-tasks" } else if done == total { "complete" } else { "in-progress" }.to_string()
    });
    json!({
        "name": name, "status": status, "done": done, "total": total,
        "created": created_date(&dir), "archived_on": archived_on, "artifacts": artifacts(&dir),
        "error": null, "dir": dir.to_string_lossy(),
    })
}

fn rel_path(root: &Path, p: &Path) -> String {
    p.strip_prefix(root).map(|r| r.to_string_lossy().to_string()).unwrap_or_else(|_| p.to_string_lossy().to_string())
}

async fn read_tree(tree: &Path, root: &Path) -> Value {
    let cwd = tree.parent().unwrap_or(tree);
    let mut warnings = Vec::new();
    let (a, b, c) = tokio::join!(
        run_cli(&["list", "--changes"], cwd),
        run_cli(&["list", "--archived"], cwd),
        run_cli(&["list", "--specs"], cwd),
    );
    let mut take = |r: Result<Value, String>| r.unwrap_or_else(|e| { warnings.push(e); json!({}) });
    let (active, archived, specs) = (take(a), take(b), take(c));
    let changes_dir = tree.join("changes");
    let rows = |v: &Value, arch: bool| -> Vec<Value> {
        v["changes"].as_array().into_iter().flatten().map(|c| change_row(c, &changes_dir, arch)).collect()
    };
    let specs: Vec<Value> = specs["specs"].as_array().into_iter().flatten().map(|s| {
        let id = s["id"].as_str().map(String::from).unwrap_or_else(|| s["id"].to_string());
        json!({
            "id": id, "requirements": s["requirementCount"].as_i64().unwrap_or(0),
            "path": tree.join("specs").join(&id).join("spec.md").to_string_lossy(),
        })
    }).collect();
    json!({
        "project": root.file_name().and_then(|n| n.to_str()).unwrap_or(""),
        "rel": rel_path(root, tree),
        "path": tree.to_string_lossy(),
        "changes": rows(&active, false),
        "archived": rows(&archived, true),
        "specs": specs,
        "warnings": warnings,
    })
}

/// `specsList` result: {ok, warnings, trees} or {ok:false, code:"root-invalid"}.
pub async fn list_specs(root: Option<&str>) -> Value {
    let Some(root) = root.filter(|r| is_dir(Path::new(r))) else {
        return json!({ "ok": false, "code": "root-invalid", "detail": root.unwrap_or("") });
    };
    let root = Path::new(root);
    let trees = futures::future::join_all(find_trees(root).iter().map(|t| read_tree(t, root))).await;
    json!({ "ok": true, "warnings": [], "trees": trees })
}

async fn cli_tasks(change: &Value, tree: &str) -> Result<Value, String> {
    let name = change["name"].as_str().unwrap_or("");
    let cwd = Path::new(tree).parent().unwrap_or(Path::new(tree)).to_path_buf();
    let data = run_cli(&["instructions", "apply", "--change", name], &cwd).await?;
    let re = regex::Regex::new(r"^(\d+(?:\.\d+)*)\s+([\s\S]*)$").unwrap();
    Ok(Value::Array(data["tasks"].as_array().into_iter().flatten().map(|t| {
        let text = t["description"].as_str().unwrap_or("").to_string();
        match re.captures(&text) {
            Some(c) => json!({ "id": c[1].to_string(), "text": c[2].trim(), "done": t["done"] == true }),
            None => json!({ "id": t["id"].as_str().map(String::from).unwrap_or_else(|| t["id"].to_string()), "text": text, "done": t["done"] == true }),
        }
    }).collect()))
}

fn read_text(file: &Path, title: String) -> Value {
    match std::fs::read_to_string(file) {
        Ok(text) => json!({ "ok": true, "title": title, "text": text }),
        Err(e) => json!({ "ok": false, "code": "unreadable", "detail": format!("{}: {e}", file.file_name().and_then(|n| n.to_str()).unwrap_or("")) }),
    }
}

/// `specsView` result: {ok, title, text, tasks?} or {ok:false, code, detail}.
pub async fn view_spec(root: Option<&str>, p: &Value) -> Value {
    let listed = list_specs(root).await;
    if listed["ok"] != true {
        return listed;
    }
    let change_name = p["change"].as_str().filter(|s| !s.is_empty());
    let spec_id = p["spec"].as_str().filter(|s| !s.is_empty());
    let artifact = p["artifact"].as_str().unwrap_or("proposal");
    if change_name.is_some() && spec_id.is_some() {
        return json!({ "ok": false, "code": "ambiguous-target", "detail": "pass either change or spec" });
    }
    if change_name.is_none() && spec_id.is_none() {
        return json!({ "ok": false, "code": "missing-change", "detail": "pass change or spec" });
    }
    let trees: Vec<&Value> = listed["trees"].as_array().unwrap().iter()
        .filter(|t| p["tree"].as_str().map_or(true, |rel| t["rel"] == rel)).collect();
    let rels = |hits: &[(&Value, &Value)]| hits.iter().map(|(t, _)| t["rel"].as_str().unwrap_or("").to_string()).collect::<Vec<_>>().join(", ");
    if let Some(id) = spec_id {
        let hits: Vec<(&Value, &Value)> = trees.iter().flat_map(|t| t["specs"].as_array().unwrap().iter().filter(|s| s["id"] == id).map(move |s| (*t, s))).collect();
        if hits.len() != 1 {
            if !hits.is_empty() {
                return json!({ "ok": false, "code": "spec-ambiguous", "detail": rels(&hits) });
            }
            let ids: Vec<&str> = trees.iter().flat_map(|t| t["specs"].as_array().unwrap().iter().filter_map(|s| s["id"].as_str())).collect();
            return json!({ "ok": false, "code": "spec-not-found", "detail": format!("ids: {}", if ids.is_empty() { "(none)".into() } else { ids.join(", ") }) });
        }
        let s = hits[0].1;
        return read_text(Path::new(s["path"].as_str().unwrap_or("")), format!("spec {id}"));
    }
    let name = change_name.unwrap();
    let hits: Vec<(&Value, &Value)> = trees.iter().flat_map(|t| t["changes"].as_array().unwrap().iter().filter(|c| c["name"] == name).map(move |c| (*t, c))).collect();
    if hits.len() != 1 {
        if !hits.is_empty() {
            return json!({ "ok": false, "code": "change-ambiguous", "detail": rels(&hits) });
        }
        let names: Vec<&str> = trees.iter().flat_map(|t| t["changes"].as_array().unwrap().iter().filter_map(|c| c["name"].as_str())).take(10).collect();
        return json!({ "ok": false, "code": "change-not-found", "detail": format!("not in: {}", if names.is_empty() { "(none)".into() } else { names.join(", ") }) });
    }
    let (t, c) = hits[0];
    let dir = PathBuf::from(c["dir"].as_str().unwrap_or(""));
    let file = if let Some((_, f)) = ARTIFACT_FILES.iter().find(|(k, _)| *k == artifact) {
        Some(dir.join(f))
    } else if let Some(id) = artifact.strip_prefix("spec:").filter(|id| !id.is_empty() && !id.contains('/')) {
        Some(dir.join("specs").join(id).join("spec.md"))
    } else {
        None
    };
    let Some(file) = file else {
        return json!({ "ok": false, "code": "artifact-invalid", "detail": "use proposal, design, tasks or spec:<id>" });
    };
    if !is_file(&file) {
        let have: Vec<&str> = c["artifacts"].as_array().into_iter().flatten().filter_map(|a| a.as_str()).collect();
        return json!({ "ok": false, "code": "artifact-not-found", "detail": format!("{name} has: {}", have.join(", ")) });
    }
    let mut out = read_text(&file, format!("{name} · {artifact}"));
    if out["ok"] == true && artifact == "tasks" {
        match cli_tasks(c, t["path"].as_str().unwrap_or("")).await {
            Ok(tasks) => out["tasks"] = tasks,
            Err(e) => out["warning"] = json!(e),
        }
    }
    out
}

/// Compact text of a listing for the assistant.
pub fn render_list(listed: &Value, include_archived: bool) -> String {
    if listed["ok"] != true {
        return format!("error {}: {}", listed["code"].as_str().unwrap_or(""), listed["detail"].as_str().unwrap_or(""));
    }
    let s = |v: &Value| v.as_str().map(String::from).unwrap_or_else(|| v.to_string());
    let mut lines = Vec::new();
    let trees = listed["trees"].as_array().cloned().unwrap_or_default();
    for t in &trees {
        let (ch, ar, sp) = (t["changes"].as_array().unwrap(), t["archived"].as_array().unwrap(), t["specs"].as_array().unwrap());
        lines.push(format!("{}/{}: {} active, {} archived, {} specs", s(&t["project"]), s(&t["rel"]), ch.len(), ar.len(), sp.len()));
        for c in ch {
            let created = c["created"].as_str().unwrap_or("?");
            lines.push(format!("  {}  {}  {}/{}  created {created}", s(&c["name"]), s(&c["status"]), c["done"], c["total"]));
        }
        if !sp.is_empty() {
            lines.push(format!("  specs: {}", sp.iter().map(|x| format!("{} ({})", s(&x["id"]), x["requirements"])).collect::<Vec<_>>().join(", ")));
        }
        if include_archived && !ar.is_empty() {
            lines.push("  archived:".into());
            for c in ar {
                lines.push(format!("    {}  {}  {}/{}", c["archived_on"].as_str().unwrap_or("?"), s(&c["name"]), c["done"], c["total"]));
            }
        }
        for w in t["warnings"].as_array().into_iter().flatten() {
            lines.push(format!("  warning: {}", s(w)));
        }
    }
    if trees.is_empty() {
        lines.push("no OpenSpec trees under this folder".into());
    }
    lines.join("\n")
}

/// One recursive watcher per OpenSpec tree; events coalesced per tree (300 ms).
pub struct SpecsWatcher {
    watchers: HashMap<String, notify::RecommendedWatcher>,
    last: Arc<Mutex<HashMap<String, Instant>>>,
    on_change: Arc<dyn Fn(String) + Send + Sync>,
}

impl SpecsWatcher {
    pub fn new(on_change: impl Fn(String) + Send + Sync + 'static) -> Self {
        Self { watchers: HashMap::new(), last: Default::default(), on_change: Arc::new(on_change) }
    }

    pub fn set_paths(&mut self, paths: Vec<String>) {
        use notify::Watcher;
        self.watchers.retain(|p, _| paths.contains(p));
        for p in paths {
            if self.watchers.contains_key(&p) {
                continue;
            }
            let (tree, last, cb) = (p.clone(), self.last.clone(), self.on_change.clone());
            let watcher = notify::recommended_watcher(move |res: notify::Result<notify::Event>| {
                if res.is_err() {
                    return;
                }
                // Debounce: fire once 300 ms after the last event of a burst.
                let stamp = Instant::now();
                last.lock().unwrap().insert(tree.clone(), stamp);
                let (tree, last, cb) = (tree.clone(), last.clone(), cb.clone());
                std::thread::spawn(move || {
                    std::thread::sleep(Duration::from_millis(300));
                    if last.lock().unwrap().get(&tree) == Some(&stamp) {
                        cb(tree);
                    }
                });
            });
            if let Ok(mut w) = watcher {
                if w.watch(Path::new(&p), notify::RecursiveMode::Recursive).is_ok() {
                    self.watchers.insert(p, w);
                }
            }
        }
    }

    pub fn close(&mut self) {
        self.watchers.clear();
    }
}

/// Notice level of a change from its tasks.md: 0 work left, 1 only manual tests left
/// (open tasks that mention "manual"), 2 all done. Plus (done, total).
pub fn task_level(tasks: &str) -> (u8, usize, usize) {
    let re = regex::Regex::new(r"(?m)^\s*- \[([ xX])\]\s*(.*)$").unwrap();
    let (mut done, mut total, mut other_open) = (0, 0, false);
    for c in re.captures_iter(tasks) {
        total += 1;
        if &c[1] != " " {
            done += 1;
        } else if !c[2].to_lowercase().contains("manual") {
            other_open = true;
        }
    }
    let level = if total == 0 || other_open { 0 } else if done == total { 2 } else { 1 };
    (level, done, total)
}

/// Active changes of a tree (archive excluded) with their `task_level`.
fn change_levels(tree: &Path) -> Vec<(String, (u8, usize, usize))> {
    let changes = tree.join("changes");
    subdirs(&changes).into_iter().filter(|n| n != "archive")
        .filter_map(|n| std::fs::read_to_string(changes.join(&n).join("tasks.md")).ok().map(|t| (n.clone(), task_level(&t))))
        .collect()
}

/// `notify` payload when a change climbs to level 1 or 2 (eurus-agent/docs/notify.md).
fn notice(tree: &str, name: &str, (level, done, total): (u8, usize, usize)) -> Value {
    let project = Path::new(tree).parent().and_then(|p| p.file_name()).and_then(|n| n.to_str()).unwrap_or("");
    let (kind, text) = if level == 2 {
        ("change_complete", format!("El cambio {name} del proyecto {project} tiene todas sus tareas hechas ({done} de {total})."))
    } else {
        ("manual_test_pending", format!("El cambio {name} del proyecto {project} está listo salvo la prueba manual: {done} de {total} tareas hechas."))
    };
    let root = Path::new(tree).parent().map(|p| p.to_string_lossy().to_string()).unwrap_or_default();
    json!({ "source": "specs", "kind": kind, "text": text, "key": format!("{tree}/{name}#{level}"), "project": root })
}

/// Spoken notices for the specs tabs' projects, window open or not. What a tree holds when it
/// is first watched is the baseline: only later climbs are announced, each level once until
/// the change drops below it again.
pub struct SpecsNotifier {
    watcher: SpecsWatcher,
    levels: Arc<Mutex<HashMap<String, u8>>>,
}

impl SpecsNotifier {
    pub fn new(on_notice: impl Fn(Value) + Send + Sync + 'static) -> Self {
        let levels: Arc<Mutex<HashMap<String, u8>>> = Default::default();
        let seen = levels.clone();
        let watcher = SpecsWatcher::new(move |tree| {
            let mut seen = seen.lock().unwrap();
            for (name, lvl) in change_levels(Path::new(&tree)) {
                let prev = seen.insert(format!("{tree}/{name}"), lvl.0).unwrap_or(0);
                if lvl.0 > prev {
                    on_notice(notice(&tree, &name, lvl));
                }
            }
        });
        Self { watcher, levels }
    }

    pub fn set_roots(&mut self, roots: &[String]) {
        let trees: Vec<String> = roots.iter().flat_map(|r| find_trees(Path::new(r)))
            .map(|t| t.to_string_lossy().to_string()).collect();
        let mut levels = self.levels.lock().unwrap();
        for tree in &trees {
            for (name, (lvl, _, _)) in change_levels(Path::new(tree)) {
                levels.entry(format!("{tree}/{name}")).or_insert(lvl);
            }
        }
        drop(levels);
        self.watcher.set_paths(trees);
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn rows_and_render() {
        let dir = std::env::temp_dir().join(format!("eurus-specs-{}", fastrand::u64(..)));
        let changes = dir.join("openspec").join("changes");
        std::fs::create_dir_all(changes.join("add-x")).unwrap();
        std::fs::write(changes.join("add-x").join("proposal.md"), "p").unwrap();
        std::fs::write(changes.join("add-x").join(".openspec.yaml"), "created: 2026-01-02\n").unwrap();
        std::fs::create_dir_all(dir.join("openspec").join("specs")).unwrap();
        assert_eq!(find_trees(&dir).len(), 1);
        let row = change_row(&json!({ "name": "add-x", "completedTasks": 1, "totalTasks": 2 }), &changes, false);
        assert_eq!(row["status"], "in-progress");
        assert_eq!(row["created"], "2026-01-02");
        assert_eq!(row["artifacts"], json!(["proposal"]));
        let arch = change_row(&json!({ "name": "2026-01-03-old" }), &changes, true);
        assert_eq!((arch["name"].as_str(), arch["archived_on"].as_str()), (Some("old"), Some("2026-01-03")));
        let listed = json!({ "ok": true, "trees": [{ "project": "p", "rel": "openspec", "changes": [row], "archived": [], "specs": [], "warnings": [] }] });
        assert!(render_list(&listed, false).contains("add-x  in-progress  1/2  created 2026-01-02"));
        let _ = std::fs::remove_dir_all(dir);
    }
    #[test]
    fn levels_and_notices() {
        assert_eq!(task_level("- [x] 1.1 a\n- [ ] 1.2 b"), (0, 1, 2));
        assert_eq!(task_level("- [x] 1.1 a\n- [ ] 3.2 Prueba manual con voz"), (1, 1, 2));
        assert_eq!(task_level("- [x] 1.1 a\n- [X] 3.2 Prueba manual"), (2, 2, 2));
        assert_eq!(task_level("sin tareas").0, 0);

        let dir = std::env::temp_dir().join(format!("eurus-notify-{}", fastrand::u64(..)));
        let tree = dir.join("proj").join("openspec");
        let tasks = |name: &str, text: &str| {
            std::fs::create_dir_all(tree.join("changes").join(name)).unwrap();
            std::fs::write(tree.join("changes").join(name).join("tasks.md"), text).unwrap();
        };
        std::fs::create_dir_all(tree.join("specs")).unwrap();
        tasks("old", "- [x] a");
        tasks("new", "- [ ] a\n- [ ] prueba manual");
        let got: Arc<Mutex<Vec<Value>>> = Default::default();
        let sink = got.clone();
        let mut n = SpecsNotifier::new(move |v| sink.lock().unwrap().push(v));
        n.set_roots(&[dir.join("proj").to_string_lossy().to_string()]);
        let fire = |n: &SpecsNotifier| (n.watcher.on_change)(tree.to_string_lossy().to_string());
        fire(&n);
        assert!(got.lock().unwrap().is_empty()); // "old" was already complete at start
        tasks("new", "- [x] a\n- [ ] prueba manual");
        fire(&n);
        fire(&n); // same level: no repeat
        tasks("new", "- [x] a\n- [x] prueba manual");
        fire(&n);
        let kinds: Vec<_> = got.lock().unwrap().iter().map(|v| v["kind"].as_str().unwrap().to_string()).collect();
        assert_eq!(kinds, ["manual_test_pending", "change_complete"]);
        assert!(got.lock().unwrap()[0]["text"].as_str().unwrap().contains("1 de 2"));
        let _ = std::fs::remove_dir_all(dir);
    }
}
