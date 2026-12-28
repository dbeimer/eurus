//! Files from Finder. «Abrir con › Eurus» / double click (`bundle.fileAssociations`, they arrive
//! as `RunEvent::Opened`) and the «Abrir en Eurus» service open each file in its content window;
//! the «Enviar a Eurus» service attaches them to the conversation in the main window. Both
//! services are declared in `Info.plist` (`NSServices`) and served here: macOS lists them in
//! Finder's right-click menu (Servicios) and starts the app when it is not running.
//! «Compartir › Eurus» is an app extension (`share/`): it puts what it got on its own named
//! pasteboard and opens `eurus://share/<id>` (`receive_share`).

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

/// Files the Share extension sent as bytes (photos from Photos, copies inside app containers)
/// are written here, and go after this long.
const SHARED_DIR: &str = ".eurus/tmp/share";
const SHARED_KEEP: Duration = Duration::from_secs(7 * 24 * 3600);

/// `eurus://share/<id>`: takes the Share extension's payload from its own named pasteboard
/// (`{id, paths, files: [{name, data}], text}`) and clears it. The id must match: a web page
/// opening such a link finds nothing (or a stale payload with another id) and attaches nothing.
pub fn receive_share(app: &AppHandle, url: &tauri::Url) {
    let id = url.path().trim_start_matches('/');
    if url.host_str() != Some("share") || id.is_empty() {
        return;
    }
    #[cfg(target_os = "macos")]
    let raw = mac::take_share();
    #[cfg(not(target_os = "macos"))]
    let raw: Option<String> = None;
    let Some(v) = raw.and_then(|r| serde_json::from_str::<Value>(&r).ok()).filter(|v| v["id"] == id) else {
        return;
    };
    let mut paths: Vec<String> = v["paths"].as_array().into_iter().flatten().filter_map(|p| p.as_str().map(String::from)).collect();
    paths.extend(save_shared(&v["files"]));
    let text = v["text"].as_str().filter(|t| !t.trim().is_empty()).map(String::from);
    send_to_chat(app, paths, text);
}

/// Writes the files that came as base64 and returns their paths (older ones are deleted).
fn save_shared(files: &Value) -> Vec<String> {
    use base64::Engine;
    let dir = PathBuf::from(super::home()).join(SHARED_DIR);
    let _ = std::fs::create_dir_all(&dir);
    for e in std::fs::read_dir(&dir).into_iter().flatten().flatten() {
        let old = e.metadata().and_then(|m| m.modified()).ok()
            .and_then(|t| SystemTime::now().duration_since(t).ok()).is_some_and(|age| age > SHARED_KEEP);
        if old {
            let _ = std::fs::remove_file(e.path());
        }
    }
    files.as_array().into_iter().flatten().filter_map(|f| {
        let name = Path::new(f["name"].as_str()?).file_name()?.to_string_lossy().into_owned();
        let data = base64::engine::general_purpose::STANDARD.decode(f["data"].as_str()?).ok()?;
        let stamp = SystemTime::now().duration_since(SystemTime::UNIX_EPOCH).map_or(0, |d| d.as_millis());
        let path = dir.join(format!("{stamp}-{name}"));
        std::fs::write(&path, data).ok()?;
        Some(path.display().to_string())
    }).collect()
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

    /// The Share extension's payload on its named pasteboard (`share/`), cleared once read.
    pub fn take_share() -> Option<String> {
        unsafe {
            let (pb_cls, ns) = (AnyClass::get(c"NSPasteboard")?, AnyClass::get(c"NSString")?);
            let name: Option<Retained<AnyObject>> = msg_send![ns, stringWithUTF8String: c"io.github.dbeimer.eurus.share".as_ptr()];
            let pb: Option<Retained<AnyObject>> = msg_send![pb_cls, pasteboardWithName: &*name?];
            let pb = pb?;
            let ty: Option<Retained<AnyObject>> = msg_send![ns, stringWithUTF8String: c"public.utf8-plain-text".as_ptr()];
            let text: Option<Retained<AnyObject>> = msg_send![&*pb, stringForType: &*ty?];
            let utf8: *const c_char = msg_send![&*text?, UTF8String];
            let out = (!utf8.is_null()).then(|| CStr::from_ptr(utf8).to_string_lossy().into_owned());
            let _: isize = msg_send![&*pb, clearContents];
            out
        }
    }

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

#[cfg(all(test, target_os = "macos"))]
mod tests {
    use objc2::rc::Retained;
    use objc2::runtime::{AnyClass, AnyObject};
    use objc2::msg_send;

    fn put(text: &std::ffi::CStr) {
        unsafe {
            let ns = AnyClass::get(c"NSString").unwrap();
            let name: Retained<AnyObject> = msg_send![ns, stringWithUTF8String: c"io.github.dbeimer.eurus.share".as_ptr()];
            let pb: Retained<AnyObject> = msg_send![AnyClass::get(c"NSPasteboard").unwrap(), pasteboardWithName: &*name];
            let ty: Retained<AnyObject> = msg_send![ns, stringWithUTF8String: c"public.utf8-plain-text".as_ptr()];
            let s: Retained<AnyObject> = msg_send![ns, stringWithUTF8String: text.as_ptr()];
            let _: isize = msg_send![&*pb, clearContents];
            let _: bool = msg_send![&*pb, setString: &*s, forType: &*ty];
        }
    }

    #[test]
    fn share_payload_is_read_once_from_its_pasteboard() {
        put(c"{\"id\":\"abc\",\"paths\":[\"/tmp/x\"],\"text\":\"hola\"}");
        let raw = super::mac::take_share().expect("payload");
        assert!(raw.contains("\"id\":\"abc\""));
        assert_eq!(super::mac::take_share(), None); // cleared: a second link finds nothing
    }

    #[test]
    fn shared_bytes_become_files() {
        let files = serde_json::json!([{ "name": "../foto.png", "data": "aG9sYQ==" }, { "name": "x", "data": "%%" }]);
        let paths = super::save_shared(&files);
        assert_eq!(paths.len(), 1); // bad base64 left out
        assert!(paths[0].ends_with("-foto.png") && !paths[0].contains(".."));
        assert_eq!(std::fs::read(&paths[0]).unwrap(), b"hola");
        let _ = std::fs::remove_file(&paths[0]);
    }
}
