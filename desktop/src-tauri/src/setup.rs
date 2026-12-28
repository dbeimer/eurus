//! First-run setup (the `setup` window): checks what voice needs on this Mac, installs what is
//! missing, and writes the pipeline through the agent's own `python -m eurus.config.setup`.
//! Opens at start until `setupDone`; Eurus' `client_window` (show setup) opens it again.

use serde_json::{json, Value};
use std::io::{BufRead, BufReader, Write};
use std::path::Path;
use std::process::{Command, Stdio};
use tauri::AppHandle;

/// The voice agent's folder: the chosen one in Settings, else the repo's `agent/` next to this
/// app's sources (a dev build), else none and the window asks for it.
pub fn agent_dir() -> Option<String> {
    let livekit = crate::store::read()["livekit"].clone();
    let chosen = crate::launcher::chosen(&livekit).and_then(|a| a["cwd"].as_str().map(String::from));
    // The agent next to this source (a dev build); `EURUS_DEV_AGENT` replaces it, empty = none
    // (scripts/try-first-run.sh).
    let sibling = std::env::var("EURUS_DEV_AGENT").map(std::path::PathBuf::from)
        .unwrap_or_else(|_| Path::new(env!("CARGO_MANIFEST_DIR")).join("../../agent"));
    chosen.or_else(|| sibling.canonicalize().ok().map(|p| p.to_string_lossy().into_owned()))
        .filter(|d| is_agent(d))
}

fn is_agent(dir: &str) -> bool {
    std::fs::read_to_string(Path::new(&expand(dir)).join("pyproject.toml")).is_ok_and(|t| t.contains("name = \"eurus"))
}

fn expand(p: &str) -> String {
    match p.strip_prefix('~') {
        Some(rest) => format!("{}{rest}", std::env::var("HOME").unwrap_or_default()),
        None => p.to_string(),
    }
}

/// `sh -c` with the output; `None` if it could not run or failed.
fn sh(cmd: &str, cwd: Option<&str>) -> Option<String> {
    let mut c = Command::new("/bin/sh");
    c.args(["-c", cmd]).stdin(Stdio::null());
    if let Some(d) = cwd {
        c.current_dir(expand(d));
    }
    let out = c.output().ok()?;
    out.status.success().then(|| String::from_utf8_lossy(&out.stdout).trim().to_string())
}

fn first_line(s: String) -> String {
    s.lines().next().unwrap_or("").to_string()
}

/// One line per requirement, in order: `ok`, what was found, and `fix` = the install it offers.
pub fn check(dir: Option<String>) -> Value {
    let dir = dir.filter(|d| is_agent(d)).or_else(agent_dir);
    let brew = sh("command -v brew", None).is_some();
    let livekit = sh("livekit-server --version 2>&1", None).map(first_line);
    let uv = sh("uv --version", None);
    let deps = dir.as_deref().filter(|_| uv.is_some()).and_then(|d| {
        sh(".venv/bin/python -c 'import livekit.agents, eurus; print(livekit.agents.__version__)'", Some(d))
    });
    let item = |id: &str, found: Option<String>, missing: &str, fix: Option<&str>| json!({
        "id": id, "ok": found.is_some(), "detail": found.unwrap_or_else(|| missing.into()), "fix": fix,
    });
    json!({
        "agentDir": dir,
        "items": [
            item("livekit", livekit, "No está instalado", brew.then_some("brew install livekit")),
            item("uv", uv, "No está instalado", Some(if brew { "brew install uv" } else { "curl -LsSf https://astral.sh/uv/install.sh | sh" })),
            item("agent", dir.clone(), "No encuentro la carpeta del agente", None),
            item("deps", deps.map(|v| format!("livekit-agents {v}")), "Faltan las dependencias", dir.as_ref().map(|_| "uv sync")),
        ],
        "brew": brew,
    })
}

/// Runs the fix of `id` (the same command `check` offered), each output line to the window as
/// `setup:line`. Blocking.
pub fn install(app: &AppHandle, id: &str, dir: Option<String>) -> Value {
    let report = check(dir);
    let Some(item) = report["items"].as_array().and_then(|i| i.iter().find(|x| x["id"] == id)).cloned() else {
        return json!({ "ok": false, "error": "requisito desconocido" });
    };
    let Some(cmd) = item["fix"].as_str() else { return json!({ "ok": false, "error": "no hay instalación automática" }) };
    let cwd = (id == "deps").then(|| expand(report["agentDir"].as_str().unwrap_or("")));
    let mut c = Command::new("/bin/sh");
    c.args(["-c", &format!("{cmd} 2>&1")]).stdin(Stdio::null()).stdout(Stdio::piped());
    if let Some(d) = &cwd {
        c.current_dir(d);
    }
    let mut child = match c.spawn() {
        Ok(ch) => ch,
        Err(e) => return json!({ "ok": false, "error": e.to_string() }),
    };
    let mut tail = Vec::new();
    for line in BufReader::new(child.stdout.take().unwrap()).lines().map_while(Result::ok) {
        crate::app::emit(app, "setup", "setup:line", vec![json!(id), json!(line)]);
        tail.push(line);
    }
    let ok = child.wait().is_ok_and(|s| s.success());
    if id == "uv" && ok {
        // The installer's folder is not in the PATH this app started with.
        let home = std::env::var("HOME").unwrap_or_default();
        std::env::set_var("PATH", format!("{home}/.local/bin:{}", std::env::var("PATH").unwrap_or_default()));
    }
    let tail = tail[tail.len().saturating_sub(6)..].join("\n");
    json!({ "ok": ok, "error": (!ok).then_some(tail) })
}

/// `python -m eurus.config.setup <op>` in the agent's folder, `input` on stdin.
pub fn agent_config(dir: &str, op: &str, input: Option<&Value>) -> Result<Value, String> {
    let mut child = Command::new("uv").args(["run", "--frozen", "python", "-m", "eurus.config.setup", op])
        .current_dir(expand(dir)).stdin(Stdio::piped()).stdout(Stdio::piped()).stderr(Stdio::piped())
        .spawn().map_err(|e| format!("uv: {e}"))?;
    if let (Some(v), Some(mut stdin)) = (input, child.stdin.take()) {
        let _ = stdin.write_all(v.to_string().as_bytes());
    }
    let out = child.wait_with_output().map_err(|e| e.to_string())?;
    serde_json::from_slice(&out.stdout).map_err(|_| {
        let err = String::from_utf8_lossy(&out.stderr);
        err.lines().rev().find(|l| !l.trim().is_empty()).unwrap_or("el agente no respondió").to_string()
    })
}

/// The window's last step: LiveKit (`local` = this Mac's dev server, else url + keys) and the
/// agent to start, saved like Settings → LiveKit would; then `launcher::sync` brings both up.
pub fn finish(dir: &str, livekit: &Value) -> crate::store::Notify {
    let local = livekit["local"] == true;
    let (url, key, secret) = if local {
        ("ws://localhost:7880".to_string(), "devkey".to_string(), "secret".to_string())
    } else {
        let s = |k: &str| livekit[k].as_str().unwrap_or("").trim().to_string();
        (s("url"), s("apiKey"), s("apiSecret"))
    };
    let mut agents: Vec<Value> = crate::store::read()["livekit"]["voiceAgents"].as_array().cloned().unwrap_or_default();
    agents.retain(|a| a["name"] != "eurus");
    agents.push(json!({ "name": "eurus", "cwd": dir, "command": "uv run eurus dev" }));
    crate::store::save_settings(&json!({
        "setupDone": true,
        "livekit": { "serverUrl": url, "apiKey": key, "apiSecret": secret, "localServer": local, "agentName": "eurus", "voiceAgents": agents },
    }))
}

/// Finished once, or LiveKit set up by hand before this window existed.
pub fn done() -> bool {
    let s = crate::store::read();
    s["setupDone"] == true || s["livekit"]["serverUrl"].as_str().is_some_and(|u| !u.is_empty())
}

/// The voice step's helper: `python -m eurus.config.setup serve` in the agent's folder, kept
/// while the window is open so an engine loads once (Phonon takes seconds). A thread reads its
/// lines: audio goes to the window as `setup:audio` as it comes, other answers to their caller.
struct VoiceProc {
    dir: String,
    child: std::process::Child,
    stdin: std::process::ChildStdin,
}
static VOICE: std::sync::Mutex<Option<VoiceProc>> = std::sync::Mutex::new(None);
type Waiting = std::collections::HashMap<u64, std::sync::mpsc::Sender<Value>>;
static WAITING: std::sync::Mutex<Option<Waiting>> = std::sync::Mutex::new(None);
static NEXT: std::sync::atomic::AtomicU64 = std::sync::atomic::AtomicU64::new(1);

/// Sends one request (with a fresh id, returned) to the helper, started if needed; `answer`
/// gets its reply.
fn send(app: &AppHandle, dir: &str, mut req: Value, answer: Option<std::sync::mpsc::Sender<Value>>) -> Result<u64, String> {
    let id = NEXT.fetch_add(1, std::sync::atomic::Ordering::Relaxed);
    req["id"] = json!(id);
    if let Some(tx) = answer {
        WAITING.lock().unwrap().get_or_insert_default().insert(id, tx);
    }
    let mut slot = VOICE.lock().unwrap();
    if slot.as_ref().is_none_or(|v| v.dir != dir) {
        if let Some(mut old) = slot.take() {
            let _ = old.child.kill();
        }
        let mut child = Command::new("uv").args(["run", "--frozen", "python", "-m", "eurus.config.setup", "serve"])
            .current_dir(expand(dir)).stdin(Stdio::piped()).stdout(Stdio::piped()).stderr(Stdio::null())
            .spawn().map_err(|e| format!("uv: {e}"))?;
        let (stdin, out) = (child.stdin.take().unwrap(), BufReader::new(child.stdout.take().unwrap()));
        let app = app.clone();
        std::thread::spawn(move || {
            for line in out.lines().map_while(Result::ok) {
                let Ok(msg) = serde_json::from_str::<Value>(&line) else { continue };
                if msg["say"] == true {
                    crate::app::emit(&app, "setup", "setup:audio", vec![msg]);
                } else if let Some(tx) = msg["id"].as_u64().and_then(|id| WAITING.lock().unwrap().get_or_insert_default().remove(&id)) {
                    let _ = tx.send(msg);
                }
            }
            WAITING.lock().unwrap().take(); // gone: whoever waits gets an error
        });
        *slot = Some(VoiceProc { dir: dir.to_string(), child, stdin });
    }
    let v = slot.as_mut().unwrap();
    if writeln!(v.stdin, "{req}").and_then(|_| v.stdin.flush()).is_err() {
        if let Some(mut dead) = slot.take() {
            let _ = dead.child.kill();
        }
        return Err("el ayudante de voz se cerró".into());
    }
    Ok(id)
}

/// A request with an answer (the voices of an engine). Blocking.
pub fn voice_request(app: &AppHandle, dir: &str, req: Value) -> Result<Value, String> {
    let (tx, rx) = std::sync::mpsc::channel();
    send(app, dir, req, Some(tx))?;
    rx.recv_timeout(std::time::Duration::from_secs(60)).map_err(|_| "el ayudante de voz no respondió".into())
}

/// Starts saying `text` in that voice; its audio comes as `setup:audio` events with this id.
/// A newer line, or `hush`, cuts it.
pub fn say(app: &AppHandle, dir: &str, req: Value) -> Result<u64, String> {
    send(app, dir, json!({ "op": "say", "provider": req["provider"], "voice": req["voice"], "text": req["text"], "keys": req["keys"] }), None)
}

pub fn hush(app: &AppHandle, dir: &str) {
    if VOICE.lock().unwrap().is_some() {
        let _ = send(app, dir, json!({ "op": "hush" }), None);
    }
}

/// The window closed: no more voice.
pub fn stop_voice() {
    if let Some(mut v) = VOICE.lock().unwrap().take() {
        let _ = v.child.kill();
        let _ = v.child.wait();
    }
}
