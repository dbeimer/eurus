//! What the app launches from Settings → LiveKit, both optional:
//! - the local LiveKit server (`livekit.localServer`): `livekit-server --dev` on :7880, bound to
//!   every interface so other machines can join with this machine's address;
//! - the chosen voice agent (`livekit.agentName` among `livekit.voiceAgents`), run in its folder.
//!   It registers as `EURUS_AGENT_NAME`; the room token dispatches it by that name.
//!
//! Nothing starts if it is already running (port open / same command in the same folder): that
//! one is left alone and never stopped. What the app started stops on quit, and also if the app
//! dies (each process watches a pipe from the app). Outside `app::State` so a self-relaunch,
//! which resets State, keeps them running.
//!
//! `launcher:log` carries the last `sync`'s steps (a failure with its log's tail; the orb shows
//! them over the card and joins the room after them) and the health `watch` keeps: whether the
//! server answers and the agent runs. Settings → LiveKit starts, restarts or stops each one.

use serde_json::{json, Value};
use std::net::{SocketAddr, TcpStream};
use std::os::unix::process::CommandExt;
use std::process::{Child, Command, Stdio};
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::Mutex;
use std::time::Duration;
use tauri::AppHandle;

/// What runs (its settings key) and our child, `None` when someone else started it.
type Slot = Mutex<Option<(Value, Option<Child>)>>;
static SERVER: Slot = Mutex::new(None);
static AGENT: Slot = Mutex::new(None);

const LOCAL_PORT: u16 = 7880;

/// The `{ name, cwd, command }` entry to run, if one is chosen and has a command.
pub fn chosen(livekit: &Value) -> Option<Value> {
    let name = livekit["agentName"].as_str().filter(|n| !n.is_empty())?;
    livekit["voiceAgents"].as_array()?.iter()
        .find(|a| a["name"] == name && a["command"].as_str().is_some_and(|c| !c.trim().is_empty()))
        .cloned()
}

/// Makes what runs match the settings, in order: server up first, then the agent (only if the
/// server came up), and reports each step on `launcher:log`. Blocking: call it off the main thread.
pub fn sync(app: AppHandle) {
    let in_call = crate::app::in_call(&app);
    sync_in(app, in_call);
}

/// `in_call`: the app was in a room before this. If the server or the agent started anew that
/// room is gone or empty, so the app goes to a fresh one and the conversation is resumed.
fn sync_in(app: AppHandle, in_call: bool) {
    STARTED.store(false, Ordering::Relaxed);
    sync_all(&app);
    if in_call && STARTED.load(Ordering::Relaxed) && !LOG.lock().unwrap().failed {
        crate::app::reconnect(&app);
    }
}

/// Something was started by the `sync` under way.
static STARTED: AtomicBool = AtomicBool::new(false);

fn sync_all(app: &AppHandle) {
    let _one = SYNCING.lock().unwrap(); // Guardar and a button at once: one after the other
    {
        let mut log = LOG.lock().unwrap();
        log.lines.clear();
        log.running = true;
        log.failed = false;
    }
    // Again if what it found running was a previous app's, on its way out (server, then agent).
    for _ in 0..3 {
        if !sync_steps(app) {
            break;
        }
    }
    LOG.lock().unwrap().running = false;
    publish(app);
}

/// True if something it found running went away meanwhile: run it again.
fn sync_steps(app: &AppHandle) -> bool {
    let livekit = crate::store::read()["livekit"].clone();
    let server_gone = || livekit["localServer"] == true && !port_open();
    let server = (livekit["localServer"] == true).then(|| json!(true));
    match reconcile(&SERVER, server, |_| port_open(), |_| {
        spawn("livekit-server --dev --bind 0.0.0.0", None, &[], "livekit-server.log")
    }) {
        Outcome::Elsewhere => say(app, false, format!("LiveKit ya estaba corriendo en :{LOCAL_PORT}")),
        Outcome::Failed(e) => {
            say(app, true, format!("No se pudo iniciar LiveKit: {e}"));
            return false;
        }
        Outcome::Started => {
            say(app, false, "Iniciando servidor LiveKit…".into());
            match wait_ready(&SERVER, 10, port_open) {
                Ok(ms) => say(app, false, format!("LiveKit listo en :{LOCAL_PORT} ({ms} ms)")),
                Err(why) => {
                    say(app, true, format!("LiveKit {why}.{}", tail("livekit-server.log")));
                    return false;
                }
            }
            // An agent of ours that lost its server retries only every 10 s: a new key makes
            // `reconcile` replace it with one that registers at once.
            if let Some((key, _)) = AGENT.lock().unwrap().as_mut() {
                *key = Value::Null;
            }
        }
        Outcome::Same => {}
    }
    // The server keys go in too: changing them restarts the agent against the new server.
    let agent = chosen(&livekit).map(|spec| json!([spec, livekit["serverUrl"], livekit["apiKey"], livekit["apiSecret"]]));
    let name = agent.as_ref().and_then(|k| k[0]["name"].as_str()).unwrap_or("").to_string();
    let outcome = reconcile(&AGENT, agent, |key| agent_running(&key[0]), |key| {
        let spec = &key[0];
        let env = [
            // Same server as the app's token; wins over the agent's .env (dotenv doesn't override).
            ("LIVEKIT_URL", livekit["serverUrl"].as_str().unwrap_or("")),
            ("LIVEKIT_API_KEY", livekit["apiKey"].as_str().unwrap_or("")),
            ("LIVEKIT_API_SECRET", livekit["apiSecret"].as_str().unwrap_or("")),
            ("EURUS_AGENT_NAME", spec["name"].as_str().unwrap_or("")),
        ];
        spawn(spec["command"].as_str().unwrap_or(""), Some(&expand_home(spec["cwd"].as_str().unwrap_or(""))), &env, "voice-agent.log")
    });
    let started = matches!(outcome, Outcome::Started);
    match outcome {
        Outcome::Failed(e) => {
            say(app, true, format!("No se pudo iniciar el agente {name}: {e}"));
            return false;
        }
        _ if name.is_empty() => return false, // none chosen
        Outcome::Started => say(app, false, format!("Iniciando agente {name}…")),
        _ if agent_connected(&livekit) => return server_gone(),
        _ => say(app, false, format!("Esperando a que {name} se conecte a LiveKit…")),
    }
    // First runs of `uv run` may install packages, hence the long wait.
    match wait_ready(&AGENT, 90, || agent_connected(&livekit) || server_gone()) {
        Ok(_) if server_gone() => return true,
        Ok(ms) => say(app, false, format!("Agente {name} conectado a LiveKit ({ms} ms)")),
        // One it found running, on its way out: start ours.
        Err(_) if !started && !chosen(&livekit).is_some_and(|a| agent_running(&a)) => return true,
        Err(why) => say(app, true, format!("El agente {name} {why}.{}", tail("voice-agent.log"))),
    }
    false
}

/// Before joining a room: whether the chosen agent is connected to LiveKit, starting the server
/// and the agent if needed. LiveKit drops a room's agent dispatch when no worker is registered,
/// so a call that joins earlier never gets its agent. Blocking.
pub fn ensure(app: AppHandle) -> bool {
    let ready = || {
        let livekit = crate::store::read()["livekit"].clone();
        // An agent the app cannot start (none chosen, or no command) is not ours to check.
        chosen(&livekit).is_none() || ((livekit["localServer"] != true || port_open()) && agent_connected(&livekit))
    };
    drop(SYNCING.lock().unwrap()); // a `sync` under way finishes first
    if ready() {
        return true;
    }
    sync(app);
    ready()
}

/// The chosen agent is registered in LiveKit now: ours by its log, one found running by its open
/// connection to the local server.
// ponytail: found running with a remote server, running is all that is checked.
fn agent_connected(livekit: &Value) -> bool {
    if alive(&AGENT) {
        return registered(&log_text("voice-agent.log"));
    }
    let Some(spec) = chosen(livekit) else { return false };
    let pids = agent_pids(&spec);
    if livekit["localServer"] != true {
        return !pids.is_empty();
    }
    let port = format!("-iTCP:{LOCAL_PORT}");
    pids.iter().any(|pid| {
        Command::new("lsof").args(["-a", "-p", pid.as_str(), port.as_str(), "-sTCP:ESTABLISHED", "-t"])
            .output().is_ok_and(|o| !o.stdout.is_empty())
    })
}

/// The worker's last word on its connection (LiveKit Agents logs both).
fn registered(log: &str) -> bool {
    let Some(up) = log.rfind("registered worker") else { return false };
    log.rfind("failed to connect to livekit").map_or(true, |down| up > down)
}

/// Settings → LiveKit: `action` (start | restart | stop) on `target` (server | agent). Starting
/// either runs `sync`, which brings up whatever is missing, server first. Blocking.
pub fn command(app: AppHandle, target: &str, action: &str) {
    let in_call = crate::app::in_call(&app);
    if action != "start" {
        let slot = if target == "server" { &SERVER } else { &AGENT };
        // Only ours: one found running stays, and `sync` reports it as such.
        let ours = slot.lock().unwrap().take();
        if let Some((_, Some(child))) = ours {
            kill_now(child);
            // The port outlives the process for an instant, and `reconcile` would take it for a
            // server someone else runs.
            for _ in 0..50 {
                if target != "server" || !port_open() {
                    break;
                }
                std::thread::sleep(Duration::from_millis(100));
            }
        }
    }
    // Stopped stays stopped until the next `sync` (Guardar, Iniciar, app start).
    if action == "stop" {
        refresh(&app);
        return;
    }
    sync_in(app.clone(), in_call);
    refresh(&app);
}

/// What the last `sync` reported and the current health, for a window that opens later.
pub fn status() -> Value {
    let log = LOG.lock().unwrap();
    json!({ "lines": log.lines, "running": log.running, "failed": log.failed, "health": *HEALTH.lock().unwrap() })
}

/// Health every 2 s, broadcast when it changes. Once per process (a self-relaunch keeps it).
pub fn watch(app: AppHandle) {
    static ONCE: std::sync::Once = std::sync::Once::new();
    ONCE.call_once(|| {
        std::thread::spawn(move || loop {
            refresh(&app);
            std::thread::sleep(Duration::from_secs(2));
        });
    });
}

static SYNCING: Mutex<()> = Mutex::new(());
static HEALTH: Mutex<Value> = Mutex::new(Value::Null);

fn refresh(app: &AppHandle) {
    let next = health();
    let changed = {
        let mut cur = HEALTH.lock().unwrap();
        let changed = *cur != next;
        *cur = next;
        changed
    };
    if changed {
        publish(app);
    }
}

/// `server`: answers at `serverUrl` (local or remote), `local` = the app can start it.
/// `agent`: the chosen one runs, `ours` = the app started it (so it can stop it).
fn health() -> Value {
    let livekit = crate::store::read()["livekit"].clone();
    let server_ours = alive(&SERVER);
    let agent = chosen(&livekit);
    let agent_ours = alive(&AGENT);
    let agent_up = agent_ours || agent.as_ref().is_some_and(agent_running);
    json!({
        "server": { "up": reachable(livekit["serverUrl"].as_str().unwrap_or("")), "local": livekit["localServer"] == true, "ours": server_ours },
        "agent": { "name": agent.as_ref().map(|a| a["name"].clone()), "up": agent_up, "ours": agent_ours },
    })
}

/// Our child in `slot` is still running.
fn alive(slot: &Slot) -> bool {
    slot.lock().unwrap().as_mut().and_then(|(_, c)| c.as_mut()).is_some_and(|c| matches!(c.try_wait(), Ok(None)))
}

/// A TCP connection to the URL's host and port (default 443 for wss/https, 80 otherwise).
// ponytail: "up" = the port answers, not a LiveKit handshake; enough to tell down from up.
fn reachable(url: &str) -> bool {
    use std::net::ToSocketAddrs;
    let (scheme, rest) = url.split_once("://").unwrap_or(("ws", url));
    let host = rest.split('/').next().unwrap_or("");
    if host.is_empty() {
        return false;
    }
    let port = if matches!(scheme, "wss" | "https") { 443 } else { 80 };
    let addr = if host.rsplit_once(':').is_some_and(|(_, p)| p.parse::<u16>().is_ok()) { host.to_string() } else { format!("{host}:{port}") };
    addr.to_socket_addrs().ok().and_then(|mut a| a.next())
        .is_some_and(|a| TcpStream::connect_timeout(&a, Duration::from_millis(500)).is_ok())
}

struct Log {
    lines: Vec<String>,
    running: bool,
    failed: bool,
}

/// Starts `running`: the app's first `sync` is on its way, and the orb's call waits for it.
static LOG: Mutex<Log> = Mutex::new(Log { lines: Vec::new(), running: true, failed: false });

fn say(app: &AppHandle, failed: bool, line: String) {
    {
        let mut log = LOG.lock().unwrap();
        log.lines.push(line);
        log.failed |= failed;
    }
    publish(app);
}

fn publish(app: &AppHandle) {
    crate::app::broadcast(app, "launcher:log", vec![status()]);
}

/// Polls `ready` while our process lives. Ok = ms it took; Err = why not, in Spanish.
fn wait_ready(slot: &Slot, secs: u64, ready: impl Fn() -> bool) -> Result<u128, &'static str> {
    let t0 = std::time::Instant::now();
    while t0.elapsed() < Duration::from_secs(secs) {
        if ready() {
            return Ok(t0.elapsed().as_millis());
        }
        let ended = match slot.lock().unwrap().as_mut() {
            Some((_, Some(child))) => matches!(child.try_wait(), Ok(Some(_))),
            Some((key, None)) => !agent_running(&key[0]), // only the agent's is ever waited for
            None => true,
        };
        if ended {
            return Err("terminó al arrancar");
        }
        std::thread::sleep(Duration::from_millis(200));
    }
    Err("no respondió a tiempo")
}

fn log_text(log_name: &str) -> String {
    std::fs::read_to_string(crate::store::store_path().with_file_name(log_name)).unwrap_or_default()
}

/// The log's last lines, to show next to an error.
fn tail(log_name: &str) -> String {
    let text = log_text(log_name);
    let lines: Vec<&str> = text.lines().filter(|l| !l.trim().is_empty()).collect();
    lines[lines.len().saturating_sub(5)..].iter().map(|l| format!("\n  {l}")).collect()
}

/// Stops what the app started (not what it found running).
pub fn stop() {
    for slot in [&AGENT, &SERVER] {
        if let Some((_, Some(child))) = slot.lock().unwrap().take() {
            kill(child);
        }
    }
}

enum Outcome {
    /// Nothing to do: already as wanted, or stopped.
    Same,
    /// Wanted and already running, not ours.
    Elsewhere,
    Started,
    Failed(std::io::Error),
}

fn reconcile(slot: &Slot, want: Option<Value>, elsewhere: impl Fn(&Value) -> bool, start: impl Fn(&Value) -> std::io::Result<Child>) -> Outcome {
    let mut cur = slot.lock().unwrap();
    if cur.as_ref().map(|(key, _)| key) == want.as_ref() {
        // Same settings: nothing to do unless what ran is gone (ours exited, or the external one).
        let running = match cur.as_mut() {
            Some((_, Some(child))) => matches!(child.try_wait(), Ok(None)),
            Some((key, None)) => elsewhere(key),
            None => true,
        };
        if running {
            return Outcome::Same;
        }
    }
    // Ours, just told to stop, may still look alive: skip the "already running" check then.
    let killed = match cur.take() {
        Some((_, Some(child))) => { kill(child); true }
        _ => false,
    };
    let Some(key) = want else { return Outcome::Same };
    if !killed && elsewhere(&key) {
        *cur = Some((key, None));
        return Outcome::Elsewhere;
    }
    match start(&key) {
        Ok(child) => {
            *cur = Some((key, Some(child)));
            STARTED.store(true, Ordering::Relaxed);
            Outcome::Started
        }
        Err(e) => Outcome::Failed(e),
    }
}

fn port_open() -> bool {
    TcpStream::connect_timeout(&SocketAddr::from(([127, 0, 0, 1], LOCAL_PORT)), Duration::from_millis(300)).is_ok()
}

fn expand_home(p: &str) -> String {
    match p.strip_prefix('~') {
        Some(rest) => format!("{}{rest}", std::env::var("HOME").unwrap_or_default()),
        None => p.to_string(),
    }
}

/// A process running the agent's command (without `uv run`) whose working dir is its folder.
// ponytail: matches by command line + cwd; a pidfile per agent if that ever misfires.
fn agent_running(spec: &Value) -> bool {
    !agent_pids(spec).is_empty()
}

fn agent_pids(spec: &Value) -> Vec<String> {
    let command = spec["command"].as_str().unwrap_or("").trim();
    let pattern = command.strip_prefix("uv run ").unwrap_or(command);
    let Ok(dir) = std::fs::canonicalize(expand_home(spec["cwd"].as_str().unwrap_or(""))) else { return vec![] };
    let Ok(out) = Command::new("pgrep").args(["-f", pattern]).output() else { return vec![] };
    String::from_utf8_lossy(&out.stdout).lines().filter(|pid| {
        Command::new("lsof").args(["-a", "-p", *pid, "-d", "cwd", "-Fn"]).output().is_ok_and(|o| {
            String::from_utf8_lossy(&o.stdout).lines().any(|l| l.strip_prefix('n').is_some_and(|c| std::path::Path::new(c) == dir))
        })
    }).map(String::from).collect()
}

/// `sh` wrapper: runs `command`, and when the app's end of stdin closes (quit or crash) takes
/// down its whole process group. Background jobs of a non-interactive sh get /dev/null as stdin,
/// so the watcher reads the pipe through fd 3. It ignores its own TERM to KILL what is left 3 s
/// later: LiveKit and the agent drain their calls for up to a minute, and the next app waits.
/// `exec`: that wait does not carry the command's text, which `agent_running` looks for.
fn tied(command: &str) -> String {
    format!("exec 3<&0; {{ {command}\n}} </dev/null & p=$!; (trap '' TERM; cat <&3 >/dev/null; kill -TERM -$$; exec /bin/sh -c \"sleep 3; kill -KILL -$$\") & wait $p")
}

fn spawn(command: &str, cwd: Option<&str>, env: &[(&str, &str)], log_name: &str) -> std::io::Result<Child> {
    let log = std::fs::File::create(crate::store::store_path().with_file_name(log_name))?;
    let mut cmd = Command::new("/bin/sh");
    cmd.args(["-c", &tied(command)])
        .envs(env.iter().copied())
        // Kept open in the Child: closing it is the "app is gone" signal.
        .stdin(Stdio::piped())
        .stdout(log.try_clone()?)
        .stderr(log)
        // Own process group: stopping it also stops uv's python and the worker's job processes.
        .process_group(0);
    if let Some(cwd) = cwd.filter(|c| !c.is_empty()) {
        cmd.current_dir(cwd);
    }
    cmd.spawn()
}

fn kill(child: Child) {
    std::thread::spawn(move || kill_now(child));
}

/// TERM to its process group, KILL 2 s later; returns once all of it is gone. The whole group, not
/// only its shell: a server draining its calls still answers on the port and would pass for one
/// already running.
fn kill_now(mut child: Child) {
    let pgid = format!("-{}", child.id());
    let signal = |sig: &str| Command::new("kill").args([sig, "--", &pgid]).stderr(Stdio::null()).status().is_ok_and(|s| s.success());
    signal("-TERM");
    std::thread::sleep(Duration::from_secs(2));
    signal("-KILL");
    let _ = child.wait();
    for _ in 0..50 {
        if !signal("-0") {
            return;
        }
        std::thread::sleep(Duration::from_millis(20));
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn chosen_needs_name_and_command() {
        let lk = json!({ "agentName": "eurus", "voiceAgents": [
            { "name": "otro", "cwd": "", "command": "x" },
            { "name": "eurus", "cwd": "~/a", "command": "uv run eurus dev" },
        ]});
        assert_eq!(chosen(&lk).unwrap()["cwd"], "~/a");
        assert!(chosen(&json!({ "agentName": "", "voiceAgents": lk["voiceAgents"] })).is_none());
        assert!(chosen(&json!({ "agentName": "eurus", "voiceAgents": [{ "name": "eurus", "command": " " }] })).is_none());
    }

    #[test]
    fn registered_is_the_last_word_of_the_log() {
        let (up, down) = ("registered worker {}\n", "failed to connect to livekit, retrying in 2s\n");
        assert!(!registered(""));
        assert!(!registered(down));
        assert!(registered(&format!("{down}{up}")));
        assert!(!registered(&format!("{up}{down}")));
    }

    #[test]
    fn reachable_reads_host_and_port_from_the_url() {
        let listener = std::net::TcpListener::bind("127.0.0.1:0").unwrap();
        let port = listener.local_addr().unwrap().port();
        assert!(reachable(&format!("ws://127.0.0.1:{port}")));
        assert!(reachable(&format!("ws://127.0.0.1:{port}/rtc")));
        // Port 1, not the dropped ephemeral one: connecting to that can hit itself (simultaneous open).
        assert!(!reachable("ws://127.0.0.1:1"));
        assert!(!reachable(""));
    }

    /// One that ignores TERM (an agent draining its call) is killed 3 s later.
    #[test]
    fn tied_process_that_ignores_term_is_killed() {
        let mut child = Command::new("/bin/sh").args(["-c", &tied("trap '' TERM; sleep 30; sleep 30")])
            .stdin(Stdio::piped()).process_group(0).spawn().unwrap();
        std::thread::sleep(Duration::from_millis(300));
        drop(child.stdin.take());
        std::thread::sleep(Duration::from_millis(4500));
        let _ = child.try_wait();
        let group = Command::new("pgrep").args(["-g", &child.id().to_string()]).output().unwrap();
        assert!(group.stdout.is_empty(), "something outlived the app");
    }

    /// Restarting from Settings: nothing of the old one is left when the new one starts.
    #[test]
    fn kill_now_returns_with_the_whole_group_gone() {
        let child = Command::new("/bin/sh").args(["-c", &tied("trap '' TERM; sleep 30; sleep 30")])
            .stdin(Stdio::piped()).process_group(0).spawn().unwrap();
        let pgid = child.id().to_string();
        std::thread::sleep(Duration::from_millis(300));
        kill_now(child);
        let group = Command::new("pgrep").args(["-g", &pgid]).output().unwrap();
        assert!(group.stdout.is_empty(), "something outlived the restart");
    }

    /// Closing the app's pipe (as a crash would) takes the command down; `agent_running` sees it before.
    #[test]
    fn tied_process_dies_with_its_pipe() {
        let dir = std::env::temp_dir().canonicalize().unwrap();
        let marker = format!("sleep 3{}", std::process::id() % 1000);
        let mut child = Command::new("/bin/sh").args(["-c", &tied(&marker)]).current_dir(&dir)
            .stdin(Stdio::piped()).process_group(0).spawn().unwrap();
        std::thread::sleep(Duration::from_millis(300));
        assert!(agent_running(&json!({ "command": marker, "cwd": dir.to_str().unwrap() })));
        drop(child.stdin.take());
        let gone = (0..30).any(|_| {
            std::thread::sleep(Duration::from_millis(100));
            matches!(child.try_wait(), Ok(Some(_)))
        });
        assert!(gone, "the wrapper outlived its pipe");
        std::thread::sleep(Duration::from_millis(200));
        assert!(!agent_running(&json!({ "command": marker, "cwd": dir.to_str().unwrap() })));
    }
}
