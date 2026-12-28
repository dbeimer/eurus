//! The desktop as a client of the ACP host that owns the code agents (`eurus-agent/eurus/code_agents/host`, contract in
//! `eurus-agent/docs/acp.md`): one socket connection, requests by `req`, events to the main
//! thread. Started at setup; reconnects if it goes away (Eurus starts the ACP host).

use super::*;
use std::sync::Mutex as StdMutex;
use std::time::Duration;
use tokio::io::{AsyncBufReadExt, AsyncWriteExt, BufReader};
use tokio::sync::mpsc;

#[derive(Default)]
struct Link {
    tx: Option<mpsc::UnboundedSender<String>>,
    waiters: HashMap<u64, oneshot::Sender<Value>>,
    next: u64,
}

static LINK: StdMutex<Option<Link>> = StdMutex::new(None);

fn with<R>(f: impl FnOnce(&mut Link) -> R) -> R {
    let mut g = LINK.lock().unwrap_or_else(|e| e.into_inner());
    f(g.get_or_insert_with(Link::default))
}

/// One ACP host op. Waits up to 10 s for the connection, then up to 5 min for the answer
/// (`open` spawns an agent and may create a worktree). `{error}` answers become `Err`.
pub async fn call(op: &str, mut args: Value) -> Result<Value, String> {
    let (tx, rx) = oneshot::channel();
    let mut tx = Some(tx);
    let mut sent = false;
    for _ in 0..100 {
        sent = with(|l| {
            let Some(out) = l.tx.clone() else { return false };
            l.next += 1;
            let req = l.next;
            if !args.is_object() {
                args = json!({});
            }
            args["req"] = json!(req);
            args["op"] = json!(op);
            l.waiters.insert(req, tx.take().expect("sent once"));
            let _ = out.send(args.to_string());
            true
        });
        if sent {
            break;
        }
        tokio::time::sleep(Duration::from_millis(100)).await;
    }
    if !sent {
        return Err("El host ACP no responde".into());
    }
    let reply = tokio::time::timeout(Duration::from_secs(300), rx).await
        .map_err(|_| format!("acp-host {op}: timeout"))?
        .map_err(|_| "El host ACP se desconectó".to_string())?;
    match reply["error"].as_str() {
        Some(e) if reply.get("session").is_none() => Err(e.to_string()),
        _ => Ok(reply),
    }
}

/// Fire and forget (answers and errors are only logged).
pub fn send(op: &'static str, args: Value) {
    spawn(async move {
        if let Err(e) = call(op, args).await {
            eprintln!("[acp-host] {op}: {e}");
        }
    });
}

/// At setup, once the bridge port is known: connect for good.
pub fn start(app: AppHandle) {
    spawn(async move {
        loop {
            let path = std::path::PathBuf::from(super::home()).join(".eurus").join("acp.sock");
            let stream = match tokio::net::UnixStream::connect(&path).await {
                Ok(s) => s,
                Err(_) => {
                    // Eurus starts the ACP host (`python -m eurus.code_agents.host`); the app only waits.
                    tokio::time::sleep(Duration::from_secs(2)).await;
                    continue;
                }
            };
            let (read, mut write) = stream.into_split();
            let (tx, mut rx) = mpsc::unbounded_channel::<String>();
            with(|l| l.tx = Some(tx));
            let writer = tokio::spawn(async move {
                while let Some(mut line) = rx.recv().await {
                    line.push('\n');
                    if write.write_all(line.as_bytes()).await.is_err() {
                        break;
                    }
                }
            });
            let app2 = app.clone();
            spawn(async move {
                let port = main(&app2, |_, st| st.bridge_port).await;
                let mcp = port.and_then(|_| crate::acp::eurus_mcp_entry());
                if let Err(e) = call("hello", json!({ "eurusMcp": mcp, "questions": true })).await {
                    eprintln!("[acp-host] hello: {e}");
                }
                sessions::on_core_connected(&app2).await;
            });
            let mut lines = BufReader::new(read).lines();
            while let Ok(Some(line)) = lines.next_line().await {
                let Ok(msg) = serde_json::from_str::<Value>(&line) else { continue };
                match msg["req"].as_u64() {
                    Some(req) => {
                        if let Some(w) = with(|l| l.waiters.remove(&req)) {
                            let _ = w.send(msg);
                        }
                    }
                    None => on_main(&app, move |app, st| sessions::on_core_event(app, st, msg)),
                }
            }
            writer.abort();
            with(|l| {
                l.tx = None;
                l.waiters.clear(); // their callers get "disconnected"
            });
            eprintln!("[acp-host] disconnected; reconnecting");
            on_main(&app, |app, st| sessions::on_core_lost(app, st));
            tokio::time::sleep(Duration::from_millis(500)).await;
        }
    });
}
