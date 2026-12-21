//! Files from Finder. «Abrir con › Eurus» / double click (`bundle.fileAssociations`, they arrive
//! as `RunEvent::Opened`) and the «Abrir en Eurus» service open each file in its content window;
//! the «Enviar a Eurus» service attaches them to the conversation in the main window. Both
//! services are declared in `Info.plist` (`NSServices`) and served here: macOS lists them in
//! Finder's right-click menu (Servicios) and starts the app when it is not running.
//! «Compartir › Eurus» is an app extension (`share/`): it leaves what it got in the app group's
//! inbox and opens `eurus://share/<id>` (`receive_share`).

use super::{content, on_main, windows};
use serde_json::{json, Value};
use std::path::{Path, PathBuf};
use std::time::{Duration, SystemTime};
use tauri::{async_runtime::spawn, AppHandle};

/// The content window a file opens in (same table as `contentTypeForPath` in MarkdownRenderer).
fn kind_of(path: &str) -> &'static str {
    let ext = Path::new(path).extension().and_then(|e| e.to_str()).unwrap_or("").to_lowercase();
    match ext.as_str() {
        "png" | "jpg" | "jpeg" | "gif" | "webp" | "svg" | "bmp" | "ico" => "image",
        "glb" | "gltf" | "obj" | "fbx" => "3d",
        "md" | "markdown" => "markdown",
        "mp3" | "wav" | "m4a" | "aac" | "ogg" | "oga" | "opus" | "flac" | "aif" | "aiff" => "audio",
        "mp4" | "m4v" | "mov" | "webm" | "ogv" => "video",
        "excalidraw" => "canvas",
        _ => "text",
    }
}

/// `send`: attach to the conversation (the main window comes forward); else one window per file.
pub fn open_paths(app: &AppHandle, paths: Vec<String>, send: bool) {
    if paths.is_empty() {
        return;
    }
    if send {
        return send_to_chat(app, paths, None);
    }
    for path in paths {
        let app = app.clone();
        spawn(async move {
            let title = Path::new(&path).file_name().map(|f| f.to_string_lossy().to_string());
            let data = json!({ "type": kind_of(&path), "title": title, "path": path, "source": { "sourceType": "panel", "sourceId": "finder" } });
            if let Err(e) = content::show(&app, data).await {
                eprintln!("[finder] open {path}: {e}");
            }
        });
    }
}

/// Attaches `paths` to Eurus' conversation and adds `text` to its box (the main window comes
/// forward). Waits in the window's outbox if it has not connected yet (cold start).
fn send_to_chat(app: &AppHandle, paths: Vec<String>, text: Option<String>) {
    on_main(app, move |app, st| {
        windows::show_input(app, st);
        super::emit(app, "input", "files:send", vec![json!(paths), json!(text)]);
    });
}

/// The Share extension's inbox (`share/Entitlements.plist`, same app group in ours).
fn inbox() -> PathBuf {
    PathBuf::from(super::home()).join("Library/Group Containers/49FP6NDY4Y.io.github.dbeimer.eurus/inbox")
}
/// Images the extension saved (from Photos, a page) are kept this long, then deleted.
const INBOX_KEEP: Duration = Duration::from_secs(7 * 24 * 3600);

/// `eurus://share/<id>`: reads and deletes `<inbox>/<id>.json` (`{paths, text}`). Only the
/// extension writes there, so a web page opening such a link cannot attach anything.
pub fn receive_share(app: &AppHandle, url: &tauri::Url) {
    let id = url.path().trim_start_matches('/');
    if url.host_str() != Some("share") || id.is_empty() || !id.chars().all(|c| c.is_ascii_alphanumeric() || c == '-') {
        return;
    }
    let dir = inbox();
    let file = dir.join(format!("{id}.json"));
    let Ok(raw) = std::fs::read_to_string(&file) else { return };
    let _ = std::fs::remove_file(&file);
    for e in std::fs::read_dir(&dir).into_iter().flatten().flatten() {
        let old = e.metadata().and_then(|m| m.modified()).ok()
            .and_then(|t| SystemTime::now().duration_since(t).ok()).is_some_and(|age| age > INBOX_KEEP);
        if old {
            let _ = std::fs::remove_file(e.path());
        }
    }
    let v: Value = serde_json::from_str(&raw).unwrap_or_default();
    let paths = v["paths"].as_array().into_iter().flatten().filter_map(|p| p.as_str().map(String::from)).collect();
    let text = v["text"].as_str().filter(|t| !t.trim().is_empty()).map(String::from);
    send_to_chat(app, paths, text);
}

#[cfg(target_os = "macos")]
pub use mac::register_services;

#[cfg(target_os = "macos")]
mod mac {
    use objc2::rc::Retained;
    use objc2::runtime::{AnyClass, AnyObject, NSObject};
    use objc2::{define_class, msg_send, AnyThread};
    use std::ffi::CStr;
    use std::os::raw::c_char;
    use std::sync::OnceLock;
    use tauri::AppHandle;

    static APP: OnceLock<AppHandle> = OnceLock::new();

    /// The file paths on a service's pasteboard (`NSSendFileTypes` = file URLs).
    fn paths(pboard: &AnyObject) -> Vec<String> {
        unsafe {
            let Some(url_cls) = AnyClass::get(c"NSURL") else { return vec![] };
            let Some(array_cls) = AnyClass::get(c"NSArray") else { return vec![] };
            let classes: Retained<AnyObject> = msg_send![array_cls, arrayWithObject: url_cls as *const AnyClass as *const AnyObject];
            let urls: Option<Retained<AnyObject>> = msg_send![pboard, readObjectsForClasses: &*classes, options: std::ptr::null::<AnyObject>()];
            let Some(urls) = urls else { return vec![] };
            let count: usize = msg_send![&*urls, count];
            (0..count)
                .filter_map(|i| {
                    let url: *mut AnyObject = msg_send![&*urls, objectAtIndex: i];
                    let path: *mut AnyObject = msg_send![url, path];
                    if path.is_null() {
                        return None;
                    }
                    let s: *const c_char = msg_send![path, UTF8String];
                    (!s.is_null()).then(|| CStr::from_ptr(s).to_string_lossy().into_owned())
                })
                .collect()
        }
    }

    fn serve(pboard: &AnyObject, send: bool) {
        if let Some(app) = APP.get() {
            super::open_paths(app, paths(pboard), send);
        }
    }

    define_class!(
        // SAFETY: NSObject has no subclassing requirements; no Drop.
        #[unsafe(super(NSObject))]
        #[name = "EurusServices"]
        struct Services;

        impl Services {
            // The `NSMessage` names in Info.plist.
            #[unsafe(method(openInEurus:userData:error:))]
            fn open_in_eurus(&self, pboard: &AnyObject, _data: Option<&AnyObject>, _error: *mut *mut AnyObject) {
                serve(pboard, false);
            }

            #[unsafe(method(sendToEurus:userData:error:))]
            fn send_to_eurus(&self, pboard: &AnyObject, _data: Option<&AnyObject>, _error: *mut *mut AnyObject) {
                serve(pboard, true);
            }
        }
    );

    extern "C" {
        fn NSUpdateDynamicServices();
    }

    pub fn register_services(app: &AppHandle) {
        let _ = APP.set(app.clone());
        unsafe {
            let Some(cls) = AnyClass::get(c"NSApplication") else { return };
            let nsapp: *mut AnyObject = msg_send![cls, sharedApplication];
            let provider: Retained<Services> = msg_send![Services::alloc(), init];
            let _: () = msg_send![nsapp, setServicesProvider: &*provider];
            std::mem::forget(provider); // ponytail: lives as long as the app
            NSUpdateDynamicServices();
        }
    }
}
