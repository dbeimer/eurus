//! Pauses what the Mac is playing while Eurus speaks and brings it back after (`media:hold`).
//!
//! macOS has no public API for the media of other apps. MediaRemote (private) lets any process send
//! play and pause, but only Apple's own may read what plays: that goes through `osascript`. If a
//! future macOS closes either, nothing is paused and the voice goes on as always.

#[derive(Debug, PartialEq)]
struct Playing {
    app: String,
    on: bool,
}

#[derive(Debug, PartialEq)]
enum Order {
    Play,
    Pause,
}

/// What to send for a hold (`on`) or its release, and the app that stays held. The play order would
/// also start something the user left stopped: only what Eurus paused is ever played.
fn decide(on: bool, held: Option<String>, now: Option<Playing>) -> (Option<Order>, Option<String>) {
    match (on, held, now) {
        // Also with something held: the user played it again, or another app, since.
        (true, _, Some(p)) if p.on => (Some(Order::Pause), Some(p.app)),
        (true, held, _) => (None, held),
        (false, Some(app), Some(p)) if p.app == app && !p.on => (Some(Order::Play), None),
        (false, ..) => (None, None),
    }
}

/// `1 com.google.Chrome` (playing) or `0 com.google.Chrome` (paused); anything else is nothing.
fn parse(out: &str) -> Option<Playing> {
    let (on, app) = out.trim().split_once(' ')?;
    let on = match on {
        "1" => true,
        "0" => false,
        _ => return None,
    };
    (!app.is_empty()).then(|| Playing { app: app.into(), on })
}

/// Pause what plays (true, at each start of a reply) or bring back what was paused (false). Returns at once.
pub fn set_held(on: bool) {
    #[cfg(target_os = "macos")]
    mac::send(on, None);
    #[cfg(not(target_os = "macos"))]
    let _ = on;
}

/// On quitting: brings back what was paused, and waits for it.
pub fn release() {
    #[cfg(target_os = "macos")]
    mac::release();
}

#[cfg(target_os = "macos")]
mod mac {
    use super::{decide, parse, Order, Playing};
    use objc2::runtime::{AnyObject, Bool};
    use std::ffi::{c_char, c_int, c_void, CStr};
    use std::process::Stdio;
    use std::sync::{mpsc, OnceLock};
    use std::time::Duration;

    const READ_LIMIT: Duration = Duration::from_secs(2);

    // Web players come as WebKit's GPU process: the app they belong to is the parent.
    const READ: &str = r#"
function run() {
  $.NSBundle.bundleWithPath('/System/Library/PrivateFrameworks/MediaRemote.framework/').load
  const now = $.NSClassFromString('MRNowPlayingRequest')
  const client = now.localNowPlayingPlayerPath.client
  const app = client.parentApplicationBundleIdentifier.js || client.bundleIdentifier.js || ''
  return (now.localIsPlaying ? '1 ' : '0 ') + app
}"#;

    type Done = mpsc::Sender<()>;
    static WORKER: OnceLock<mpsc::Sender<(bool, Option<Done>)>> = OnceLock::new();

    /// One thread, so the orders run one at a time and in order, off the main thread.
    pub fn send(on: bool, done: Option<Done>) {
        let worker = WORKER.get_or_init(|| {
            let (tx, rx) = mpsc::channel::<(bool, Option<Done>)>();
            std::thread::spawn(move || {
                let mut held = None;
                for (on, done) in rx {
                    held = step(on, held);
                    if let Some(done) = done {
                        let _ = done.send(());
                    }
                }
            });
            tx
        });
        let _ = worker.send((on, done));
    }

    pub fn release() {
        if WORKER.get().is_none() {
            return; // nothing was ever paused
        }
        let (tx, rx) = mpsc::channel();
        send(false, Some(tx));
        let _ = rx.recv_timeout(READ_LIMIT * 2);
    }

    fn step(on: bool, held: Option<String>) -> Option<String> {
        if !on && held.is_none() {
            return None; // nothing to bring back
        }
        let now = tauri::async_runtime::block_on(read()).unwrap_or_else(|e| {
            eprintln!("[media] read: {e}");
            None
        });
        let (order, next) = decide(on, held, now);
        match order.map(command) {
            Some(Err(e)) => {
                eprintln!("[media] {e}");
                None
            }
            _ => next,
        }
    }

    async fn read() -> Result<Option<Playing>, String> {
        let run = tokio::process::Command::new("/usr/bin/osascript")
            .args(["-l", "JavaScript", "-e", READ])
            .stdin(Stdio::null())
            .kill_on_drop(true)
            .output();
        let out = tokio::time::timeout(READ_LIMIT, run).await.map_err(|_| "timeout")?.map_err(|e| e.to_string())?;
        if !out.status.success() {
            return Err(String::from_utf8_lossy(&out.stderr).trim().into());
        }
        Ok(parse(&String::from_utf8_lossy(&out.stdout)))
    }

    extern "C" {
        fn dlopen(path: *const c_char, mode: c_int) -> *mut c_void;
        fn dlsym(handle: *mut c_void, symbol: *const c_char) -> *mut c_void;
    }
    const RTLD_LAZY: c_int = 1;
    const LIB: &CStr = c"/System/Library/PrivateFrameworks/MediaRemote.framework/MediaRemote";

    /// Never the toggle (2): with the state read a moment ago it could start what just stopped.
    pub fn command(order: Order) -> Result<(), String> {
        let code: c_int = match order {
            Order::Play => 0,
            Order::Pause => 1,
        };
        // SAFETY: the symbol is checked, and its signature is (int command, id userInfo) -> BOOL.
        let sent = unsafe {
            let lib = dlopen(LIB.as_ptr(), RTLD_LAZY);
            let f = if lib.is_null() { lib } else { dlsym(lib, c"MRMediaRemoteSendCommand".as_ptr()) };
            if f.is_null() {
                return Err("MRMediaRemoteSendCommand not found".into());
            }
            let f: extern "C" fn(c_int, *mut AnyObject) -> Bool = std::mem::transmute(f);
            f(code, std::ptr::null_mut())
        };
        if sent.as_bool() { Ok(()) } else { Err(format!("{order:?} not taken")) }
    }

    #[cfg(test)]
    mod tests {
        use super::*;

        /// By hand, with a player of one's own in front: `EURUS_MEDIA_APP=<its bundle id>
        /// cargo test --lib media -- --ignored`. It touches nothing if another app is the current one.
        #[test]
        #[ignore]
        fn pauses_and_resumes_a_real_player() {
            let app = std::env::var("EURUS_MEDIA_APP").unwrap();
            let state = || tauri::async_runtime::block_on(read()).unwrap();
            assert_eq!(state(), Some(Playing { app: app.clone(), on: true }));
            let held = step(true, None);
            std::thread::sleep(Duration::from_secs(1));
            assert_eq!(held.as_deref(), Some(app.as_str()));
            assert_eq!(state(), Some(Playing { app: app.clone(), on: false }));
            assert_eq!(step(false, held), None);
            std::thread::sleep(Duration::from_secs(1));
            assert_eq!(state(), Some(Playing { app, on: true }));
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn now(app: &str, on: bool) -> Option<Playing> {
        Some(Playing { app: app.into(), on })
    }
    fn held(app: &str) -> Option<String> {
        Some(app.into())
    }

    #[test]
    fn pauses_only_what_plays() {
        assert_eq!(decide(true, None, now("a", true)), (Some(Order::Pause), held("a")));
        assert_eq!(decide(true, None, now("a", false)), (None, None));
        assert_eq!(decide(true, None, None), (None, None));
    }

    /// It looked once, with the video stopped, and never again in the sentences after it.
    #[test]
    fn looks_again_in_each_reply() {
        let (_, kept) = decide(true, None, now("a", false));
        assert_eq!(decide(true, kept, now("a", true)), (Some(Order::Pause), held("a")));
        assert_eq!(decide(true, held("a"), now("a", false)), (None, held("a"))); // still paused by us
        assert_eq!(decide(true, held("a"), now("a", true)), (Some(Order::Pause), held("a"))); // played again
        assert_eq!(decide(true, held("a"), now("b", true)), (Some(Order::Pause), held("b")));
        assert_eq!(decide(true, held("a"), None), (None, held("a")));
    }

    #[test]
    fn resumes_only_what_it_paused() {
        assert_eq!(decide(false, held("a"), now("a", false)), (Some(Order::Play), None));
        assert_eq!(decide(false, None, now("a", false)), (None, None)); // stopped by the user
        assert_eq!(decide(false, held("a"), now("a", true)), (None, None)); // already playing
        assert_eq!(decide(false, held("a"), now("b", false)), (None, None)); // another app
        assert_eq!(decide(false, held("a"), None), (None, None));
    }

    #[test]
    fn reads_the_state() {
        assert_eq!(parse("1 com.google.Chrome\n"), now("com.google.Chrome", true));
        assert_eq!(parse("0 com.apple.Music"), now("com.apple.Music", false));
        for nothing in ["", "1 ", "0", "error x"] {
            assert_eq!(parse(nothing), None);
        }
    }
}
