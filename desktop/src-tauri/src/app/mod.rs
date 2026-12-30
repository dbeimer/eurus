//! The Eurus backend.
//!
//! Like Node's event loop, all state lives on the main thread: handlers get `&mut State` there,
//! and slow work (agents, git, files) runs on tokio and comes back with `on_main`/`main`.

pub mod airpods;
pub mod apps;
pub mod canvas;
pub mod confirm;
pub mod content;
pub mod core_link;
pub mod desktop_state;
pub mod file_search;
pub mod finder;
pub mod ipc;
pub mod menu;
pub mod notice;
pub mod sessions;
pub mod shortcut;
pub mod update;
pub mod windows;

use crate::host::{self, Rect};
use crate::store;
use serde_json::{json, Value};
use std::collections::{HashMap, HashSet};
use std::sync::Mutex;
use tauri::{AppHandle, Manager};
use tokio::sync::oneshot;

pub const IS_MAC: bool = cfg!(target_os = "macos");

// ── State ───────────────────────────────────────────────────────────────────

pub type Resolver = Box<dyn FnOnce(Option<String>) + Send>;

/// What the desktop knows of a panel's core session (its mirror; the core owns the session).
#[derive(Default)]
pub struct Acp {
    pub connected: bool,
    pub session_id: Option<String>,
    pub cwd: Option<String>,
    pub profile_name: Option<String>,
    pub commands: Vec<Value>,
    pub busy: bool,
    pub plan: Option<Value>,
    pub last_stop_reason: Value,
    pub failed: bool,
    pub options: Option<Value>,
    pub attached: bool,
    pub renderer_ready: bool,
}

impl Acp {
    pub fn connected(&self) -> bool {
        self.connected
    }
}

pub struct Panel {
    /// panelData: what `panel:get-data` hands the renderer.
    pub data: Value,
    pub acp: Option<Acp>,
    /// Shown with focus once its renderer loads (unless hidden).
    pub steal_focus: bool,
    /// The core already ended its session: closing the window must not end it again.
    pub ended: bool,
}

pub struct ContentEntry {
    pub data: Value,
    pub watchers: Vec<notify::RecommendedWatcher>,
}

/// The window layer (port of windowLayer.js): every window Eurus can address, in opening order.
#[derive(Default)]
pub struct Layer {
    pub epoch: u128,
    pub rev: u64,
    pub entries: Vec<(String, LayerEntry)>,
    pub mru: Vec<String>,
}

pub struct LayerEntry {
    pub kind: String,
    pub label: String,
    pub title: String,
    pub maximized: bool,
}

#[derive(Default)]
pub struct State {
    pub assistant_state: String,
    pub voice_state: String,
    pub clipboard: Vec<Value>,
    /// Outside agents the user let use Eurus' ears and voice, until the app closes.
    pub voice_clients: std::collections::HashSet<String>,
    /// The Eurus transcript the orb shows (restore-desktop-state), newest last, at most 50.
    pub messages: Vec<Value>,
    pub quitting: bool,
    pub resume_next: bool,
    /// The last LiveKit room and identity handed to the orb.
    pub room: Option<(String, String)>,
    /// The call a self-relaunch left open: the first connection goes back to it.
    pub rejoin: Option<(String, String)>,
    /// `{ status, error }` as the orb last reported its LiveKit room.
    pub livekit_status: Value,
    /// `{ tools, enabled }` as the orb last reported the shared tools (add-shared-client-tools).
    pub shared_tools: Value,
    pub pending_mic: Option<String>,
    pub capture_from: Option<i32>,
    pub current_cwd: String,
    pub bridge_port: Option<u16>,
    /// Windows whose renderer connected at least once.
    pub loaded: HashSet<String>,
    /// Windows pinned to every Space.
    pub pinned: HashSet<String>,
    pub last_input_position: Option<(f64, f64)>,
    /// The compact view's bounds when it opened as the normal window; it comes back to them.
    pub compact_bounds: Option<crate::host::Rect>,
    pub called_bar: Option<windows::CalledBar>,
    pub halos: Vec<String>,

    pub panels: HashMap<String, Panel>,
    pub panel_order: Vec<String>,
    pub active_chat_panel: Option<String>,
    pub default_assistant: Option<String>,
    /// The core's session list (`list`), as of its last `sessions` event.
    pub core_sessions: Vec<Value>,
    /// Panel turns waiting for their end (`acp:sendMessage` resolves then), by turnId.
    pub turn_waiters: HashMap<String, oneshot::Sender<Value>>,
    /// Window bounds of restored panels whose session has not come from the core yet.
    pub saved_bounds: HashMap<String, Value>,

    pub contents: HashMap<String, ContentEntry>,
    pub content_order: Vec<String>,
    pub content_counter: u64,
    pub active_content: Option<String>,
    pub editor_contexts: HashMap<String, Value>,
    /// Commands sent to a content window (`content::window_command`), waiting for its answer.
    pub window_requests: HashMap<u64, oneshot::Sender<Value>>,
    pub window_seq: u64,

    pub confirmation_queue: Vec<Value>,
    /// The main window's chat is in view: question cards go there (`confirm.rs`).
    pub chat_surface: bool,
    /// Sessions whose panel is in view → its window: their questions are answered there.
    pub panels_in_view: HashMap<String, String>,
    pub confirmation_lookup: HashMap<String, Resolver>,
    pub voice_agent_active: bool,
    /// Agent file edits shown as a diff card: core requestId → panel.
    pub pending_edits: HashMap<String, String>,
    /// Keys of the desktop notifications Eurus left pending (cleared when `input` is focused).
    pub notice_keys: Vec<String>,
    pub notice_replies: HashMap<u64, oneshot::Sender<Value>>,
    pub notice_seq: u64,

    pub git_subs: HashMap<String, String>,
    pub layer: Layer,
    pub last_snapshot: Option<Value>,
    /// The app the user has in front and its focused window's title, told to Eurus as
    /// `eurus.state.place`.
    pub place: Option<(String, Option<String>)>,
    /// Panels shown as boxes in the `agents` window instead of their own native window.
    pub hosted: HashSet<String>,
    /// The session shown in the main window's conversation: one more viewer (`view-<id>`) of it.
    pub viewing: Option<String>,
    /// The session Eurus is bridged to, as Eurus last published it.
    pub bridge_session: Option<String>,
    pub chat_counter: u64,
}

pub struct Core(pub Mutex<State>);

// ── Main-thread access ──────────────────────────────────────────────────────

/// Runs `f` with the state on the main thread (later, never re-entrantly).
pub fn on_main(app: &AppHandle, f: impl FnOnce(&AppHandle, &mut State) + Send + 'static) {
    let app2 = app.clone();
    let _ = app.run_on_main_thread(move || run_locked(&app2, f));
}

fn run_locked(app: &AppHandle, f: impl FnOnce(&AppHandle, &mut State) + Send + 'static) {
    let core = app.state::<Core>();
    let guard = core.0.try_lock();
    match guard {
        Ok(mut st) => f(app, &mut st),
        // Re-entered from a native callback while a handler holds the state: go again later.
        // Hop off the main thread first: there, run_on_main_thread runs `f` inline (endless recursion).
        Err(_) => {
            let app = app.clone();
            spawn(async move { on_main(&app, f) });
        }
    }
}

/// `on_main` with a result, for async code.
pub async fn main<R: Send + 'static>(app: &AppHandle, f: impl FnOnce(&AppHandle, &mut State) -> R + Send + 'static) -> R {
    let (tx, rx) = oneshot::channel();
    on_main(app, move |app, st| {
        let _ = tx.send(f(app, st));
    });
    rx.await.expect("main thread gone")
}

/// Runs `f` now when the state is free (a command on the main thread), else later.
pub fn now_or_later(app: &AppHandle, f: impl FnOnce(&AppHandle, &mut State) + Send + 'static) {
    run_locked(app, f)
}

pub fn spawn(fut: impl std::future::Future<Output = ()> + Send + 'static) {
    tauri::async_runtime::spawn(fut);
}

// ── Helpers ─────────────────────────────────────────────────────────────────

pub fn emit(app: &AppHandle, label: &str, channel: &str, args: Vec<Value>) {
    host::emit(app, label, channel, args);
}

pub fn broadcast(app: &AppHandle, channel: &str, args: Vec<Value>) {
    for label in app.webview_windows().into_keys() {
        host::emit(app, &label, channel, args.clone());
    }
}

pub fn now_ms() -> u128 {
    std::time::SystemTime::now().duration_since(std::time::UNIX_EPOCH).map(|d| d.as_millis()).unwrap_or(0)
}

/// `Math.random().toString(36).slice(2, 2 + n)`.
pub fn rand36(n: usize) -> String {
    const D: &[u8] = b"0123456789abcdefghijklmnopqrstuvwxyz";
    (0..n).map(|_| D[fastrand::usize(..36)] as char).collect()
}

pub fn home() -> String {
    std::env::var("HOME").unwrap_or_default()
}

/// `~` expansion and absolute path.
pub fn resolve_path(p: Option<&str>) -> Option<String> {
    let p = p.filter(|p| !p.is_empty())?;
    let expanded = match p.strip_prefix('~') {
        Some(rest) => format!("{}{}", home(), rest),
        None => p.to_string(),
    };
    let path = std::path::Path::new(&expanded);
    let abs = if path.is_absolute() { path.to_path_buf() } else { std::env::current_dir().unwrap_or_default().join(path) };
    Some(normalize(&abs))
}

fn normalize(p: &std::path::Path) -> String {
    let mut out = std::path::PathBuf::new();
    for c in p.components() {
        match c {
            std::path::Component::ParentDir => { out.pop(); }
            std::path::Component::CurDir => {}
            other => out.push(other),
        }
    }
    out.to_string_lossy().to_string()
}

pub fn basename(p: &str) -> String {
    std::path::Path::new(p).file_name().and_then(|n| n.to_str()).unwrap_or("").to_string()
}

/// After a store write that listeners care about.
pub fn store_changed(app: &AppHandle, n: store::Notify) {
    if n == store::Notify::Changed {
        broadcast(app, "config:changed", vec![]);
    }
}

/// The orb is in a LiveKit room.
pub fn in_call(app: &AppHandle) -> bool {
    app.state::<Core>().0.lock().unwrap().livekit_status["status"] == "connected"
}

pub fn livekit_command(app: &AppHandle, st: &mut State, action: &str) {
    if win(app, "input").is_some() {
        st.resume_next = action == "reconnect";
        emit(app, "input", "livekit:command", vec![json!(action)]);
    }
}

pub fn panel_label(id: &str) -> String {
    format!("panel-{id}")
}

/// The session as seen in the main window, next to whatever panel it has.
pub fn view_label(id: &str) -> String {
    format!("view-{id}")
}

pub fn win(app: &AppHandle, label: &str) -> Option<tauri::WebviewWindow> {
    app.get_webview_window(label)
}

/// The session's panel is open: its own window or a box in the `agents` window.
pub fn panel_open(app: &AppHandle, st: &State, id: &str) -> bool {
    st.hosted.contains(id) || win(app, &panel_label(id)).is_some()
}

/// The label a call counts as coming from: a box in `agents` speaks as its own panel, and the
/// session shown in the main window as its view.
pub fn caller_label(st: &State, window: &str, as_label: Option<&str>) -> String {
    match as_label {
        Some(l) if window == "agents" && l.strip_prefix("panel-").map_or(false, |id| st.hosted.contains(id)) => l.to_string(),
        Some(l) if window == "input" && l.starts_with("view-") => l.to_string(),
        _ => window.to_string(),
    }
}

pub fn visible(app: &AppHandle, label: &str) -> bool {
    win(app, label).map_or(false, |w| w.is_visible().unwrap_or(false))
}

pub fn focused(app: &AppHandle, label: &str) -> bool {
    win(app, label).map_or(false, |w| w.is_focused().unwrap_or(false))
}

/// The renderer is loaded and listening.
pub fn ready(st: &State, label: &str) -> bool {
    st.loaded.contains(label)
}

// ── Assistant state broadcast ───────────────────────────────────────────────

pub fn broadcast_state(app: &AppHandle, st: &State) {
    let payload = json!({ "assistantState": st.assistant_state, "voiceState": st.voice_state, "clipboardHistory": st.clipboard });
    let mut targets = vec!["input".to_string(), "agents".to_string()]; // agents: its talk button
    targets.extend(st.halos.iter().cloned());
    for label in targets {
        if win(app, &label).is_some() {
            emit(app, &label, "state:updated", vec![payload.clone()]);
        }
    }
}

pub fn set_assistant_state(app: &AppHandle, st: &mut State, s: &str) {
    st.assistant_state = s.to_string();
    broadcast_state(app, st);
}

/// Content type of a clipboard item.
pub fn detect_content_type(text: &str) -> &'static str {
    use regex::Regex;
    let t = text.trim();
    if t.is_empty() {
        return "text";
    }
    if Regex::new(r"(?i)^https?://\S+$").unwrap().is_match(t) {
        return "url";
    }
    if Regex::new(r"(?i)^(/|~|[A-Z]:\\)\S+").unwrap().is_match(t) && !t.contains(' ') {
        return "path";
    }
    if Regex::new(r"[{}\[\]();]").unwrap().is_match(t)
        && (Regex::new(r"\b(function|const|let|var|import|export|return|class|def|if|for|while)\b").unwrap().is_match(t)
            || Regex::new(r"[=!<>]{2,}|=>|->").unwrap().is_match(t))
    {
        return "code";
    }
    if Regex::new(r"(?i)^#?[0-9a-f]{6}$").unwrap().is_match(t) || Regex::new(r"(?i)^rgb").unwrap().is_match(t) {
        return "color";
    }
    "text"
}

const CLIPS_KEPT: usize = 50;
/// They travel whole to the windows.
const CLIP_IMAGES_KEPT: usize = 10;

/// The newest first and once. In memory only: what is copied is never written to disk.
fn keep_clip(clips: &mut Vec<Value>, item: Value) {
    clips.retain(|i| i["content"] != item["content"]);
    clips.insert(0, item);
    clips.truncate(CLIPS_KEPT);
    let mut images = 0;
    clips.retain(|i| {
        images += usize::from(i["type"] == "image");
        i["type"] != "image" || images <= CLIP_IMAGES_KEPT
    });
}

pub fn on_clipboard(app: &AppHandle, text: String, png: Option<Vec<u8>>) {
    let item = if !text.is_empty() {
        json!({ "type": detect_content_type(&text), "content": text })
    } else if let Some(png) = png {
        json!({ "type": "image", "content": format!("data:image/png;base64,{}", crate::content::b64(&png)) })
    } else {
        return;
    };
    on_main(app, move |app, st| {
        keep_clip(&mut st.clipboard, item);
        broadcast_state(app, st);
    });
}

// ── Setup and lifecycle ─────────────────────────────────────────────────────

fn reset(st: &mut State, resume: bool) {
    let port = st.bridge_port;
    *st = State::default();
    st.assistant_state = "idle".into();
    st.voice_state = "disconnected".into();
    st.current_cwd = home();
    st.resume_next = resume;
    st.layer.epoch = now_ms();
    st.bridge_port = port;
}

pub fn setup(app: &AppHandle) {
    let resume = std::env::args().any(|a| a == "--resume");
    // Every start connects with `resume: true`: the agent's transcript matches the restored one.
    reset(&mut app.state::<Core>().0.lock().unwrap(), true);
    let app2 = app.clone();
    host::watch_pasteboard(move |text, png| on_clipboard(&app2, text, png));
    watch_store(app.clone());
    watch_displays(app.clone());
    watch_place(app.clone());
    register_shortcuts(app);
    airpods::observe(app);
    #[cfg(target_os = "macos")]
    finder::register_services(app);
    let app2 = app.clone();
    spawn(async move {
        let port = crate::bridge::start(app2.clone()).await;
        main(&app2, move |_, st| st.bridge_port = port).await;
        core_link::start(app2.clone()); // the code agents live in the core
        start(app2, resume).await;
    });
}

/// What runs on every start, first launch or self-relaunch. `resume`: a self-relaunch, the
/// voice session comes back by itself.
async fn start(app: AppHandle, resume: bool) {
    let saved = desktop_state::load();
    let messages = saved["messages"].clone();
    main(&app, move |app, st| {
        desktop_state::set_messages(st, &messages);
        set_assistant_state(app, st, "idle");
        if crate::setup::done() {
            windows::create_input(app, st);
        } else {
            windows::create_setup(app, st);
        }
        if store::presentation() == "immersive" {
            windows::apply_presentation(app, st, "immersive");
        }
        // After a self-restart the voice session comes back by itself (mic on → connect →
        // token with resume: true → the agent restores the transcript).
        if resume {
            windows::send_mic(app, st, "on");
        }
    }).await;
    // The core's sessions come back as panels; the default assistant starts if the core has none.
    let app2 = app.clone();
    spawn(async move { sessions::on_core_connected(&app2).await });
    // A self-relaunch finds it running with the same settings and leaves it alone.
    crate::launcher::watch(app.clone());
    let launch = app.clone();
    tauri::async_runtime::spawn_blocking(move || crate::launcher::sync(launch));
    desktop_state::restore(app, saved).await;
}

/// Display added/removed/changed: the halo windows are rebuilt.
// ponytail: polls every 2 s; NSApplicationDidChangeScreenParametersNotification if it lags.
fn watch_displays(app: AppHandle) {
    std::thread::spawn(move || {
        let key = |app: &AppHandle| format!("{:?}", host::displays(app).iter().map(|d| (d.bounds.json(), d.primary)).collect::<Vec<_>>());
        let mut last = key(&app);
        loop {
            std::thread::sleep(std::time::Duration::from_secs(2));
            let now = key(&app);
            if now != last {
                last = now;
                on_main(&app, |app, st| windows::refresh_halos(app, st));
            }
        }
    });
}

/// The app in front, for Eurus to know where the user is (eurus-agent/docs/live-state.md): its
/// name, and the focused window's title when Accessibility is already granted. No model.
// ponytail: polls every second; NSWorkspaceDidActivateApplicationNotification if it lags.
fn watch_place(app: AppHandle) {
    std::thread::spawn(move || loop {
        std::thread::sleep(std::time::Duration::from_secs(1));
        on_main(&app, |app, st| {
            let now = host::frontmost_name()
                .map(|name| (name, host::frontmost_app().and_then(host::window_title)));
            if now.is_some() && now != st.place {
                st.place = now;
                emit(app, "input", "place:changed", vec![place_json(st)]);
            }
        });
    });
}

pub fn place_json(st: &State) -> Value {
    st.place.as_ref().map_or(Value::Null, |(app, window)| json!({ "app": app, "window": window }))
}

/// Polls the settings file: an external edit re-broadcasts `config:changed`.
fn watch_store(app: AppHandle) {
    std::thread::spawn(move || {
        let mut last = store::mtime();
        loop {
            std::thread::sleep(std::time::Duration::from_secs(1));
            let now = store::mtime();
            if now != last {
                last = now;
                broadcast(&app, "config:changed", vec![]);
            }
        }
    });
}

fn bind_shortcut(app: &AppHandle, accel: &str, f: fn(&AppHandle, &mut State)) -> bool {
    use tauri_plugin_global_shortcut::{GlobalShortcutExt, ShortcutState};
    let res = app.global_shortcut().on_shortcut(accel, move |app, _sc, event| {
        if event.state() == ShortcutState::Pressed {
            on_main(app, f);
        }
    });
    if let Err(e) = &res {
        eprintln!("[eurus] atajo {accel}: {e}");
    }
    res.is_ok()
}

fn register_shortcuts(app: &AppHandle) {
    let bind = |accel: &str, f: fn(&AppHandle, &mut State)| { bind_shortcut(app, accel, f); };
    shortcut::bind_all(app);
    bind("CommandOrControl+Shift+Space", |app, st| {
        if !visible(app, "input") {
            windows::show_input(app, st);
            windows::expand_input(app, st);
        } else if windows::input_is_normal(st) {
            windows::collapse_input(app, st);
        } else {
            windows::expand_input(app, st);
        }
    });
    bind("CommandOrControl+Shift+I", |app, st| {
        let next = if store::presentation() == "immersive" { "orb" } else { "immersive" };
        windows::apply_presentation(app, st, next);
    });
    bind("CommandOrControl+Shift+M", |app, st| windows::send_mic(app, st, "toggle"));
    // Text mode on/off: the orb decides (it ends a voice call first), like the mic toggle.
    bind("CommandOrControl+Shift+T", |app, st| {
        if !visible(app, "input") {
            windows::show_input(app, st);
        }
        windows::send_mic(app, st, "text");
    });
    bind("CommandOrControl+Alt+T", |app, st| {
        st.capture_from = host::frontmost_app().or(st.capture_from.take());
        menu::run(app, st, "task");
    });
    bind("CommandOrControl+Shift+R", |app, st| relaunch(app, st));
}

/// Self-restart (Cmd+Shift+R, `restartApp`): save the desktop state, close every window and
/// start again in this same process with `resume`. The agents stay in the core.
/// Staying in this process keeps `tauri dev`'s Vite server alive.
pub fn relaunch(app: &AppHandle, st: &mut State) {
    if st.quitting {
        return;
    }
    desktop_state::flush(app, st); // the windows and sessions to bring back
    st.quitting = true;
    // Read now: the orb reports the room as left while its window closes.
    let rejoin = if st.livekit_status["status"] == "connected" { st.room.clone() } else { None };
    let app = app.clone();
    spawn(async move {
        main(&app, |app, st| {
            for (label, cwd) in st.git_subs.drain() {
                crate::git::unsubscribe(&cwd, &label);
            }
            for w in app.webview_windows().into_values() {
                let _ = w.destroy();
            }
        }).await;
        // Destroying is async: new windows reuse labels (input, settings…), so wait.
        for _ in 0..100 {
            if main(&app, |app, _| app.webview_windows().is_empty()).await {
                break;
            }
            tokio::time::sleep(std::time::Duration::from_millis(20)).await;
        }
        main(&app, move |_, st| {
            reset(st, true);
            st.rejoin = rejoin;
        }).await;
        start(app, true).await;
    });
}

/// Cmd+Q / quit. The code agents live on in the core; a permission left unanswered here stays
/// pending there for another client.
pub fn quit(app: &AppHandle, st: &mut State) {
    if !st.quitting {
        desktop_state::flush(app, st);
    }
    st.quitting = true;
    crate::launcher::stop();
    st.confirmation_lookup.clear();
    st.confirmation_queue.clear();
    app.exit(0);
}

/// macOS dock click / reopen: the orb comes back.
pub fn activate(app: &AppHandle, st: &mut State) {
    windows::show_input(app, st);
}

// ── Window events ───────────────────────────────────────────────────────────

pub fn on_window_event(app: &AppHandle, label: &str, ev: host::WinEvent) {
    let label = label.to_string();
    on_main(app, move |app, st| match ev {
        host::WinEvent::Focus(f) => windows::on_focus(app, st, &label, f),
        // The main window's red light leaves the compact view: a call never goes on unseen.
        host::WinEvent::CloseRequested if label == "input" && windows::input_is_normal(st) => windows::collapse_input(app, st),
        host::WinEvent::CloseRequested => windows::close(app, st, &label),
        host::WinEvent::Destroyed => windows::on_closed(app, st, &label),
        host::WinEvent::Moved => desktop_state::mark_dirty(app, st),
        host::WinEvent::Resized => {
            windows::layer_sync_maximized(app, st, &label);
            desktop_state::mark_dirty(app, st);
        }
    });
}

/// The renderer opened its channel: the window loaded (the first time, it can be shown).
pub fn on_connected(app: &AppHandle, label: &str, reconnect: bool) {
    let label = label.to_string();
    on_main(app, move |app, st| {
        let first = st.loaded.insert(label.clone());
        if reconnect {
            windows::on_reload(app, st, &label);
        }
        windows::on_loaded(app, st, &label, first);
    });
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_box_speaks_as_its_panel_only_from_agents() {
        let mut st = State::default();
        st.hosted.insert("p1".into());
        assert_eq!(caller_label(&st, "agents", Some("panel-p1")), "panel-p1");
        assert_eq!(caller_label(&st, "agents", Some("panel-p2")), "agents"); // not hosted
        assert_eq!(caller_label(&st, "settings", Some("panel-p1")), "settings"); // not the agents window
        assert_eq!(caller_label(&st, "agents", None), "agents");
        assert_eq!(caller_label(&st, "input", Some("view-p2")), "view-p2"); // the main window's view
        assert_eq!(caller_label(&st, "agents", Some("view-p1")), "agents");
    }

    #[test]
    fn clips_are_kept_newest_first_and_once() {
        let mut clips = Vec::new();
        for i in 0..20 {
            keep_clip(&mut clips, json!({ "type": "image", "content": format!("i{i}") }));
        }
        assert_eq!(clips.len(), CLIP_IMAGES_KEPT);
        for i in 0..60 {
            keep_clip(&mut clips, json!({ "type": "text", "content": format!("t{i}") }));
        }
        assert_eq!(clips.len(), CLIPS_KEPT);
        keep_clip(&mut clips, json!({ "type": "text", "content": "t30" }));
        assert_eq!((clips.len(), &clips[0]["content"], &clips[1]["content"]), (CLIPS_KEPT, &json!("t30"), &json!("t59")));
    }

    #[test]
    fn clipboard_kinds_and_paths() {
        assert_eq!(detect_content_type("https://x.dev/a"), "url");
        assert_eq!(detect_content_type("/Users/x/file.txt"), "path");
        assert_eq!(detect_content_type("const a = () => { return 1; }"), "code");
        assert_eq!(detect_content_type("#a1b2c3"), "color");
        assert_eq!(detect_content_type("hola"), "text");
        assert_eq!(resolve_path(Some("/a/b/../c")).unwrap(), "/a/c");
        assert!(resolve_path(Some("~/x")).unwrap().ends_with("/x"));
        assert_eq!(resolve_path(None), None);
    }
}
