//! Windows: the orb (input), halo, confirmation, settings, agents and flows, plus the
//! window layer and the generic window lifecycle.

use super::*;
use crate::host::{self, Rect, WindowSpec};

// The main window (`input`): its normal size (default and minimum) and the compact view's.
const INPUT_NORMAL: (f64, f64) = (760.0, 600.0);
const INPUT_MIN: (f64, f64) = (600.0, 420.0);
const INPUT_COMPACT: (f64, f64) = (560.0, 72.0);
const TITLE_MAX: usize = 80;
const POSITIONS: [&str; 9] = ["center", "left", "right", "top", "bottom", "top-left", "top-right", "bottom-left", "bottom-right"];

/// Settings → Apariencia → Grano, for the windows that draw it natively (host::set_native_grain).
pub fn current_grain() -> f64 {
    store::read()["appearance"]["noiseIntensity"].as_f64().unwrap_or(0.25).clamp(0.0, 1.0)
}

pub fn current_vibrancy() -> Option<String> {
    store::read()["appearance"]["vibrancy"].as_str().filter(|m| *m != "none").map(String::from)
}

/// Creates a window from its spec (hidden until its renderer connects).
pub fn open(app: &AppHandle, spec: WindowSpec) -> Option<tauri::WebviewWindow> {
    let spec = WindowSpec { bounds: host::on_screen(app, spec.bounds.clone()), ..spec };
    match host::create(app, &spec, super::on_window_event) {
        Ok(w) => Some(w),
        Err(e) => {
            eprintln!("[eurus] ventana {}: {e}", spec.label);
            None
        }
    }
}

/// Shows a user-managed window on the Space the user is on (unless pinned).
pub fn show_here(app: &AppHandle, st: &mut State, label: &str, focus: bool) {
    if let Some(w) = win(app, label) {
        host::show_here(&w, st.pinned.contains(label), focus);
        track_show(app, st, label);
        desktop_state::mark_dirty(app, st); // `agents` is not in the layer
    }
}

pub fn input_show_inactive(app: &AppHandle) {
    if let Some(w) = win(app, "input") {
        host::show_inactive(&w);
    }
}

fn centered(app: &AppHandle, w: f64, h: f64) -> Rect {
    let b = host::primary_display(app).bounds;
    Rect { x: (b.x + (b.width - w) / 2.0).round(), y: (b.y + (b.height - h) / 2.0).round(), width: w, height: h }
}

/// Saved bounds of an app window, else centered at the default size.
fn saved_or_centered(app: &AppHandle, key: &str, w: f64, h: f64, keep_size: bool) -> Rect {
    let c = centered(app, w, h);
    match store::window_position(key) {
        Some(s) => Rect {
            x: s["x"].as_f64().unwrap_or(c.x),
            y: s["y"].as_f64().unwrap_or(c.y),
            width: if keep_size { s["width"].as_f64().unwrap_or(w) } else { w },
            height: if keep_size { s["height"].as_f64().unwrap_or(h) } else { h },
        },
        None => c,
    }
}

// ── Input (the main window: normal and compact) ─────────────────────────────────────────────────────────

pub fn create_input(app: &AppHandle, st: &mut State) {
    if let Some(w) = win(app, "input") {
        let _ = w.set_focus();
        return;
    }
    let b = host::primary_display(app).bounds;
    let saved = st.last_input_position.or_else(|| store::window_position("input").and_then(|p| Some((p["x"].as_f64()?, p["y"].as_f64()?))));
    let (x, y) = saved.unwrap_or((b.x + 24.0, b.y + b.height - INPUT_COMPACT.1 - 100.0));
    let mut spec = WindowSpec::new("input", "window=input", Rect { x, y, width: INPUT_COMPACT.0, height: INPUT_COMPACT.1 });
    spec.title = "Eurus".into();
    spec.panel = IS_MAC;
    spec.skip_taskbar = false;
    spec.resizable = false;
    spec.vibrancy = current_vibrancy();
    spec.native_titlebar = true; // the normal window's lights; the compact view hides them
    let Some(w) = open(app, spec) else { return };
    host::set_lights(&w, false);
    let _ = w.set_minimizable(false); // the compact view is how it minimizes
    if IS_MAC && store::read()["pinnedWindows"]["input"] == true {
        float_input(&w, true);
        st.pinned.insert("input".into());
    }
    // It opens in the view it was left in (the normal one the first time): grown before its
    // renderer loads (it is shown then), so the compact view never flashes first.
    if store::window_position("input").map_or(true, |p| p["compact"] != true) {
        expand_input(app, st);
    }
}

fn float_input(w: &tauri::WebviewWindow, on: bool) {
    host::set_pinned(w, on, true);
    host::set_always_on_top(w, on, "floating");
}

/// The view the window is in, for the next start.
fn save_view(compact: bool) {
    let mut p = store::window_position("input").unwrap_or_else(|| json!({}));
    if p["compact"] != compact {
        p["compact"] = json!(compact);
        store::save_window_position("input", p);
    }
}

/// The compact view's height follows its content (more lines, attachments, the `/` menu).
pub fn fit_compact(app: &AppHandle, st: &State, height: f64) {
    let Some(b) = win(app, "input").and_then(|w| host::bounds(&w)) else { return };
    let height = height.clamp(INPUT_COMPACT.1, INPUT_NORMAL.1);
    if !input_is_normal(st) && (b.height - height).abs() >= 1.0 {
        resize_input_anchored(app, b.width, height);
    }
}

/// Resize keeping the bottom edge put: growing goes upward; without room above or on the right
/// it slides just enough to stay on screen.
fn resize_input_anchored(app: &AppHandle, width: f64, height: f64) {
    let Some(w) = win(app, "input") else { return };
    let Some(b) = host::bounds(&w) else { return };
    let area = host::display_matching(app, &b).work_area;
    let (x, y) = anchored(&b, &area, width, height);
    host::set_bounds(&w, &Rect { x, y, width, height });
}

fn anchored(b: &Rect, area: &Rect, width: f64, height: f64) -> (f64, f64) {
    let x = b.x.min(area.x + area.width - width).max(area.x);
    let y = (b.y - (height - b.height)).max(area.y);
    (x, y)
}

/// The normal window: the conversation with the text box or the voice bar, and its sidebar.
/// Native lights, resizable; it comes back with the size the user left it at.
pub fn expand_input(app: &AppHandle, st: &mut State) {
    let Some(w) = win(app, "input") else { return };
    let moved_from = release_bar(app, st).and_then(|called| called.moved_from);
    if !input_is_normal(st) {
        st.compact_bounds = moved_from.or_else(|| host::bounds(&w));
        let (width, height) = input_size();
        resize_input_anchored(app, width, height);
        let _ = w.set_min_size(Some(tauri::LogicalSize::new(INPUT_MIN.0, INPUT_MIN.1)));
        let _ = w.set_resizable(true);
        host::set_lights(&w, true);
    }
    set_assistant_state(app, st, "listening");
    save_view(false);
}

/// The compact view, also what closing the normal window leaves: the call goes on in it.
pub fn collapse_input(app: &AppHandle, st: &mut State) {
    let Some(w) = win(app, "input") else { return };
    if input_is_normal(st) {
        save_input(app, st);
        host::set_lights(&w, false);
        let _ = w.set_resizable(false);
        let _ = w.set_min_size(None::<tauri::LogicalSize<f64>>);
        match st.compact_bounds.take() {
            Some(r) => host::set_bounds(&w, &host::on_screen(app, r)), // the place it had
            None => resize_input_anchored(app, INPUT_COMPACT.0, INPUT_COMPACT.1),
        }
    }
    set_assistant_state(app, st, "idle");
    save_view(true);
}

pub fn input_is_normal(st: &State) -> bool {
    st.assistant_state == "listening"
}

/// The normal window's size, as the user left it.
fn input_size() -> (f64, f64) {
    let s = store::window_position("input").unwrap_or_default();
    let side = |key: &str, default: f64, min: f64| s[key].as_f64().unwrap_or(default).max(min);
    (side("width", INPUT_NORMAL.0, INPUT_MIN.0), side("height", INPUT_NORMAL.1, INPUT_MIN.1))
}

/// Saves where the window is (as the compact view's place: both share the bottom-left corner,
/// and it is the one created on start) and the normal window's size.
fn save_input(app: &AppHandle, st: &mut State) {
    let Some(b) = win(app, "input").and_then(|w| host::bounds(&w)) else { return };
    let (width, height) = if input_is_normal(st) { (b.width, b.height) } else { input_size() };
    let y = b.y + b.height - INPUT_COMPACT.1;
    st.last_input_position = Some((b.x, y));
    store::save_window_position("input", json!({ "x": b.x, "y": y, "width": width, "height": height, "compact": !input_is_normal(st) }));
}

pub fn show_input(app: &AppHandle, st: &mut State) {
    if win(app, "input").is_none() {
        set_assistant_state(app, st, "idle");
        create_input(app, st);
    } else {
        show_here(app, st, "input", true);
    }
}

#[derive(Clone)]
pub struct CalledBar {
    /// Brought by the voice shortcut: it stays until the call ends.
    call: bool,
    /// The text box, with the keyboard.
    typing: bool,
    keyboard_from: Option<i32>,
    was_hidden: bool,
    normal_bounds: Option<Rect>,
    moved_from: Option<Rect>,
}

pub fn call_bar(app: &AppHandle, st: &mut State) {
    let on_it = focused(app, "input");
    if on_it && bar_typing(st) {
        return end_bar(app, st, "back");
    }
    let Some(w) = win(app, "input") else { return show_input(app, st) };
    let keyboard_from = host::frontmost_app().or(st.capture_from.take());
    bring_bar(app, st, &w, keyboard_from);
    if let Some(called) = &mut st.called_bar {
        called.typing = true;
        if !on_it {
            called.keyboard_from = keyboard_from;
        }
    }
    host::show(&w, true);
    emit(app, "input", "bar:called", vec![json!(true)]);
}

/// The compact view over every app, on the display with the cursor. Not shown yet.
fn bring_bar(app: &AppHandle, st: &mut State, w: &tauri::WebviewWindow, keyboard_from: Option<i32>) {
    let was_hidden = !visible(app, "input");
    let normal_bounds = host::bounds(w).filter(|_| input_is_normal(st));
    let bar = st.compact_bounds.clone().filter(|_| normal_bounds.is_some()).or_else(|| host::bounds(w));
    if normal_bounds.is_some() {
        collapse_input(app, st);
    }
    let elsewhere = bar.as_ref().zip(host::display_with_cursor(app)).and_then(|(bar, display)| bar_on(&display, bar));
    if let Some(place) = &elsewhere {
        host::set_bounds(w, place);
    }
    let moved_from = bar.filter(|_| elsewhere.is_some());
    match &mut st.called_bar {
        Some(called) => called.moved_from = called.moved_from.take().or(moved_from),
        None => st.called_bar = Some(CalledBar { call: false, typing: false, keyboard_from, was_hidden, normal_bounds, moved_from }),
    }
    if !st.pinned.contains("input") {
        float_input(w, true);
    }
}

fn bar_on(display: &host::Display, bar: &Rect) -> Option<Rect> {
    if display.bounds.contains(bar.x + bar.width / 2.0, bar.y + bar.height / 2.0) {
        return None;
    }
    let area = &display.work_area;
    Some(Rect {
        x: (area.x + (area.width - INPUT_COMPACT.0) / 2.0).round(),
        y: (area.y + area.height * 0.6).round(),
        width: INPUT_COMPACT.0,
        height: INPUT_COMPACT.1,
    })
}

#[derive(Debug, PartialEq)]
enum Ending {
    Stay,
    /// From the text box back to the voice bar.
    Voice,
    Close,
}

fn ending(call: bool, typing: bool, how: &str) -> Ending {
    match (call, typing, how) {
        (_, _, "answer") => Ending::Close,
        (true, false, "hungup") => Ending::Close,
        (_, _, "hungup") => Ending::Stay,
        (true, true, _) => Ending::Voice,
        (true, false, _) => Ending::Stay,
        (false, _, _) => Ending::Close,
    }
}

/// `how`: "back" (the keyboard returns to its app), "answer" (to the normal window), "left",
/// "opened" (another app has the keyboard) or "hungup".
pub fn end_bar(app: &AppHandle, st: &mut State, how: &str) {
    let (Some(called), Some(w)) = (st.called_bar.clone(), win(app, "input")) else { return };
    match ending(called.call, called.typing, how) {
        Ending::Stay => {
            if let Some(bar) = st.called_bar.as_mut().filter(|_| how == "hungup") {
                bar.call = false;
            }
            return;
        }
        Ending::Voice => return to_voice(app, st, how == "back"),
        Ending::Close => {}
    }
    let give_back = how == "back" || (how == "hungup" && focused(app, "input"));
    if how == "answer" {
        expand_input(app, st);
        let _ = w.set_focus();
        return;
    }
    if let Some(bounds) = &called.normal_bounds {
        expand_input(app, st);
        host::set_bounds(&w, bounds);
    } else {
        release_bar(app, st);
        if let Some(bounds) = &called.moved_from {
            host::set_bounds(&w, bounds);
        }
    }
    if called.was_hidden {
        let _ = w.hide();
    }
    if let Some(pid) = called.keyboard_from.filter(|_| give_back) {
        host::activate_app(pid);
    }
}

pub fn bar_typing(st: &State) -> bool {
    st.called_bar.as_ref().is_some_and(|called| called.typing)
}

fn release_bar(app: &AppHandle, st: &mut State) -> Option<CalledBar> {
    let called = st.called_bar.take()?;
    if let Some(w) = win(app, "input").filter(|_| !st.pinned.contains("input")) {
        float_input(&w, false);
    }
    emit(app, "input", "bar:called", vec![json!(false)]);
    Some(called)
}

/// The called text box becomes the voice bar, in the same place.
fn to_voice(app: &AppHandle, st: &mut State, give_back: bool) {
    let Some(called) = &mut st.called_bar else { return };
    called.call = true;
    called.typing = false;
    let keyboard_from = called.keyboard_from.filter(|_| give_back);
    emit(app, "input", "bar:called", vec![json!(false)]);
    if let Some(pid) = keyboard_from {
        host::activate_app(pid);
    }
}

/// To talk right now, from any app and without taking its keyboard: brings the voice bar and opens
/// the call, or in it turns the mic on and wakes Eurus. From the window itself, it stays as it is.
pub fn talk(app: &AppHandle, st: &mut State) {
    match win(app, "input") {
        None => create_input(app, st),
        Some(_) if bar_typing(st) => to_voice(app, st, true),
        Some(_) if focused(app, "input") => {}
        Some(_) if !visible(app, "input") && store::presentation() == "immersive" => {}
        Some(w) => {
            bring_bar(app, st, &w, host::frontmost_app());
            if let Some(called) = &mut st.called_bar {
                called.call = true;
            }
            host::show_inactive(&w);
        }
    }
    send_mic(app, st, "talk");
}

/// Mic control while the orb may be hidden: "on" | "toggle". Kept until the orb has loaded.
pub fn send_mic(app: &AppHandle, st: &mut State, action: &str) {
    if win(app, "input").is_none() {
        return;
    }
    if !ready(st, "input") {
        st.pending_mic = Some(action.to_string());
        return;
    }
    emit(app, "input", "input:mic", vec![json!(action)]);
}

// ── Halo (immersive presentation) ───────────────────────────────────────────

pub fn create_halos(app: &AppHandle, st: &mut State) {
    destroy_halos(app, st);
    for (i, d) in host::displays(app).into_iter().enumerate() {
        let label = format!("halo-{i}");
        let mut spec = WindowSpec::new(&label, "window=halo", d.bounds.clone());
        spec.focusable = false;
        spec.resizable = false;
        spec.shadow = false;
        spec.always_on_top = true;
        spec.panel = IS_MAC;
        // The halo spans the whole display: no on_screen clamp needed, create directly.
        let Ok(w) = host::create(app, &spec, super::on_window_event) else { continue };
        host::set_always_on_top(&w, true, "screen-saver");
        host::set_pinned(&w, true, true);
        let _ = w.set_ignore_cursor_events(true);
        st.pinned.insert(label.clone());
        st.halos.push(label);
    }
}

pub fn destroy_halos(app: &AppHandle, st: &mut State) {
    for label in std::mem::take(&mut st.halos) {
        if let Some(w) = win(app, &label) {
            let _ = w.destroy();
        }
    }
}

pub fn refresh_halos(app: &AppHandle, st: &mut State) {
    if !st.halos.is_empty() {
        create_halos(app, st);
    }
}

pub fn apply_presentation(app: &AppHandle, st: &mut State, mode: &str) -> Value {
    if mode != "orb" && mode != "immersive" {
        return json!({ "ok": false, "code": "invalid_mode" });
    }
    store::set_presentation(mode);
    if mode == "immersive" {
        create_halos(app, st);
        if let Some(w) = win(app, "input") {
            let _ = w.hide();
        }
        send_mic(app, st, "on"); // the halo is a listening signal: start listening
    } else {
        destroy_halos(app, st);
        show_input(app, st);
    }
    broadcast(app, "presentation:changed", vec![json!(mode)]);
    json!({ "ok": true, "code": "presentation_set" })
}

// ── Confirmation window ─────────────────────────────────────────────────────

pub fn create_confirmation(app: &AppHandle) {
    if win(app, "confirmation").is_some() {
        return;
    }
    let mut spec = WindowSpec::new("confirmation", "window=confirmation", centered(app, 440.0, 260.0));
    spec.always_on_top = true;
    spec.resizable = false;
    spec.vibrancy = current_vibrancy();
    if let Some(w) = open(app, spec) {
        host::set_always_on_top(&w, true, "screen-saver");
    }
}

// ── App windows (settings, agents, flows) ───────────────────────────────────

fn open_app_window(app: &AppHandle, st: &mut State, label: &str, query: &str, key: &str, size: (f64, f64), min: (f64, f64), keep_size: bool) -> bool {
    if win(app, label).is_some() {
        show_here(app, st, label, true);
        return false;
    }
    let mut spec = WindowSpec::new(label, query, saved_or_centered(app, key, size.0, size.1, keep_size));
    spec.min = Some(min);
    spec.vibrancy = current_vibrancy();
    spec.native_titlebar = true;
    open(app, spec);
    true
}

pub fn create_settings(app: &AppHandle, st: &mut State) {
    open_app_window(app, st, "settings", "window=settings", "settings", (860.0, 620.0), (640.0, 440.0), true);
}

/// First-run setup: requirements, then the voice pipeline block by block (`setup.rs`).
pub fn create_setup(app: &AppHandle, st: &mut State) {
    open_app_window(app, st, "setup", "window=setup", "setup", (1040.0, 680.0), (860.0, 560.0), false);
}

/// Shows the multi-agent window (creating it if needed). `focus` false = without taking focus.
pub fn show_agents(app: &AppHandle, st: &mut State, focus: bool) {
    if win(app, "agents").is_some() {
        if focus || !visible(app, "agents") {
            show_here(app, st, "agents", focus);
            sessions::notify_panels_changed(app);
        }
        return;
    }
    open_app_window(app, st, "agents", "window=agents", "agents", (1100.0, 720.0), (720.0, 480.0), true);
}

/// The «Flujos» window (add-agent-flows D10): one instance; `flow`/`run` select inside it.
pub fn create_flows(app: &AppHandle, st: &mut State, flow: Option<String>, run: Option<String>) {
    let mut query = "window=flows".to_string();
    for (k, v) in [("flow", &flow), ("run", &run)] {
        if let Some(v) = v {
            query.push_str(&format!("&{k}={}", urlencode(v)));
        }
    }
    let created = open_app_window(app, st, "flows", &query, "flows", (1100.0, 720.0), (720.0, 480.0), true);
    if !created && (flow.is_some() || run.is_some()) {
        emit(app, "flows", "flows:select", vec![json!({ "flow": flow, "run": run })]);
    }
}

/// The «Contexto en vivo» window: the current conversation's tools, skills, prompt and log,
/// fed by `context:event`.
pub fn create_context(app: &AppHandle, st: &mut State) {
    open_app_window(app, st, "context", "window=context", "context", (1100.0, 720.0), (720.0, 480.0), true);
}

fn urlencode(s: &str) -> String {
    s.bytes().map(|b| match b {
        b'A'..=b'Z' | b'a'..=b'z' | b'0'..=b'9' | b'-' | b'_' | b'.' | b'~' => (b as char).to_string(),
        _ => format!("%{b:02X}"),
    }).collect()
}

/// The singletons the agent's window tools can list, show and close.
pub const APP_WINDOWS: [(&str, &str); 5] = [("agents", "Agentes"), ("flows", "Flujos"), ("context", "Contexto en vivo"), ("settings", "Ajustes"), ("setup", "Configuración inicial")];

pub fn open_app_window_by_id(app: &AppHandle, st: &mut State, id: &str) -> bool {
    match id {
        "agents" => show_agents(app, st, true),
        "flows" => create_flows(app, st, None, None),
        "context" => create_context(app, st),
        // Not a window: the main one, with its sidebar (the history) open.
        "conversations" => {
            show_input(app, st);
            expand_input(app, st);
            emit(app, "input", "sidebar:open", vec![]);
        }
        "settings" => create_settings(app, st),
        "setup" => create_setup(app, st),
        _ => return false,
    }
    true
}

pub fn apply_vibrancy_to_all(app: &AppHandle) {
    let mode = current_vibrancy();
    for (label, w) in app.webview_windows() {
        if label.starts_with("halo-") {
            continue;
        }
        host::set_vibrancy(&w, mode.as_deref());
        host::set_native_grain(&w, current_grain()); // keep it over the new glass view
    }
}

/// Settings → Apariencia → Grano changed: every window's native grain (not the halo's).
pub fn apply_grain_to_all(app: &AppHandle) {
    let grain = current_grain();
    for (label, w) in app.webview_windows() {
        if !label.starts_with("halo-") {
            host::set_native_grain(&w, grain);
        }
    }
}

// ── Lifecycle ───────────────────────────────────────────────────────────────

/// The renderer loaded (`first` = first load, the window can be shown).
pub fn on_loaded(app: &AppHandle, st: &mut State, label: &str, first: bool) {
    if label == "input" {
        if first {
            if let Some(w) = win(app, "input") {
                host::show(&w, false);
            }
        }
        if let Some(action) = st.pending_mic.take() {
            // React mounts its listener right after connecting; a short delay covers it.
            let app = app.clone();
            spawn(async move {
                tokio::time::sleep(std::time::Duration::from_millis(300)).await;
                emit(&app, "input", "input:mic", vec![json!(action)]);
            });
        }
        // The startup broadcast (default assistant, restored panels) may predate this window.
        sessions::broadcast_active_panel(app, st);
        return;
    }
    if !first {
        return;
    }
    if label.starts_with("halo-") {
        if let Some(w) = win(app, label) {
            host::show_inactive(&w);
        }
    } else if label == "confirmation" {
        if confirm::has_head(st) {
            show_here(app, st, label, true);
            confirm::send_current(app, st);
        }
    } else if label == "agents" {
        show_here(app, st, label, true);
        sessions::notify_panels_changed(app);
    } else if matches!(label, "settings" | "flows" | "context" | "setup") {
        show_here(app, st, label, true);
        input_show_inactive(app);
    } else if let Some(id) = label.strip_prefix("panel-") {
        sessions::on_panel_loaded(app, st, id);
    } else if st.contents.contains_key(label) {
        show_here(app, st, label, true);
    }
}

/// The renderer started reloading.
pub fn on_reload(_app: &AppHandle, st: &mut State, label: &str) {
    if let Some(id) = label.strip_prefix("panel-") {
        if let Some(a) = st.panels.get_mut(id).and_then(|p| p.acp.as_mut()) {
            a.renderer_ready = false;
        }
    }
}

pub fn on_focus(app: &AppHandle, st: &mut State, label: &str, focused: bool) {
    if focused {
        notice::clear(st);
    }
    if label == "input" {
        if !focused && !super::focused(app, "input") {
            end_bar(app, st, "left");
        }
        emit(app, "input", "input:focus", vec![json!(focused)]);
        return;
    }
    if !focused {
        return;
    }
    if let Some(id) = label.strip_prefix("panel-") {
        if st.panels.get(id).map_or(false, |p| p.data["isChat"] == true) {
            st.active_chat_panel = Some(id.to_string());
            sessions::broadcast_active_panel(app, st);
            core_link::send("active", json!({ "id": id })); // where Eurus sends without a session
        }
    } else if st.contents.contains_key(label) {
        st.active_content = Some(label.to_string());
        broadcast(app, "content:focused", vec![json!({ "id": label })]);
    }
    if let Some(id) = layer_id(label) {
        layer_focus(app, st, &id);
    }
}

fn save_bounds(app: &AppHandle, label: &str, key: &str, with_size: bool) {
    let Some(b) = win(app, label).and_then(|w| host::bounds(&w)) else { return };
    let v = if with_size { b.json() } else { json!({ "x": b.x, "y": b.y }) };
    store::save_window_position(key, v);
}

/// `agents` is only hidden while it holds sessions; an empty one is destroyed to free its WebContent.
fn keep_agents(empty: bool, quitting: bool) -> bool {
    !empty && !quitting
}

/// Closing a window: the "close" handlers (the orb only hides), then the window goes.
pub fn close(app: &AppHandle, st: &mut State, label: &str) {
    let Some(w) = win(app, label) else { return };
    match label {
        "input" => {
            save_input(app, st);
            if !st.quitting {
                let _ = w.hide();
                return;
            }
        }
        "settings" => save_bounds(app, label, "settings", true),
        "flows" => save_bounds(app, label, "flows", true),
        "context" => save_bounds(app, label, "context", true),
        "setup" => save_bounds(app, label, "setup", true),
        "agents" => {
            save_bounds(app, label, "agents", true);
            if keep_agents(st.hosted.is_empty(), st.quitting) {
                let _ = w.hide(); // closing only hides: the sessions inside stay alive
                desktop_state::mark_dirty(app, st);
                sessions::notify_panels_changed(app);
                return;
            }
        }
        l if l.starts_with("panel-") => save_bounds(app, label, "panel", true),
        _ => {}
    }
    let _ = w.destroy();
}

/// The window is gone.
pub fn on_closed(app: &AppHandle, st: &mut State, label: &str) {
    if win(app, label).is_some() {
        return; // a new window took the label (relaunch): this event is from the old one
    }
    st.loaded.remove(label);
    st.pinned.remove(label);
    confirm::window_gone(app, st, label);
    if let Some(cwd) = st.git_subs.remove(label) {
        crate::git::unsubscribe(&cwd, label);
    }
    // Setup closed before the main window ever existed (first run): it comes now.
    if label == "setup" {
        std::thread::spawn(crate::setup::stop_voice);
    }
    if label == "setup" && win(app, "input").is_none() && !st.quitting {
        create_input(app, st);
    }
    if label == "input" {
        let next = if st.panels.is_empty() { "idle" } else { "showing" };
        set_assistant_state(app, st, next);
    } else if let Some(id) = label.strip_prefix("panel-") {
        sessions::on_panel_closed(app, st, id);
    } else if st.contents.contains_key(label) {
        content::on_closed(app, st, label);
    }
    st.halos.retain(|h| h != label);
    if let Some(id) = layer_id(label) {
        layer_remove(app, st, &id);
    }
}

pub fn drag_end(app: &AppHandle, st: &mut State, label: &str) {
    match label {
        "input" => save_input(app, st),
        "settings" => save_bounds(app, label, "settings", true),
        l if l.starts_with("panel-") && st.panels.contains_key(&l[6..]) => save_bounds(app, label, "panel", true),
        _ => {}
    }
}

pub fn set_pinned(app: &AppHandle, st: &mut State, label: &str, pinned: bool) -> bool {
    let Some(w) = win(app, label).filter(|_| IS_MAC) else { return false };
    host::set_pinned(&w, pinned, label == "input");
    if pinned { st.pinned.insert(label.into()); } else { st.pinned.remove(label); }
    if label == "input" {
        host::set_always_on_top(&w, pinned, "floating");
        store::save_input_pinned(pinned);
    }
    if layer_id(label).map_or(false, |id| st.layer.entries.iter().any(|(e, _)| *e == id)) {
        layer_changed(app, st);
    }
    pinned
}

// ── Window layer ────────────────────────────────────────────────────────────

/// Layer id of a window label: panels by session id, content by id, app windows by name.
pub fn layer_id(label: &str) -> Option<String> {
    if let Some(id) = label.strip_prefix("panel-") {
        return Some(id.to_string());
    }
    if label.starts_with("content-") || matches!(label, "settings" | "flows" | "context" | "setup") {
        return Some(label.to_string());
    }
    None
}

fn layer_kind_title(st: &State, label: &str) -> Option<(String, String)> {
    match label {
        "settings" => Some(("settings".into(), "Ajustes".into())),
        "flows" => Some(("flows".into(), "Flujos".into())),
        "context" => Some(("context".into(), "Contexto en vivo".into())),
        "setup" => Some(("setup".into(), "Configuración inicial".into())),
        l if l.starts_with("panel-") => {
            let d = &st.panels.get(&l[6..])?.data;
            let title = d["title"].as_str().filter(|t| !t.is_empty()).map(String::from)
                .or_else(|| d["cwd"].as_str().map(basename).filter(|b| !b.is_empty()))
                .unwrap_or_else(|| "Agente".into());
            Some(("acp".into(), title))
        }
        l => {
            let d = &st.contents.get(l)?.data;
            let kind = if d["type"] == "canvas" { "canvas" } else { "content" };
            Some((kind.into(), d["title"].as_str().map(String::from).unwrap_or_else(|| l.to_string())))
        }
    }
}

/// A window joins the layer on its first show (a hidden panel is not a window until then).
pub fn track_show(app: &AppHandle, st: &mut State, label: &str) {
    let Some(id) = layer_id(label) else { return };
    if st.layer.entries.iter().any(|(e, _)| *e == id) {
        return;
    }
    let Some((kind, title)) = layer_kind_title(st, label) else { return };
    st.layer.entries.push((id.clone(), LayerEntry { kind, label: label.into(), title: title.chars().take(TITLE_MAX).collect(), maximized: false }));
    layer_changed(app, st);
    if focused(app, label) {
        layer_focus(app, st, &id);
    }
}

pub fn layer_remove(app: &AppHandle, st: &mut State, id: &str) {
    let before = st.layer.entries.len();
    st.layer.entries.retain(|(e, _)| e != id);
    if st.layer.entries.len() == before {
        return;
    }
    st.layer.mru.retain(|x| x != id); // the previous one in focus order becomes active
    layer_changed(app, st);
}

pub fn layer_focus(app: &AppHandle, st: &mut State, id: &str) {
    if !st.layer.entries.iter().any(|(e, _)| e == id) || st.layer.mru.first().map(String::as_str) == Some(id) {
        return;
    }
    st.layer.mru.retain(|x| x != id);
    st.layer.mru.insert(0, id.to_string());
    layer_changed(app, st);
}

pub fn layer_update(app: &AppHandle, st: &mut State, id: &str, title: Option<&str>, maximized: Option<bool>) {
    let Some((_, e)) = st.layer.entries.iter_mut().find(|(x, _)| x == id) else { return };
    let title = title.map(|t| t.chars().take(TITLE_MAX).collect::<String>()).unwrap_or_else(|| e.title.clone());
    let maximized = maximized.unwrap_or(e.maximized);
    if title == e.title && maximized == e.maximized {
        return;
    }
    e.title = title;
    e.maximized = maximized;
    layer_changed(app, st);
}

/// The layer's `maximized` is always NSWindow's zoom state, whoever changed it (green button or RPC).
pub fn layer_sync_maximized(app: &AppHandle, st: &mut State, label: &str) {
    if let (Some(id), Some(w)) = (layer_id(label), win(app, label)) {
        layer_update(app, st, &id, None, w.is_maximized().ok());
    }
}

pub fn layer_snapshot(st: &State) -> Value {
    let windows: Vec<Value> = st.layer.entries.iter().map(|(id, e)| {
        // A box in `agents` has no window of its own to size, move or pin.
        let actions = if st.hosted.contains(id) {
            vec!["close", "focus"]
        } else if IS_MAC {
            vec!["close", "focus", "resize", "move", "pin", "maximize"]
        } else {
            vec!["close", "focus", "resize", "move", "maximize"]
        };
        json!({ "id": id, "type": e.kind, "title": e.title, "actions": actions, "pinned": st.pinned.contains(&e.label), "maximized": e.maximized })
    }).collect();
    json!({ "v": 1, "epoch": st.layer.epoch.to_string(), "rev": st.layer.rev, "active": st.layer.mru.first(), "windows": windows })
}

pub fn layer_changed(app: &AppHandle, st: &mut State) {
    st.layer.rev += 1;
    let snapshot = layer_snapshot(st);
    st.last_snapshot = Some(snapshot.clone());
    desktop_state::mark_dirty(app, st);
    if win(app, "input").is_some() {
        emit(app, "input", "windows:snapshot", vec![snapshot]);
    }
}

fn min_size(label: &str) -> (f64, f64) {
    match label {
        "settings" => (640.0, 440.0),
        "flows" | "context" => (720.0, 480.0),
        "setup" => (860.0, 560.0),
        _ => (280.0, 180.0),
    }
}

/// Brings session `id`'s box to the front: the `agents` window with focus, on its project's tab.
pub fn focus_box(app: &AppHandle, st: &mut State, id: &str) {
    show_agents(app, st, true);
    if let Some(w) = win(app, "agents") {
        let _ = w.set_focus();
    }
    emit(app, "agents", "agents:focus", vec![json!(id)]);
    if st.panels.get(id).map_or(false, |p| p.data["isChat"] == true) {
        st.active_chat_panel = Some(id.to_string());
        sessions::broadcast_active_panel(app, st);
    }
    layer_focus(app, st, id);
}

/// The general window actions by id (`client_window`, resize and move).
pub fn window_action(app: &AppHandle, st: &mut State, id: &str, action: &str, args: &Value) -> Value {
    let Some(label) = st.layer.entries.iter().find(|(e, _)| e == id).map(|(_, e)| e.label.clone()) else {
        return json!({ "ok": false, "code": "state_gone" });
    };
    if st.hosted.contains(id) {
        return match action {
            "close" => {
                sessions::close_panel(app, st, id);
                json!({ "ok": true, "code": "closed" })
            }
            "focus" => {
                sessions::show_panel(app, st, id, true);
                json!({ "ok": true, "code": "focused" })
            }
            _ => json!({ "ok": false, "code": "invalid_args" }),
        };
    }
    let Some(w) = win(app, &label) else { return json!({ "ok": false, "code": "state_gone" }) };
    let Some(b) = host::bounds(&w) else { return json!({ "ok": false, "code": "state_gone" }) };
    let area = host::display_matching(app, &b).work_area;
    let fraction = |v: &Value| v.is_null() || v.as_f64().map_or(false, |f| (0.2..=1.0).contains(&f));
    match action {
        "close" => {
            close(app, st, &label);
            json!({ "ok": true, "code": "closed" })
        }
        "focus" => {
            show_here(app, st, &label, true);
            let _ = w.set_focus();
            layer_focus(app, st, id);
            json!({ "ok": true, "code": "focused" })
        }
        "resize" => {
            if !fraction(&args["width"]) || !fraction(&args["height"]) {
                return json!({ "ok": false, "code": "invalid_args" });
            }
            let (min_w, min_h) = min_size(&label);
            let w2 = args["width"].as_f64().map_or(b.width, |f| (area.width * f).round()).max(min_w);
            let h2 = args["height"].as_f64().map_or(b.height, |f| (area.height * f).round()).max(min_h);
            let (cx, cy) = (b.x + b.width / 2.0, b.y + b.height / 2.0);
            let x = (cx - w2 / 2.0).round().max(area.x).min(area.x + area.width - w2);
            let y = (cy - h2 / 2.0).round().max(area.y).min(area.y + area.height - h2);
            host::set_bounds(&w, &Rect { x, y, width: w2, height: h2 });
            layer_sync_maximized(app, st, &label);
            json!({ "ok": true, "code": "resized" })
        }
        "move" => {
            let Some(p) = args["position"].as_str().filter(|p| POSITIONS.contains(p)) else {
                return json!({ "ok": false, "code": "invalid_args" });
            };
            let x = if p.contains("left") { area.x } else if p.contains("right") { area.x + area.width - b.width } else { area.x + ((area.width - b.width) / 2.0).round() };
            let y = if p.starts_with("top") { area.y } else if p.starts_with("bottom") { area.y + area.height - b.height } else { area.y + ((area.height - b.height) / 2.0).round() };
            host::set_bounds(&w, &Rect { x, y, ..b });
            layer_sync_maximized(app, st, &label);
            json!({ "ok": true, "code": "moved" })
        }
        "pin" => {
            let Some(on) = args["on"].as_bool().filter(|_| IS_MAC) else { return json!({ "ok": false, "code": "invalid_args" }) };
            set_pinned(app, st, &label, on);
            emit(app, &label, "window:pinned", vec![json!(on)]);
            layer_changed(app, st);
            json!({ "ok": true, "code": if on { "pinned" } else { "unpinned" } })
        }
        "maximize" => {
            let Some(on) = args["on"].as_bool() else { return json!({ "ok": false, "code": "invalid_args" }) };
            if on {
                let _ = w.maximize();
            } else {
                let _ = w.unmaximize();
            }
            layer_sync_maximized(app, st, &label);
            json!({ "ok": true, "code": if on { "maximized" } else { "restored" } })
        }
        _ => json!({ "ok": false, "code": "invalid_args" }),
    }
}

#[cfg(test)]
mod tests {
    use super::{ending, Ending, anchored, bar_on, host, keep_agents, Rect};

    #[test]
    fn input_grows_upward_and_stays_on_screen() {
        let area = Rect { x: 0.0, y: 25.0, width: 1440.0, height: 875.0 };
        let compact = |x, y| Rect { x, y, width: 640.0, height: 170.0 };
        assert_eq!(anchored(&compact(100.0, 700.0), &area, 760.0, 600.0), (100.0, 270.0)); // same bottom
        assert_eq!(anchored(&compact(780.0, 100.0), &area, 760.0, 600.0), (680.0, 25.0)); // slides in
    }

    #[test]
    fn the_voice_bar_stays_until_the_call_ends() {
        assert_eq!(ending(true, false, "left"), Ending::Stay);
        assert_eq!(ending(true, false, "hungup"), Ending::Close);
        assert_eq!(ending(true, true, "back"), Ending::Voice);
        assert_eq!(ending(true, true, "hungup"), Ending::Stay);
        assert_eq!(ending(false, true, "left"), Ending::Close);
        assert_eq!(ending(false, true, "hungup"), Ending::Stay);
    }

    #[test]
    fn called_bar_moves_only_to_another_display() {
        let area = Rect { x: 1440.0, y: 25.0, width: 1920.0, height: 1000.0 };
        let display = host::Display { bounds: Rect { y: 0.0, height: 1080.0, ..area.clone() }, work_area: area, primary: false };
        let bar = |x| Rect { x, y: 600.0, width: 560.0, height: 72.0 };
        assert!(bar_on(&display, &bar(1500.0)).is_none());
        let moved = bar_on(&display, &bar(60.0)).unwrap();
        assert_eq!((moved.x, moved.y, moved.width, moved.height), (2120.0, 625.0, 560.0, 72.0));
    }

    #[test]
    fn empty_agents_window_is_destroyed() {
        assert!(keep_agents(false, false)); // with sessions: hide
        assert!(!keep_agents(true, false)); // empty: destroy
        assert!(!keep_agents(false, true)); // quitting: destroy
    }
}
