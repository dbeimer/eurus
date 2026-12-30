//! Native plumbing for the backend: windows, the message channel to each webview, dialogs,
//! the pasteboard and display geometry. Nothing here knows what Eurus does with them.

use serde_json::{json, Value};
use std::collections::HashMap;
use std::sync::Mutex;
use tauri::ipc::{Channel, InvokeResponseBody};
use tauri::{AppHandle, LogicalPosition, LogicalSize, Manager, WebviewUrl, WebviewWindow, WebviewWindowBuilder, WindowEvent};

/// Corner radius for vibrancy windows: the renderer paints a square `#root`, so the
/// content view is rounded instead.
const CORNER: f64 = 10.0;
/// Messages for a window that hasn't connected yet (still loading) wait here.
const OUTBOX_CAP: usize = 500;

// ── Renderer channels ───────────────────────────────────────────────────────

/// One ordered channel per webview (label), opened by the renderer once its listeners exist.
#[derive(Default)]
pub struct Channels {
    open: Mutex<HashMap<String, Channel>>,
    outbox: Mutex<HashMap<String, Vec<String>>>,
}

impl Channels {
    /// Delivers `payload` (JSON text) or keeps it until the window connects.
    pub fn deliver(&self, label: &str, payload: String) {
        if let Some(ch) = self.open.lock().unwrap().get(label) {
            if ch.send(InvokeResponseBody::Json(payload.clone())).is_ok() {
                return;
            }
        }
        let mut outbox = self.outbox.lock().unwrap();
        let queue = outbox.entry(label.to_string()).or_default();
        if queue.len() < OUTBOX_CAP {
            queue.push(payload);
        }
    }

    /// Opens `label`'s channel and flushes what waited. Returns whether it is a reconnect.
    pub fn connect(&self, label: &str, channel: Channel) -> bool {
        for payload in self.outbox.lock().unwrap().remove(label).unwrap_or_default() {
            let _ = channel.send(InvokeResponseBody::Json(payload));
        }
        self.open.lock().unwrap().insert(label.to_string(), channel).is_some()
    }

    pub fn forget(&self, label: &str) {
        self.open.lock().unwrap().remove(label);
        self.outbox.lock().unwrap().remove(label);
    }
}

/// Sends `channel(...args)` to one window: what src/api.ts dispatches to its `on` listeners.
pub fn emit(app: &AppHandle, label: &str, channel: &str, args: Vec<Value>) {
    let payload = json!({ "channel": channel, "args": args, "u": [] }).to_string();
    app.state::<Channels>().deliver(label, payload);
}

// ── Windows ─────────────────────────────────────────────────────────────────

#[derive(Clone, Debug, Default)]
pub struct Rect {
    pub x: f64,
    pub y: f64,
    pub width: f64,
    pub height: f64,
}

impl Rect {
    pub fn contains(&self, x: f64, y: f64) -> bool {
        x >= self.x && x < self.x + self.width && y >= self.y && y < self.y + self.height
    }

    pub fn json(&self) -> Value {
        json!({ "x": self.x.round(), "y": self.y.round(), "width": self.width.round(), "height": self.height.round() })
    }
}

/// How to build one window: geometry, style and the `?query` it loads.
#[derive(Clone, Debug)]
pub struct WindowSpec {
    pub label: String,
    pub query: String,
    pub title: String,
    pub bounds: Rect,
    pub min: Option<(f64, f64)>,
    pub transparent: bool,
    pub always_on_top: bool,
    pub resizable: bool,
    pub focusable: bool,
    pub skip_taskbar: bool,
    pub shadow: bool,
    pub vibrancy: Option<String>,
    /// Clicking it doesn't activate the app.
    pub panel: bool,
    /// macOS titlebar over the content (traffic lights, no title) instead of no decorations.
    pub native_titlebar: bool,
}

impl WindowSpec {
    pub fn new(label: &str, query: &str, bounds: Rect) -> Self {
        Self {
            label: label.into(), query: query.into(), title: String::new(), bounds, min: None,
            transparent: true, always_on_top: false, resizable: true, focusable: true,
            skip_taskbar: true, shadow: true, vibrancy: None, panel: false, native_titlebar: false,
        }
    }
}

/// What a window reports back to the app.
pub enum WinEvent {
    Focus(bool),
    CloseRequested,
    Destroyed,
    Moved,
    Resized,
}

/// Creates a hidden window; the app shows it once its renderer connected. Window events go to `on_event` on the main thread.
pub fn create(app: &AppHandle, spec: &WindowSpec, on_event: fn(&AppHandle, &str, WinEvent)) -> tauri::Result<WebviewWindow> {
    let b = &spec.bounds;
    let url = WebviewUrl::App(format!("index.html?{}", spec.query).into());
    let mut builder = WebviewWindowBuilder::new(app, &spec.label, url)
        .title(&spec.title)
        .inner_size(b.width, b.height)
        .position(b.x, b.y)
        .visible(false)
        .transparent(spec.transparent)
        .decorations(false)
        .always_on_top(spec.always_on_top)
        .resizable(spec.resizable)
        .skip_taskbar(spec.skip_taskbar)
        .shadow(spec.shadow)
        .accept_first_mouse(true);
    if let Some((w, h)) = spec.min {
        builder = builder.min_inner_size(w, h);
    }
    #[cfg(target_os = "macos")]
    if spec.native_titlebar {
        builder = builder.decorations(true).title_bar_style(tauri::TitleBarStyle::Overlay).hidden_title(true);
    }
    let win = builder.build()?;
    if spec.native_titlebar {
        unified_titlebar(&win);
    }
    if !spec.focusable {
        let _ = win.set_focusable(false);
    }
    if spec.panel {
        make_panel(&win);
    }
    if let Some(mode) = &spec.vibrancy {
        set_vibrancy(&win, Some(mode));
        if !spec.native_titlebar {
            round_corners(&win); // a decorated window has the system's corners
        }
    }
    if !spec.label.starts_with("halo-") {
        set_native_grain(&win, crate::app::windows::current_grain()); // every window but the halo (index.css html.eu-native-grain)
        // The rim light too; its ring follows the window's own corner (system or ours).
        set_native_rim(&win, if spec.native_titlebar { 16.0 } else { CORNER });
    }
    let (app2, label) = (app.clone(), spec.label.clone());
    win.on_window_event(move |event| {
        let ev = match event {
            WindowEvent::Focused(f) => WinEvent::Focus(*f),
            WindowEvent::Moved(_) => WinEvent::Moved,
            WindowEvent::Resized(_) => WinEvent::Resized,
            WindowEvent::CloseRequested { api, .. } => {
                api.prevent_close(); // the app decides (the orb only hides)
                WinEvent::CloseRequested
            }
            WindowEvent::Destroyed => {
                app2.state::<Channels>().forget(&label);
                WinEvent::Destroyed
            }
            _ => return,
        };
        on_event(&app2, &label, ev);
    });
    Ok(win)
}

pub fn bounds(win: &WebviewWindow) -> Option<Rect> {
    let scale = win.scale_factor().ok()?;
    let pos = win.outer_position().ok()?.to_logical::<f64>(scale);
    let size = win.outer_size().ok()?.to_logical::<f64>(scale);
    Some(Rect { x: pos.x.round(), y: pos.y.round(), width: size.width.round(), height: size.height.round() })
}

/// Size first, then position: on macOS a resize keeps the bottom-left corner, so resizing after
/// placing moved the top edge by the height difference (restored windows crept up, off-screen).
pub fn set_bounds(win: &WebviewWindow, r: &Rect) {
    let _ = win.set_size(LogicalSize::new(r.width, r.height));
    let _ = win.set_position(LogicalPosition::new(r.x, r.y));
}

/// Resizing by hand keeps the content's width:height (NSWindow contentAspectRatio).
pub fn lock_aspect(win: &WebviewWindow, width: f64, height: f64) {
    #[cfg(target_os = "macos")]
    {
        use objc::{msg_send, runtime::Object, sel, sel_impl};
        #[repr(C)]
        struct NSSize {
            width: f64,
            height: f64,
        }
        if let Ok(ns) = win.ns_window() {
            unsafe {
                let _: () = msg_send![ns as *mut Object, setContentAspectRatio: NSSize { width, height }];
            }
        }
    }
    #[cfg(not(target_os = "macos"))]
    let _ = (win, width, height);
}

/// Bring the window up without taking focus.
pub fn show_inactive(win: &WebviewWindow) {
    #[cfg(target_os = "macos")]
    {
        use objc::{msg_send, runtime::Object, sel, sel_impl};
        if let Ok(ns) = win.ns_window() {
            unsafe {
                let _: () = msg_send![ns as *mut Object, orderFrontRegardless];
            }
        }
    }
    #[cfg(not(target_os = "macos"))]
    let _ = win.show();
}

pub fn show(win: &WebviewWindow, focus: bool) {
    if focus {
        let _ = win.show();
        let _ = win.set_focus();
    } else {
        show_inactive(win);
    }
}

/// Shows a window on the Space the user is on: an unpinned window joins every Space for a
/// moment and is released right after showing (port of windowPinning.showOnCurrentSpace).
pub fn show_here(win: &WebviewWindow, pinned: bool, focus: bool) {
    #[cfg(target_os = "macos")]
    {
        if !pinned {
            let _ = win.set_visible_on_all_workspaces(true);
        }
        show(win, focus);
        if !pinned {
            let _ = win.set_visible_on_all_workspaces(false);
        }
    }
    #[cfg(not(target_os = "macos"))]
    {
        let _ = pinned;
        show(win, focus);
    }
}

/// Pins a window to every Space (macOS); `full_screen` also lets it sit over fullscreen apps.
pub fn set_pinned(win: &WebviewWindow, pinned: bool, full_screen: bool) {
    let _ = win.set_visible_on_all_workspaces(pinned);
    set_fullscreen_auxiliary(win, pinned && full_screen);
}

pub fn set_vibrancy(win: &WebviewWindow, mode: Option<&str>) {
    #[cfg(target_os = "macos")]
    {
        use window_vibrancy::{apply_vibrancy, clear_vibrancy, NSVisualEffectMaterial as M, NSVisualEffectState};
        let _ = clear_vibrancy(win);
        let material = match mode {
            None | Some("none") => return,
            Some("titlebar") => M::Titlebar,
            Some("selection") => M::Selection,
            Some("menu") => M::Menu,
            Some("popover") => M::Popover,
            Some("sidebar") => M::Sidebar,
            Some("header") => M::HeaderView,
            Some("sheet") => M::Sheet,
            Some("window") => M::WindowBackground,
            Some("fullscreen-ui") => M::FullScreenUI,
            Some("tooltip") => M::Tooltip,
            Some("content") => M::ContentBackground,
            Some("under-window") => M::UnderWindowBackground,
            Some("under-page") => M::UnderPageBackground,
            Some(_) => M::HudWindow,
        };
        if let Err(err) = apply_vibrancy(win, material, Some(NSVisualEffectState::Active), Some(CORNER)) {
            eprintln!("[eurus] vibrancy: {err}");
        }
    }
    #[cfg(not(target_os = "macos"))]
    let _ = (win, mode);
}

/// Taller transparent titlebar with the lights centred (an empty unified NSToolbar) and a green
/// button that zooms instead of entering fullscreen.
fn unified_titlebar(win: &WebviewWindow) {
    #[cfg(target_os = "macos")]
    {
        use objc::{class, msg_send, runtime::Object, sel, sel_impl};
        const TOOLBAR_STYLE_UNIFIED: i64 = 3;
        const FULL_SCREEN_NONE: u64 = 1 << 9;
        if let Ok(ns) = win.ns_window() {
            unsafe {
                let ns = ns as *mut Object;
                let id: *mut Object = msg_send![class!(NSString), stringWithUTF8String: c"eurus.titlebar".as_ptr()];
                let tb: *mut Object = msg_send![class!(NSToolbar), alloc];
                let tb: *mut Object = msg_send![tb, initWithIdentifier: id];
                let _: () = msg_send![ns, setToolbar: tb];
                let _: () = msg_send![ns, setToolbarStyle: TOOLBAR_STYLE_UNIFIED];
                let current: u64 = msg_send![ns, collectionBehavior];
                let _: () = msg_send![ns, setCollectionBehavior: current | FULL_SCREEN_NONE];
            }
        }
    }
    #[cfg(not(target_os = "macos"))]
    let _ = win;
}

/// Shows or hides the native traffic lights of a `native_titlebar` window.
pub fn set_lights(win: &WebviewWindow, visible: bool) {
    #[cfg(target_os = "macos")]
    {
        use objc::{msg_send, runtime::{Object, NO, YES}, sel, sel_impl};
        if let Ok(ns) = win.ns_window() {
            unsafe {
                for kind in 0u64..3 {
                    let button: *mut Object = msg_send![ns as *mut Object, standardWindowButton: kind];
                    if !button.is_null() {
                        let _: () = msg_send![button, setHidden: if visible { NO } else { YES }];
                    }
                }
            }
        }
    }
    #[cfg(not(target_os = "macos"))]
    let _ = (win, visible);
}

/// The grain drawn by the window itself (macOS): a tiled noise layer just under the web view and
/// over the glass, blended like the old CSS layer (overlay). Native, so it moves with the frame on
/// a live resize; the page then draws no grain of its own (index.css html.eu-native-grain).
/// `opacity` is Settings → Apariencia → Grano (0 removes it). Re-run after set_vibrancy: that
/// recreates the glass view and this keeps the grain on top of it.
pub fn set_native_grain(win: &WebviewWindow, opacity: f64) {
    #[cfg(target_os = "macos")]
    {
        let _ = win.with_webview(move |wv| {
            use objc::{class, msg_send, runtime::{Object, YES, NO}, sel, sel_impl};
            use std::ffi::c_void;
            #[repr(C)]
            #[derive(Clone, Copy)]
            struct NSRect { x: f64, y: f64, w: f64, h: f64 }
            #[repr(C)]
            struct NSSize { w: f64, h: f64 }
            unsafe fn ns(s: &str) -> *mut Object {
                let c = std::ffi::CString::new(s).unwrap();
                msg_send![class!(NSString), stringWithUTF8String: c.as_ptr()]
            }
            unsafe {
                let view = wv.inner() as *mut Object;
                let sup: *mut Object = msg_send![view, superview];
                if view.is_null() || sup.is_null() { return; }
                let id = ns("eu-grain");
                // Drop the previous one (a settings change or a new glass view).
                let subs: *mut Object = msg_send![sup, subviews];
                let n: usize = msg_send![subs, count];
                for i in (0..n).rev() {
                    let v: *mut Object = msg_send![subs, objectAtIndex: i];
                    let vid: *mut Object = msg_send![v, identifier];
                    if !vid.is_null() {
                        let same: bool = msg_send![vid, isEqualToString: id];
                        if same { let _: () = msg_send![v, removeFromSuperview]; }
                    }
                }
                if opacity <= 0.0 { return; }
                // 160×160 grey noise, tiled (the CSS layer's size).
                const S: usize = 160;
                let rep: *mut Object = msg_send![class!(NSBitmapImageRep), alloc];
                let rep: *mut Object = msg_send![rep,
                    initWithBitmapDataPlanes: std::ptr::null_mut::<*mut u8>()
                    pixelsWide: S as isize pixelsHigh: S as isize bitsPerSample: 8isize samplesPerPixel: 1isize
                    hasAlpha: NO isPlanar: NO colorSpaceName: ns("NSCalibratedWhiteColorSpace")
                    bytesPerRow: S as isize bitsPerPixel: 8isize];
                if rep.is_null() { return; }
                let data: *mut u8 = msg_send![rep, bitmapData];
                let mut x: u32 = 0x9e37_79b9;
                for i in 0..S * S {
                    x ^= x << 13; x ^= x >> 17; x ^= x << 5; // xorshift
                    *data.add(i) = 128 - 40 + ((x >> 24) as u8 % 81); // mid grey ±40: soft, like the CSS turbulence
                }
                let img: *mut Object = msg_send![class!(NSImage), alloc];
                let img: *mut Object = msg_send![img, initWithSize: NSSize { w: S as f64 / 2.0, h: S as f64 / 2.0 }];
                let _: () = msg_send![img, addRepresentation: rep];
                let pattern: *mut Object = msg_send![class!(NSColor), colorWithPatternImage: img];
                let cg: *const c_void = msg_send![pattern, CGColor];

                let b: NSRect = msg_send![sup, bounds];
                let grain: *mut Object = msg_send![class!(NSView), alloc];
                let grain: *mut Object = msg_send![grain, initWithFrame: b];
                let _: () = msg_send![grain, setIdentifier: id];
                let _: () = msg_send![grain, setAutoresizingMask: 2u64 | 16u64]; // width + height sizable
                let _: () = msg_send![grain, setWantsLayer: YES];
                let layer: *mut Object = msg_send![grain, layer];
                let _: () = msg_send![layer, setBackgroundColor: cg];
                let _: () = msg_send![layer, setOpacity: opacity as f32];
                let _: () = msg_send![layer, setCompositingFilter: ns("overlayBlendMode")];
                let _: () = msg_send![sup, addSubview: grain positioned: -1isize relativeTo: view]; // NSWindowBelow the web view
            }
        });
    }
    #[cfg(not(target_os = "macos"))]
    let _ = (win, opacity);
}

/// The window's rim light, drawn natively (macOS): a 1 px ring just inside the window's rounded
/// edge, lit by a white glow that follows the cursor (like the cards' CSS rim, `--eu-shine`). A
/// view on top of the web view that never takes a click (hitTest → nil) and tracks the mouse with
/// its own tracking area, so it works with the window inactive too and follows a live resize.
/// Every window but the halo (host::create); the boxes keep their own CSS rim inside.
/// `radius`: the window's corner, so the ring sits on it.
pub fn set_native_rim(win: &WebviewWindow, radius: f64) {
    #[cfg(target_os = "macos")]
    {
        let _ = win.with_webview(move |wv| unsafe { rim::install(wv.inner() as *mut objc::runtime::Object, radius) });
    }
    #[cfg(not(target_os = "macos"))]
    let _ = (win, radius);
}

#[cfg(target_os = "macos")]
mod rim {
    use objc::declare::ClassDecl;
    use objc::runtime::{Class, Object, Sel, YES};
    use objc::{class, msg_send, sel, sel_impl, Encode, Encoding};
    use std::ffi::c_void;

    /// The ring's width and the glow's radius (the CSS ring + its glow, `160px circle`).
    const LINE: f64 = 1.25; // a touch wider than the cards' 1 px ring: it has no drop-shadow glow
    const GLOW: f64 = 160.0;

    #[repr(C)]
    #[derive(Clone, Copy)]
    struct Point { x: f64, y: f64 }
    unsafe impl Encode for Point {
        fn encode() -> Encoding { unsafe { Encoding::from_str("{CGPoint=dd}") } }
    }
    #[repr(C)]
    #[derive(Clone, Copy)]
    struct Size { w: f64, h: f64 }
    unsafe impl Encode for Size {
        fn encode() -> Encoding { unsafe { Encoding::from_str("{CGSize=dd}") } }
    }
    #[repr(C)]
    #[derive(Clone, Copy)]
    struct Rect { x: f64, y: f64, w: f64, h: f64 }

    #[link(name = "CoreGraphics", kind = "framework")]
    extern "C" {
        fn CGPathCreateWithRoundedRect(rect: Rect, cw: f64, ch: f64, transform: *const c_void) -> *const c_void;
        fn CGPathRelease(path: *const c_void);
    }

    unsafe fn ivar(this: &Object, name: &str) -> *mut Object { *this.get_ivar::<*mut c_void>(name) as *mut Object }

    unsafe fn no_actions(f: impl FnOnce()) {
        let _: () = msg_send![class!(CATransaction), begin];
        let _: () = msg_send![class!(CATransaction), setDisableActions: YES];
        f();
        let _: () = msg_send![class!(CATransaction), commit];
    }

    /// Fits the ring and the glow to the view's current size, the glow at the last cursor point.
    unsafe fn layout(this: &Object) {
        let (g, ring) = (ivar(this, "glow"), ivar(this, "ring"));
        if g.is_null() || ring.is_null() { return; }
        let b: Rect = msg_send![this, bounds];
        if b.w <= 0.0 || b.h <= 0.0 { return; }
        let (px, py) = (*this.get_ivar::<f64>("px"), *this.get_ivar::<f64>("py"));
        let radius = (*this.get_ivar::<f64>("radius")).min(b.w / 2.0).min(b.h / 2.0).max(LINE);
        no_actions(|| {
            let _: () = msg_send![g, setFrame: b];
            let _: () = msg_send![ring, setFrame: b];
            let r = Rect { x: LINE / 2.0, y: LINE / 2.0, w: b.w - LINE, h: b.h - LINE };
            let path = CGPathCreateWithRoundedRect(r, radius - LINE / 2.0, radius - LINE / 2.0, std::ptr::null());
            let _: () = msg_send![ring, setPath: path];
            CGPathRelease(path);
            // Unit space of a non-flipped layer: origin bottom-left, like the view.
            let c = Point { x: px / b.w, y: py / b.h };
            let _: () = msg_send![g, setStartPoint: c];
            let _: () = msg_send![g, setEndPoint: Point { x: c.x + GLOW / b.w, y: c.y + GLOW / b.h }];
        });
    }

    extern "C" fn hit_test(_: &Object, _: Sel, _: Point) -> *mut Object { std::ptr::null_mut() }

    #[repr(C)]
    struct Super { receiver: *mut Object, class: *const Class }
    extern "C" { fn objc_msgSendSuper(); }

    extern "C" fn set_frame_size(this: &mut Object, _: Sel, size: Size) {
        // A panic must not unwind into AppKit (abort): caught and logged.
        let r = std::panic::catch_unwind(std::panic::AssertUnwindSafe(|| unsafe {
            // [super setFrameSize:] through the runtime, typed for this call (arm64 needs the real signature).
            let sup = Super { receiver: this as *mut Object, class: class!(NSView) as *const Class };
            let f: extern "C" fn(*const Super, Sel, Size) = std::mem::transmute(objc_msgSendSuper as unsafe extern "C" fn());
            f(&sup, sel!(setFrameSize:), size);
            layout(this);
        }));
        if let Err(e) = r {
            let m = e.downcast_ref::<String>().cloned().or_else(|| e.downcast_ref::<&str>().map(|s| s.to_string())).unwrap_or_default();
            eprintln!("[eurus] rim: {m}"); // never unwind out of an Objective-C call
        }
    }

    extern "C" fn mouse_moved(this: &mut Object, _: Sel, event: *mut Object) {
        unsafe {
            let p: Point = msg_send![event, locationInWindow];
            let p: Point = msg_send![this, convertPoint: p fromView: std::ptr::null_mut::<Object>()];
            this.set_ivar::<f64>("px", p.x);
            this.set_ivar::<f64>("py", p.y);
            layout(this);
            let g = ivar(this, "glow");
            if !g.is_null() { let _: () = msg_send![g, setOpacity: 1.0f32]; }
        }
    }
    extern "C" fn mouse_entered(this: &mut Object, sel: Sel, event: *mut Object) { mouse_moved(this, sel, event) }
    extern "C" fn mouse_exited(this: &mut Object, _: Sel, _: *mut Object) {
        unsafe { let g = ivar(this, "glow"); if !g.is_null() { let _: () = msg_send![g, setOpacity: 0.0f32]; } }
    }

    fn class() -> &'static Class {
        static ONCE: std::sync::Once = std::sync::Once::new();
        ONCE.call_once(|| unsafe {
            let mut d = ClassDecl::new("EuRimView", class!(NSView)).expect("EuRimView");
            d.add_ivar::<*mut c_void>("glow");
            d.add_ivar::<*mut c_void>("ring");
            d.add_ivar::<f64>("px");
            d.add_ivar::<f64>("py");
            d.add_ivar::<f64>("radius");
            d.add_method(sel!(hitTest:), hit_test as extern "C" fn(&Object, Sel, Point) -> *mut Object);
            d.add_method(sel!(setFrameSize:), set_frame_size as extern "C" fn(&mut Object, Sel, Size));
            d.add_method(sel!(mouseMoved:), mouse_moved as extern "C" fn(&mut Object, Sel, *mut Object));
            d.add_method(sel!(mouseEntered:), mouse_entered as extern "C" fn(&mut Object, Sel, *mut Object));
            d.add_method(sel!(mouseExited:), mouse_exited as extern "C" fn(&mut Object, Sel, *mut Object));
            d.register();
        });
        Class::get("EuRimView").unwrap()
    }

    unsafe fn white(alpha: f64) -> *const c_void {
        let c: *mut Object = msg_send![class!(NSColor), colorWithWhite: 1.0f64 alpha: alpha];
        msg_send![c, CGColor]
    }
    unsafe fn ns(s: &str) -> *mut Object {
        let c = std::ffi::CString::new(s).unwrap();
        msg_send![class!(NSString), stringWithUTF8String: c.as_ptr()]
    }

    pub unsafe fn install(webview: *mut Object, radius: f64) {
        if webview.is_null() { return; }
        let sup: *mut Object = msg_send![webview, superview];
        if sup.is_null() { return; }
        let subs: *mut Object = msg_send![sup, subviews];
        let n: usize = msg_send![subs, count];
        for i in 0..n {
            let v: *mut Object = msg_send![subs, objectAtIndex: i];
            let is: bool = msg_send![v, isKindOfClass: class()];
            if is { return; } // once per window
        }
        let b: Rect = msg_send![sup, bounds];
        let view: *mut Object = msg_send![class(), alloc];
        let view: *mut Object = msg_send![view, initWithFrame: b];
        let _: () = msg_send![view, setAutoresizingMask: 2u64 | 16u64];
        let _: () = msg_send![view, setWantsLayer: YES];
        let layer: *mut Object = msg_send![view, layer];

        // The glow: a radial white gradient, hidden until the cursor is over the window…
        let g: *mut Object = msg_send![class!(CAGradientLayer), layer];
        let _: () = msg_send![g, setType: ns("radial")];
        let colors: *mut Object = msg_send![class!(NSMutableArray), array];
        let _: () = msg_send![colors, addObject: white(0.7) as *mut Object];
        let _: () = msg_send![colors, addObject: white(0.0) as *mut Object];
        let _: () = msg_send![g, setColors: colors];
        let _: () = msg_send![g, setOpacity: 0.0f32];
        // …shown only along the edge: masked by the stroke of the window's rounded outline.
        let ring: *mut Object = msg_send![class!(CAShapeLayer), layer];
        let _: () = msg_send![ring, setFillColor: std::ptr::null::<c_void>()];
        let _: () = msg_send![ring, setStrokeColor: white(1.0)];
        let _: () = msg_send![ring, setLineWidth: LINE];
        let _: () = msg_send![g, setMask: ring];
        let _: () = msg_send![layer, addSublayer: g];
        (*view).set_ivar::<*mut c_void>("glow", g as *mut c_void);
        (*view).set_ivar::<*mut c_void>("ring", ring as *mut c_void);
        (*view).set_ivar::<f64>("px", b.w / 2.0);
        (*view).set_ivar::<f64>("py", 0.0);
        (*view).set_ivar::<f64>("radius", radius);
        layout(&*view);

        // Mouse in/out/move, window active or not, over the whole (resizing) view.
        let opts: u64 = 0x01 | 0x02 | 0x80 | 0x200; // entered+exited, moved, active always, in visible rect
        let area: *mut Object = msg_send![class!(NSTrackingArea), alloc];
        let area: *mut Object = msg_send![area, initWithRect: b options: opts owner: view userInfo: std::ptr::null_mut::<Object>()];
        let _: () = msg_send![view, addTrackingArea: area];
        let _: () = msg_send![sup, addSubview: view positioned: 1isize relativeTo: std::ptr::null_mut::<Object>()]; // on top
    }
}

fn round_corners(win: &WebviewWindow) {
    #[cfg(target_os = "macos")]
    {
        use objc::{msg_send, runtime::{Object, YES}, sel, sel_impl};
        if let Ok(ns) = win.ns_window() {
            unsafe {
                let cv: *mut Object = msg_send![ns as *mut Object, contentView];
                let _: () = msg_send![cv, setWantsLayer: YES];
                let layer: *mut Object = msg_send![cv, layer];
                let _: () = msg_send![layer, setCornerRadius: CORNER];
                let _: () = msg_send![layer, setMasksToBounds: YES];
            }
        }
    }
    #[cfg(not(target_os = "macos"))]
    let _ = win;
}

/// Always-on-top by named level (`floating`, `screen-saver`, …), as NSWindow levels.
pub fn set_always_on_top(win: &WebviewWindow, on: bool, level: &str) {
    let _ = win.set_always_on_top(on);
    #[cfg(target_os = "macos")]
    if on {
        use objc::{msg_send, runtime::Object, sel, sel_impl};
        let n: i64 = match level {
            "normal" => 0,
            "modal-panel" => 8,
            "main-menu" => 24,
            "status" => 25,
            "pop-up-menu" => 101,
            "screen-saver" => 1000,
            _ => 3, // "floating", "torn-off-menu"
        };
        if let Ok(ns) = win.ns_window() {
            unsafe {
                let _: () = msg_send![ns as *mut Object, setLevel: n];
            }
        }
    }
    #[cfg(not(target_os = "macos"))]
    let _ = level;
}

fn set_fullscreen_auxiliary(win: &WebviewWindow, on: bool) {
    #[cfg(target_os = "macos")]
    {
        use objc::{msg_send, runtime::Object, sel, sel_impl};
        const FULL_SCREEN_AUXILIARY: u64 = 1 << 8;
        const FULL_SCREEN_NONE: u64 = 1 << 9;
        if let Ok(ns) = win.ns_window() {
            unsafe {
                let ns = ns as *mut Object;
                let current: u64 = msg_send![ns, collectionBehavior];
                // AppKit takes only one of the full-screen behaviours at a time.
                let next = if on {
                    (current | FULL_SCREEN_AUXILIARY) & !FULL_SCREEN_NONE
                } else {
                    (current & !FULL_SCREEN_AUXILIARY) | FULL_SCREEN_NONE
                };
                let _: () = msg_send![ns, setCollectionBehavior: next];
            }
        }
    }
    #[cfg(not(target_os = "macos"))]
    let _ = (win, on);
}

/// The main window never activates the app (`make_panel`), and macOS ignores cursor changes
/// from an app that is not active: no resize arrows, I-beam or hand while you work elsewhere.
/// `SetsCursorInBackground` (private CGS property, the one Chromium sets) lets the webview's
/// cursor show anyway. Once per process.
pub fn cursor_in_background() {
    #[cfg(target_os = "macos")]
    {
        use objc::runtime::{Object, YES};
        use objc::{class, msg_send, sel, sel_impl};
        #[link(name = "CoreGraphics", kind = "framework")]
        extern "C" {
            fn _CGSDefaultConnection() -> i32;
            fn CGSSetConnectionProperty(cid: i32, target: i32, key: *mut Object, value: *mut Object) -> i32;
        }
        unsafe {
            // NSString and NSNumber are toll-free bridged to CFString and CFBoolean.
            let key: *mut Object = msg_send![class!(NSString), stringWithUTF8String: c"SetsCursorInBackground".as_ptr()];
            let yes: *mut Object = msg_send![class!(NSNumber), numberWithBool: YES];
            let cid = _CGSDefaultConnection();
            let err = CGSSetConnectionProperty(cid, cid, key, yes);
            if err != 0 {
                eprintln!("[host] SetsCursorInBackground: error {err}");
            }
        }
    }
}

/// Panel behaviour: clicking the window must not bring Eurus (and its Space) to the
/// front. `_setPreventsActivation:` is the private NSWindow call Chromium uses; it keeps tao's
/// own window class (swapping the class for NSPanel crashed when the window closed).
fn make_panel(win: &WebviewWindow) {
    #[cfg(target_os = "macos")]
    {
        use objc::runtime::{Object, BOOL, YES};
        use objc::{msg_send, sel, sel_impl};
        if let Ok(ns) = win.ns_window() {
            unsafe {
                let ns = ns as *mut Object;
                let can: BOOL = msg_send![ns, respondsToSelector: sel!(_setPreventsActivation:)];
                if can == YES {
                    let _: () = msg_send![ns, _setPreventsActivation: YES];
                }
            }
        }
    }
    #[cfg(not(target_os = "macos"))]
    let _ = win;
}

pub fn frontmost_app() -> Option<i32> {
    #[cfg(target_os = "macos")]
    unsafe {
        use objc::{class, msg_send, runtime::Object, sel, sel_impl};
        let workspace: *mut Object = msg_send![class!(NSWorkspace), sharedWorkspace];
        let front: *mut Object = msg_send![workspace, frontmostApplication];
        if !front.is_null() {
            let pid: i32 = msg_send![front, processIdentifier];
            return (pid != std::process::id() as i32).then_some(pid);
        }
    }
    None
}

/// Name of the app in front; this one is "Eurus" whatever its binary is called. Main thread only
/// (autoreleased objects).
pub fn frontmost_name() -> Option<String> {
    #[cfg(target_os = "macos")]
    unsafe {
        use objc::{class, msg_send, runtime::Object, sel, sel_impl};
        let workspace: *mut Object = msg_send![class!(NSWorkspace), sharedWorkspace];
        let front: *mut Object = msg_send![workspace, frontmostApplication];
        if !front.is_null() {
            let pid: i32 = msg_send![front, processIdentifier];
            if pid == std::process::id() as i32 {
                return Some("Eurus".into());
            }
            let name: *mut Object = msg_send![front, localizedName];
            if !name.is_null() {
                let c: *const std::os::raw::c_char = msg_send![name, UTF8String];
                if !c.is_null() {
                    return Some(std::ffi::CStr::from_ptr(c).to_string_lossy().into_owned());
                }
            }
        }
    }
    None
}

/// Title of the focused window of app `pid`, by Accessibility. None without the permission (it
/// never asks for it), without a window or without a title. Main thread only.
// ponytail: asks on the main thread, each call capped at 0.2 s for a hung app; a worker thread
// if the interface ever stutters.
pub fn window_title(pid: i32) -> Option<String> {
    let mut title: Option<String> = None;
    #[cfg(target_os = "macos")]
    unsafe {
        use objc::{class, msg_send, runtime::{Object, BOOL, YES}, sel, sel_impl};
        use std::ffi::c_void;
        #[link(name = "ApplicationServices", kind = "framework")]
        extern "C" {
            fn AXIsProcessTrusted() -> u8;
            fn AXUIElementCreateApplication(pid: i32) -> *const c_void;
            fn AXUIElementSetMessagingTimeout(element: *const c_void, seconds: f32) -> i32;
            fn AXUIElementCopyAttributeValue(element: *const c_void, attribute: *const c_void, value: *mut *const c_void) -> i32;
        }
        #[link(name = "CoreFoundation", kind = "framework")]
        extern "C" {
            fn CFRelease(cf: *const c_void);
        }
        if AXIsProcessTrusted() == 0 {
            return None;
        }
        // Attribute names are CFStrings; an NSString is one (toll-free bridged, autoreleased).
        let key = |name: &[u8]| -> *const c_void {
            let s: *mut Object = msg_send![class!(NSString), stringWithUTF8String: name.as_ptr() as *const std::os::raw::c_char];
            s as *const c_void
        };
        let app = AXUIElementCreateApplication(pid);
        if app.is_null() {
            return None;
        }
        AXUIElementSetMessagingTimeout(app, 0.2);
        let mut window: *const c_void = std::ptr::null();
        if AXUIElementCopyAttributeValue(app, key(b"AXFocusedWindow\0"), &mut window) == 0 && !window.is_null() {
            AXUIElementSetMessagingTimeout(window, 0.2);
            let mut value: *const c_void = std::ptr::null();
            if AXUIElementCopyAttributeValue(window, key(b"AXTitle\0"), &mut value) == 0 && !value.is_null() {
                let text = value as *mut Object;
                let is_string: BOOL = msg_send![text, isKindOfClass: class!(NSString)];
                if is_string == YES {
                    let c: *const std::os::raw::c_char = msg_send![text, UTF8String];
                    if !c.is_null() {
                        title = Some(std::ffi::CStr::from_ptr(c).to_string_lossy().into_owned()).filter(|t| !t.trim().is_empty());
                    }
                }
                CFRelease(value);
            }
            CFRelease(window);
        }
        CFRelease(app);
    }
    #[cfg(not(target_os = "macos"))]
    let _ = (pid, &mut title);
    title
}

pub fn activate_app(pid: i32) {
    #[cfg(target_os = "macos")]
    unsafe {
        use objc::{class, msg_send, runtime::{Object, BOOL}, sel, sel_impl};
        let target: *mut Object = msg_send![class!(NSRunningApplication), runningApplicationWithProcessIdentifier: pid];
        if !target.is_null() {
            let _: BOOL = msg_send![target, activateWithOptions: 0usize];
        }
    }
    #[cfg(not(target_os = "macos"))]
    let _ = pid;
}

/// Window drag from the page: the window follows the mouse from the press on. Not AppKit's
/// `performWindowDragWithEvent` (Tauri's `startDragging`): on macOS 27 it takes about a second
/// to take hold, even with the right event, so a normal, shorter drag never moved the window.
/// The cost: no tiling at the screen edges while dragging.
#[cfg(target_os = "macos")]
mod press {
    use super::{Display, Rect};
    use objc2::rc::Retained;
    use objc2::runtime::AnyObject;
    use objc2::{class, msg_send};
    use std::cell::RefCell;
    use std::ffi::c_void;
    use std::ptr::null_mut;
    use tauri::{LogicalPosition, WebviewWindow};

    const LEFT_DOWN: usize = 1;
    const LEFT_UP: usize = 2;
    const LEFT_DRAGGED: usize = 6;

    #[repr(C)]
    #[derive(Clone, Copy, PartialEq)]
    pub struct Point { pub x: f64, pub y: f64 }

    #[link(name = "CoreGraphics", kind = "framework")]
    extern "C" {
        fn CGEventGetLocation(event: *const c_void) -> Point;
    }

    /// The last press: on which NSWindow, where, where the mouse is (or was let go: `up`), and
    /// what is being dragged, if anything.
    struct Press { window: *mut AnyObject, at: Point, now: Point, up: bool, drag: Option<Drag> }
    #[derive(Clone)]
    struct Drag { win: WebviewWindow, origin: Rect, displays: Vec<Display> }

    thread_local! {
        // Main thread only: AppKit events and the IPC handlers both land there.
        static PRESS: RefCell<Option<Press>> = const { RefCell::new(None) };
    }

    /// Global position, top-left origin like `host::bounds`.
    unsafe fn location(event: *mut AnyObject) -> Option<Point> {
        let cg: *const c_void = msg_send![event, CGEvent];
        (!cg.is_null()).then(|| CGEventGetLocation(cg))
    }

    pub fn watch() {
        let on_event = block2::RcBlock::new(|event: *mut AnyObject| -> *mut AnyObject {
            let kind: usize = unsafe { msg_send![event, type] };
            let at = unsafe { location(event) };
            let Some(at) = at else { return event };
            if kind == LEFT_DOWN {
                let window: *mut AnyObject = unsafe { msg_send![event, window] };
                PRESS.with(|p| *p.borrow_mut() = Some(Press { window, at, now: at, up: false, drag: None }));
                return event;
            }
            // Out of the borrow before moving: that runs the window's own handlers.
            let drag = PRESS.with(|p| {
                let mut slot = p.borrow_mut();
                let press = slot.as_mut()?;
                (press.now, press.up) = (at, kind == LEFT_UP);
                let drag = (press.at, press.drag.clone()?);
                if press.up { *slot = None } // done: one press, one drag
                Some(drag)
            });
            let Some((from, drag)) = drag else { return event };
            drag.to(from, at);
            if kind == LEFT_UP { event } else { null_mut() } // the page doesn't see the moves: nothing gets selected on the way
        });
        let mask: u64 = 1 << LEFT_DOWN | 1 << LEFT_UP | 1 << LEFT_DRAGGED;
        unsafe {
            // For the app's whole life: the monitor is never removed.
            let monitor: Option<Retained<AnyObject>> =
                msg_send![class!(NSEvent), addLocalMonitorForEventsMatchingMask: mask, handler: &*on_event];
            std::mem::forget(monitor);
        }
    }

    impl Drag {
        fn to(&self, from: Point, at: Point) {
            let (x, y) = follow(&self.origin, from, at, &self.displays);
            let _ = self.win.set_position(LogicalPosition::new(x, y));
        }
    }

    /// Drags `win` from the last press on it. The page asks by IPC, and a busy app hears it late:
    /// the window first catches up with the mouse, also when the button is already up (a short
    /// drag that is over: dropping it was a window that sometimes didn't move).
    pub fn drag(win: &WebviewWindow, origin: Rect, displays: Vec<Display>) {
        let Ok(ns) = win.ns_window() else { return };
        let drag = Drag { win: win.clone(), origin, displays };
        let catch_up = PRESS.with(|p| {
            let mut slot = p.borrow_mut();
            let press = slot.as_mut().filter(|p| p.window == ns.cast() && p.drag.is_none())?;
            let (from, now) = (press.at, press.now);
            if press.up { *slot = None } else { press.drag = Some(drag.clone()) }
            (from != now).then_some((from, now))
        });
        if let Some((from, now)) = catch_up {
            drag.to(from, now);
        }
    }

    /// Where the window goes: as far as the mouse went, its top never under the menu bar.
    pub fn follow(origin: &Rect, from: Point, at: Point, displays: &[Display]) -> (f64, f64) {
        let (x, y) = (origin.x + at.x - from.x, origin.y + at.y - from.y);
        let top = displays.iter().find(|d| d.bounds.contains(at.x, at.y)).map_or(f64::MIN, |d| d.work_area.y);
        (x, y.max(top))
    }
}

/// Once per process, before the first window (see `press`).
pub fn watch_presses() {
    #[cfg(target_os = "macos")]
    press::watch();
}

/// Moves the window with the mouse, from a press on it that is still held. Main thread.
pub fn start_drag(app: &AppHandle, win: &WebviewWindow) {
    #[cfg(target_os = "macos")]
    if let Some(origin) = bounds(win) {
        press::drag(win, origin, displays(app));
    }
    #[cfg(not(target_os = "macos"))]
    {
        let _ = app;
        let _ = win.start_dragging();
    }
}

#[cfg(all(test, target_os = "macos"))]
mod press_tests {
    use super::{press::{follow, Point}, Display, Rect};

    #[test]
    fn window_follows_the_mouse_but_not_under_the_menu_bar() {
        let r = |x, y, width, height| Rect { x, y, width, height };
        let main = Display { bounds: r(0.0, 0.0, 1440.0, 900.0), work_area: r(0.0, 38.0, 1440.0, 862.0), primary: true };
        let above = Display { bounds: r(0.0, -1200.0, 1920.0, 1200.0), work_area: r(0.0, -1175.0, 1920.0, 1175.0), primary: false };
        let all = [main, above];
        let (o, from) = (r(100.0, 100.0, 600.0, 400.0), Point { x: 300.0, y: 120.0 });
        assert_eq!(follow(&o, from, Point { x: 250.0, y: 180.0 }, &all), (50.0, 160.0));
        assert_eq!(follow(&o, from, Point { x: 300.0, y: 10.0 }, &all), (100.0, 38.0));
        assert_eq!(follow(&o, from, Point { x: 300.0, y: -500.0 }, &all), (100.0, -520.0)); // the display above
    }
}

// ── Displays ────────────────────────────────────────────────────────────────

#[derive(Clone, Debug)]
pub struct Display {
    pub bounds: Rect,
    pub work_area: Rect,
    pub primary: bool,
}

pub fn displays(app: &AppHandle) -> Vec<Display> {
    let primary = app.primary_monitor().ok().flatten().and_then(|m| m.name().cloned());
    app.available_monitors().unwrap_or_default().iter().enumerate().map(|(i, m)| {
        let s = m.scale_factor();
        let (p, z, wa) = (m.position(), m.size(), m.work_area());
        Display {
            bounds: Rect { x: p.x as f64 / s, y: p.y as f64 / s, width: z.width as f64 / s, height: z.height as f64 / s },
            work_area: Rect {
                x: wa.position.x as f64 / s, y: wa.position.y as f64 / s,
                width: wa.size.width as f64 / s, height: wa.size.height as f64 / s,
            },
            primary: primary.as_ref().map_or(i == 0, |n| m.name() == Some(n)),
        }
    }).collect()
}

pub fn primary_display(app: &AppHandle) -> Display {
    let all = displays(app);
    all.iter().find(|d| d.primary).or(all.first()).cloned().unwrap_or(Display {
        bounds: Rect { x: 0.0, y: 0.0, width: 1440.0, height: 900.0 },
        work_area: Rect { x: 0.0, y: 0.0, width: 1440.0, height: 900.0 },
        primary: true,
    })
}

/// The display a rect overlaps most, else the primary.
pub fn display_matching(app: &AppHandle, r: &Rect) -> Display {
    let mut best = primary_display(app);
    let mut best_area = 0.0;
    for d in displays(app) {
        let b = &d.bounds;
        let w = (r.x + r.width).min(b.x + b.width) - r.x.max(b.x);
        let h = (r.y + r.height).min(b.y + b.height) - r.y.max(b.y);
        let area = if w > 0.0 && h > 0.0 { w * h } else { 0.0 };
        if area > best_area {
            best_area = area;
            best = d;
        }
    }
    best
}

pub fn display_with_cursor(app: &AppHandle) -> Option<Display> {
    let scale = app.primary_monitor().ok()??.scale_factor();
    let cursor = app.cursor_position().ok()?.to_logical::<f64>(scale);
    displays(app).into_iter().find(|d| d.bounds.contains(cursor.x, cursor.y))
}

/// Saved positions can point at a monitor that is gone: pull new windows into the display they
/// overlap most so they never open off-screen.
pub fn on_screen(app: &AppHandle, r: Rect) -> Rect {
    clamp_into(&display_matching(app, &r).work_area, r)
}

fn clamp_into(area: &Rect, r: Rect) -> Rect {
    let clamp = |v: f64, min: f64, size: f64, room: f64| v.min(min + room - size).max(min);
    Rect {
        x: clamp(r.x, area.x, r.width.min(area.width), area.width).round(),
        y: clamp(r.y, area.y, r.height.min(area.height), area.height).round(),
        ..r
    }
}

#[cfg(test)]
mod clamp_tests {
    use super::*;

    #[test]
    fn inside_stays_and_outside_is_pulled_in() {
        let area = Rect { x: 0.0, y: 0.0, width: 1440.0, height: 900.0 };
        let inside = Rect { x: 100.0, y: 80.0, width: 600.0, height: 400.0 };
        assert_eq!(clamp_into(&area, inside.clone()).json(), inside.json());
        let gone = clamp_into(&area, Rect { x: 3000.0, y: -500.0, width: 600.0, height: 400.0 });
        assert_eq!((gone.x, gone.y, gone.width, gone.height), (840.0, 0.0, 600.0, 400.0));
    }
}

// ── Dialogs (blocking: call them off the main thread) ───────────────────────

pub fn pick_folder(app: &AppHandle) -> Option<String> {
    use tauri_plugin_dialog::DialogExt;
    app.dialog().file().blocking_pick_folder().map(|p| p.to_string())
}

pub fn pick_files(app: &AppHandle) -> Vec<String> {
    use tauri_plugin_dialog::DialogExt;
    app.dialog().file().blocking_pick_files().unwrap_or_default().into_iter().map(|p| p.to_string()).collect()
}

pub fn save_file(app: &AppHandle, default_path: Option<&str>) -> Option<String> {
    use tauri_plugin_dialog::DialogExt;
    let mut file = app.dialog().file();
    if let Some(p) = default_path.filter(|p| !p.is_empty()) {
        let path = std::path::Path::new(p);
        if let Some(dir) = path.parent().filter(|d| d.is_dir()) {
            file = file.set_directory(dir);
        }
        if let Some(name) = path.file_name().and_then(|n| n.to_str()) {
            file = file.set_file_name(name);
        }
    }
    file.blocking_save_file().map(|p| p.to_string())
}

/// Native yes/no question.
pub fn confirm(app: &AppHandle, question: &str) -> bool {
    use tauri_plugin_dialog::{DialogExt, MessageDialogButtons};
    app.dialog().message(question)
        .buttons(MessageDialogButtons::OkCancelCustom("Sí".into(), "No".into()))
        .blocking_show()
}

// ── Pasteboard (macOS) ──────────────────────────────────────────────────────

#[cfg(target_os = "macos")]
mod pasteboard {
    use objc::{class, msg_send, runtime::Object, sel, sel_impl};
    use std::ffi::{CStr, CString};

    unsafe fn ns_string(s: &str) -> *mut Object {
        let c = CString::new(s).unwrap();
        msg_send![class!(NSString), stringWithUTF8String: c.as_ptr()]
    }

    pub fn display_name(path: &str) -> Option<String> {
        objc::rc::autoreleasepool(|| unsafe {
            let manager: *mut Object = msg_send![class!(NSFileManager), defaultManager];
            let name: *mut Object = msg_send![manager, displayNameAtPath: ns_string(path)];
            text(name)
        })
    }

    unsafe fn text(s: *mut Object) -> Option<String> {
        if s.is_null() {
            return None;
        }
        let c: *const std::os::raw::c_char = msg_send![s, UTF8String];
        (!c.is_null()).then(|| CStr::from_ptr(c).to_string_lossy().into_owned())
    }

    unsafe fn bytes(data: *mut Object) -> Vec<u8> {
        let len: usize = msg_send![data, length];
        let ptr: *const u8 = msg_send![data, bytes];
        std::slice::from_raw_parts(ptr, len).to_vec()
    }

    pub fn change_count() -> isize {
        unsafe {
            let pb: *mut Object = msg_send![class!(NSPasteboard), generalPasteboard];
            msg_send![pb, changeCount]
        }
    }

    /// Text, or a PNG when there is no text.
    pub fn read() -> (String, Option<Vec<u8>>) {
        objc::rc::autoreleasepool(|| unsafe {
            let pb: *mut Object = msg_send![class!(NSPasteboard), generalPasteboard];
            // Passwords and passing copies, as their apps mark them (nspasteboard.org).
            let types: *mut Object = msg_send![pb, types];
            for private in ["org.nspasteboard.ConcealedType", "org.nspasteboard.TransientType"] {
                let has: objc::runtime::BOOL = msg_send![types, containsObject: ns_string(private)];
                if has != objc::runtime::NO {
                    return (String::new(), None);
                }
            }
            let s: *mut Object = msg_send![pb, stringForType: ns_string("public.utf8-plain-text")];
            if let Some(text) = text(s).filter(|t| !t.is_empty()) {
                return (text, None);
            }
            let png: *mut Object = msg_send![pb, dataForType: ns_string("public.png")];
            if !png.is_null() {
                return (String::new(), Some(bytes(png)));
            }
            let tiff: *mut Object = msg_send![pb, dataForType: ns_string("public.tiff")];
            if tiff.is_null() {
                return (String::new(), None);
            }
            (String::new(), png_of(msg_send![class!(NSBitmapImageRep), imageRepWithData: tiff]))
        })
    }

    unsafe fn png_of(rep: *mut Object) -> Option<Vec<u8>> {
        if rep.is_null() {
            return None;
        }
        let props: *mut Object = msg_send![class!(NSDictionary), dictionary];
        // NSBitmapImageFileTypePNG = 4
        let png: *mut Object = msg_send![rep, representationUsingType: 4usize properties: props];
        (!png.is_null()).then(|| bytes(png))
    }

    /// The icon Finder shows for `path`, drawn for a side of `px`.
    pub fn file_icon(path: &str, px: f64) -> Option<Vec<u8>> {
        objc::rc::autoreleasepool(|| unsafe {
            let workspace: *mut Object = msg_send![class!(NSWorkspace), sharedWorkspace];
            let icon: *mut Object = msg_send![workspace, iconForFile: ns_string(path)];
            if icon.is_null() {
                return None;
            }
            let mut rect = [0.0, 0.0, px, px]; // an NSRect; picks the image nearest to that size
            let none: *mut Object = std::ptr::null_mut();
            let image: *mut std::ffi::c_void = msg_send![icon, CGImageForProposedRect: rect.as_mut_ptr() context: none hints: none];
            if image.is_null() {
                return None;
            }
            let rep: *mut Object = msg_send![class!(NSBitmapImageRep), alloc];
            let rep: *mut Object = msg_send![rep, initWithCGImage: image];
            let png = png_of(rep);
            let _: () = msg_send![rep, release];
            png
        })
    }
}

pub fn display_name(path: &str) -> Option<String> {
    #[cfg(target_os = "macos")]
    return pasteboard::display_name(path);
    #[cfg(not(target_os = "macos"))]
    return std::path::Path::new(path).file_name().map(|n| n.to_string_lossy().into_owned());
}

pub fn file_icon(path: &str, px: f64) -> Option<Vec<u8>> {
    #[cfg(target_os = "macos")]
    return pasteboard::file_icon(path, px);
    #[cfg(not(target_os = "macos"))]
    return { let _ = (path, px); None };
}

/// Calls `on_change(text, png)` whenever the pasteboard changes (polled every 500 ms).
pub fn watch_pasteboard(on_change: impl Fn(String, Option<Vec<u8>>) + Send + 'static) {
    #[cfg(target_os = "macos")]
    std::thread::spawn(move || {
        let mut last = pasteboard::change_count();
        loop {
            std::thread::sleep(std::time::Duration::from_millis(500));
            let count = pasteboard::change_count();
            if count != last {
                last = count;
                let (text, png) = pasteboard::read();
                on_change(text, png);
            }
        }
    });
    #[cfg(not(target_os = "macos"))]
    let _ = on_change; // ponytail: clipboard suggestions are macOS-only for now
}
