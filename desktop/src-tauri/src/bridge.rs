//! Local HTTP bridge the Eurus MCP tools call, plus the LiveKit
//! access token (official `livekit-api` SDK).

use crate::app::{self, content, sessions, windows};
use serde_json::{json, Value};
use tauri::AppHandle;

/// (method, path, what it calls) — also the config graph's bridge-endpoint nodes.
pub const ROUTES: [(&str, &str, &[&str]); 12] = [
    ("POST", "/content/show", &["contentShow"]),
    ("POST", "/content/close", &["contentClose"]),
    ("GET", "/content/list", &["contentList"]),
    ("POST", "/content/close-by-source", &["contentCloseBySource"]),
    ("POST", "/surface/confirm", &["surfaceConfirm"]),
    ("GET", "/editor/context", &["editorGetContext"]),
    ("GET", "/clipboard/read", &["clipboardRead"]),
    ("GET", "/sessions/list", &["sessionsList"]),
    ("POST", "/sessions/create", &["sessionsCreate"]),
    ("POST", "/sessions/send", &["sessionsSend"]),
    ("POST", "/sessions/cancel", &["sessionsCancel"]),
    ("POST", "/voice", &["externalVoice"]),
];

/// While an outside agent has the voice: this executable and the agent's session, one per line.
/// Claude Code's hook does nothing without it (docs/external-voice.md).
pub fn voice_hook_file() -> std::path::PathBuf {
    address_file().with_file_name("voice-hook")
}

/// One step of an outside agent's voice (`externalVoice` RPC of Eurus). The first `open` of each
/// agent asks the user.
async fn voice(app: &AppHandle, b: Value) -> Value {
    let client = b["client"].as_str().unwrap_or("").to_string();
    let op = b["op"].as_str().unwrap_or("").to_string();
    if client.is_empty() {
        return json!({ "ok": false, "code": "no_client" });
    }
    if op == "open" {
        let id = client.clone();
        if !app::main(app, move |_, st| st.voice_clients.contains(&id)).await {
            let name = b["name"].as_str().unwrap_or("un agente");
            let cwd = b["cwd"].as_str().unwrap_or("");
            let q = format!("¿Dejar que {name} te escuche y te hable con la voz de Eurus? ({cwd})");
            if !app::confirm::ask(app, q).await {
                return json!({ "ok": false, "code": "denied" });
            }
            let id = client.clone();
            app::main(app, move |_, st| { st.voice_clients.insert(id); }).await;
        }
    }
    let r = app::confirm::ask_input(app, "agent:rpc", vec![json!("externalVoice"), b], 12).await;
    if !r["code"].is_string() {
        return json!({ "ok": false, "code": "no_call", "error": r["rpcError"] });
    }
    if op == "open" && r["ok"] == true {
        if let Ok(exe) = std::env::current_exe() {
            let _ = std::fs::write(voice_hook_file(), format!("{}\n{client}\n", exe.display()));
        }
    } else if op == "close" && r["ok"] == true {
        let _ = std::fs::remove_file(voice_hook_file());
    }
    r
}

pub fn address_file() -> std::path::PathBuf {
    std::path::Path::new(&app::home()).join(".eurus").join("bridge.json")
}

fn write_address(path: &std::path::Path, port: u16) -> std::io::Result<()> {
    use std::io::Write;
    if let Some(dir) = path.parent() {
        std::fs::create_dir_all(dir)?;
    }
    let tmp = path.with_extension("json.tmp");
    let _ = std::fs::remove_file(&tmp);
    let mut options = std::fs::OpenOptions::new();
    options.write(true).create_new(true);
    #[cfg(unix)]
    std::os::unix::fs::OpenOptionsExt::mode(&mut options, 0o600);
    options.open(&tmp)?.write_all(json!({ "port": port, "token": token() }).to_string().as_bytes())?;
    std::fs::rename(&tmp, path)
}

pub fn read_address(path: &std::path::Path) -> Option<(u64, String)> {
    let v: Value = serde_json::from_str(&std::fs::read_to_string(path).ok()?).ok()?;
    Some((v["port"].as_u64()?, v["token"].as_str()?.to_string()))
}

pub fn token() -> &'static str {
    static TOKEN: std::sync::OnceLock<String> = std::sync::OnceLock::new();
    TOKEN.get_or_init(|| {
        let mut bytes = [0u8; 16];
        if std::fs::File::open("/dev/urandom").and_then(|mut f| std::io::Read::read_exact(&mut f, &mut bytes)).is_err() {
            bytes.iter_mut().for_each(|b| *b = fastrand::u8(..));
        }
        bytes.iter().map(|b| format!("{b:02x}")).collect()
    })
}

/// Starts the bridge on 127.0.0.1 (random port). Each request runs on its own thread: some
/// wait for the user or an agent (confirm, sessions/send).
pub async fn start(app: AppHandle) -> Option<u16> {
    let server = match tiny_http::Server::http("127.0.0.1:0") {
        Ok(s) => s,
        Err(e) => {
            eprintln!("[MCP Bridge] Failed to start: {e}");
            return None;
        }
    };
    let _ = std::fs::remove_file(voice_hook_file()); // left by a run that did not end well
    let port = server.server_addr().to_ip().map(|a| a.port());
    eprintln!("[MCP Bridge] listening on port {}", port.unwrap_or(0));
    if let Some(Err(e)) = port.map(|p| write_address(&address_file(), p)) {
        eprintln!("[MCP Bridge] address not saved: {e}");
    }
    std::thread::spawn(move || {
        for mut req in server.incoming_requests() {
            let app = app.clone();
            std::thread::spawn(move || {
                // No CORS headers: only the `--eurus-mcp` children talk to the bridge, never a browser.
                let respond = |req: tiny_http::Request, status: u16, body: Value| {
                    let mut r = tiny_http::Response::from_string(body.to_string()).with_status_code(status);
                    if let Ok(h) = tiny_http::Header::from_bytes(&b"Content-Type"[..], &b"application/json"[..]) {
                        r = r.with_header(h);
                    }
                    let _ = req.respond(r);
                };
                let authorized = req.headers().iter().any(|h| h.field.equiv("X-Eurus-Token") && h.value.as_str() == token());
                if !authorized {
                    return respond(req, 401, json!({ "error": "unauthorized" }));
                }
                let method = req.method().as_str().to_uppercase();
                let path = req.url().split('?').next().unwrap_or("").to_string();
                let mut raw = String::new();
                let _ = std::io::Read::read_to_string(req.as_reader(), &mut raw);
                let body: Value = if raw.trim().is_empty() {
                    json!({})
                } else {
                    match serde_json::from_str(&raw) {
                        Ok(v) => v,
                        Err(_) => return respond(req, 500, json!({ "error": "Invalid JSON" })),
                    }
                };
                let (status, out) = tauri::async_runtime::block_on(route(&app, &method, &path, body));
                respond(req, status, out);
            });
        }
    });
    port
}

async fn route(app: &AppHandle, method: &str, path: &str, b: Value) -> (u16, Value) {
    let s = |k: &str| b[k].as_str().filter(|v| !v.is_empty()).map(String::from);
    let bad = |msg: &str| (400, json!({ "error": msg }));
    match (method, path) {
        ("POST", "/content/show") => match content::show(app, b.clone()).await {
            // `path`: the file the window follows (inline text lands in a temp file); edit it to update the window.
            Ok(Some(id)) => {
                let id2 = id.clone();
                let path = app::main(app, move |_, st| st.contents.get(&id2).map(|c| c.data["path"].clone())).await;
                (200, json!({ "windowId": id, "path": path }))
            }
            Ok(None) => (200, json!({ "windowId": null })),
            Err(e) => {
                eprintln!("[MCP Bridge] POST /content/show error: {e}");
                (500, json!({ "error": e }))
            }
        },
        ("POST", "/content/close") => {
            let Some(id) = s("windowId") else { return bad("windowId required") };
            app::main(app, move |app, st| windows::close(app, st, &id)).await;
            (200, json!({ "ok": true }))
        }
        ("GET", "/content/list") => (200, app::main(app, |app, st| content::list(app, st)).await),
        ("POST", "/content/close-by-source") => {
            let Some(id) = s("sourceId") else { return bad("sourceId required") };
            (200, app::main(app, move |app, st| content::close_by_source(app, st, &id)).await)
        }
        ("POST", "/surface/confirm") => {
            let Some(q) = s("question") else { return bad("question required") };
            (200, json!({ "confirmed": app::confirm::ask(app, q).await }))
        }
        ("GET", "/editor/context") => (200, app::main(app, |app, st| sessions::editor_get_context(app, st)).await),
        ("GET", "/clipboard/read") => (200, json!({ "items": app::main(app, |_, st| st.clipboard.iter().take(10).cloned().collect::<Vec<_>>()).await })),
        ("GET", "/sessions/list") => (200, json!({ "sessions": app::main(app, |app, st| sessions::sessions_list(app, st, false)).await })),
        // Eurus' MCP session tools go to the core, which owns the sessions.
        ("POST", "/sessions/create") => {
            let r = app::core_link::call("open", json!({ "cwd": s("cwd"), "message": s("message"), "isolate": true })).await;
            (200, json!({ "session": r.unwrap_or_else(|e| json!({ "session": null, "error": e })) }))
        }
        ("POST", "/sessions/send") => {
            let (Some(session), Some(message)) = (s("session"), s("message")) else { return bad("session and message required") };
            let turn = format!("turn-{}-{}", app::now_ms(), app::rand36(6));
            let r = app::core_link::call("prompt", json!({ "id": session, "content": message, "turnId": turn, "wait": 60 })).await;
            (200, json!({ "response": r.unwrap_or_else(|e| json!({ "response": null, "error": e })) }))
        }
        ("POST", "/sessions/cancel") => {
            let Some(id) = s("sessionId") else { return bad("sessionId required") };
            (200, app::main(app, move |app, st| sessions::sessions_cancel(app, st, &id)).await)
        }
        ("POST", "/voice") => (200, voice(app, b).await),
        _ => (404, json!({ "error": "Not found" })),
    }
}

const DEPARTURE_SECS: u32 = 120;

/// A room (and who joins it) nobody has used: Eurus starts a new session there.
pub fn fresh_room() -> (String, String) {
    (format!("voice_room_{}", fastrand::u32(..10_000)), format!("voice_user_{}", fastrand::u32(..10_000)))
}

/// `livekit:get-connection-details`: a 15-minute token for a fresh room, with the brain's
/// runtime config (selected MCPs + ACP profile/cwd/model) as room metadata. `room`: the room and
/// identity to join.
pub fn livekit_connection_details(resume: bool, rejoin: bool, (room, identity): (String, String)) -> Result<Value, String> {
    use livekit_api::access_token::{AccessToken, VideoGrants};
    let settings = crate::store::read();
    let lk = &settings["livekit"];
    let (Some(url), Some(key), Some(secret)) = (lk["serverUrl"].as_str(), lk["apiKey"].as_str(), lk["apiSecret"].as_str()) else {
        return Err("LiveKit no está configurado (Ajustes → LiveKit).".into());
    };
    if url.is_empty() || key.is_empty() || secret.is_empty() {
        return Err("LiveKit no está configurado (Ajustes → LiveKit).".into());
    }
    let brain = &settings["brainConfig"];
    // The app's active servers are Eurus's; `codeAgents` only adds them to the ACP sessions.
    let mcp_servers: Vec<Value> = settings["mcpServers"].as_object().into_iter().flatten().filter_map(|(id, entry)| {
        let entry = entry.as_object()?;
        if entry.get("disabled") == Some(&json!(true)) {
            return None;
        }
        let mut v = json!({ "id": id });
        for (k, val) in entry {
            v[k] = val.clone();
        }
        Some(v)
    }).collect();
    let acp_profile = brain["acpProfileId"].as_str().and_then(crate::store::profile_by_id).map(|p| json!({
        "id": p["id"], "name": p["name"], "command": p["command"],
        "args": if p["args"].is_array() { p["args"].clone() } else { json!([]) },
        "env": if p["env"].is_object() { p["env"].clone() } else { json!({}) },
        "modelId": brain["modelId"], "cwd": brain["cwd"],
    }));
    let metadata = json!({ "mcpServers": mcp_servers, "acpProfile": acp_profile, "resume": resume }).to_string();
    let token = AccessToken::with_api_key(key, secret)
        .with_identity(&identity)
        .with_name("quickstart-username")
        .with_ttl(std::time::Duration::from_secs(15 * 60))
        .with_grants(VideoGrants {
            room: room.clone(),
            room_join: true,
            // The orb publishes its `eurus.state.*` attributes; without this the server rejects them.
            can_update_own_metadata: Some(true),
            ..Default::default()
        })
        .with_room_config(livekit_protocol::RoomConfiguration {
            metadata,
            departure_timeout: DEPARTURE_SECS,
            // With a name only the worker registered under it joins; empty = automatic dispatch.
            agents: lk["agentName"].as_str().filter(|n| !rejoin && !n.is_empty()).map(|name| livekit_protocol::RoomAgentDispatch {
                agent_name: name.into(),
                ..Default::default()
            }).into_iter().collect(),
            ..Default::default()
        })
        .to_jwt()
        .map_err(|e| e.to_string())?;
    Ok(json!({ "serverUrl": url, "participantToken": token, "rejoined": rejoin }))
}

#[cfg(test)]
mod tests {
    #[test]
    fn children_find_the_app_that_runs_now() {
        let dir = std::env::temp_dir().join(format!("eurus-bridge-{}", std::process::id()));
        let path = dir.join("bridge.json");
        assert!(super::read_address(&path).is_none());
        for port in [1111, 2222] {
            super::write_address(&path, port).unwrap();
            assert_eq!(super::read_address(&path), Some((port as u64, super::token().to_string())));
        }
        #[cfg(unix)]
        {
            use std::os::unix::fs::PermissionsExt;
            assert_eq!(std::fs::metadata(&path).unwrap().permissions().mode() & 0o777, 0o600);
        }
        let _ = std::fs::remove_dir_all(dir);
    }

    fn claims(resume: bool, rejoin: bool) -> serde_json::Value {
        use base64::Engine;
        let token = super::livekit_connection_details(resume, rejoin, super::fresh_room()).expect("defaults have keys");
        let jwt = token["participantToken"].as_str().unwrap();
        let raw = base64::engine::general_purpose::URL_SAFE_NO_PAD.decode(jwt.split('.').nth(1).unwrap()).unwrap();
        serde_json::from_slice(&raw).unwrap()
    }

    #[test]
    fn token_carries_room_and_metadata() {
        let claims = claims(true, false);
        assert_eq!(claims["video"]["roomJoin"], true);
        assert!(claims["video"]["room"].as_str().unwrap().starts_with("voice_room_"));
        assert!(claims["roomConfig"]["metadata"].as_str().unwrap().contains("\"resume\":true"));
        assert_eq!(claims["roomConfig"]["departureTimeout"], super::DEPARTURE_SECS);
    }

    #[test]
    fn rejoining_dispatches_no_agent() {
        assert!(claims(false, true)["roomConfig"]["agents"].as_array().is_none_or(|agents| agents.is_empty()));
    }
}
