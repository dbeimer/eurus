
use rmcp::model::{CallToolRequestParams, CallToolResult, ClientConfig, ContentBlock as Content, ListToolsResult, PaginatedRequestParams, ProtocolVersion, ServerCapabilities, Tool};
use rmcp::service::RequestContext;
use rmcp::{RoleServer, ServerHandler, ServiceExt};
use serde_json::{json, Map, Value};
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::{Arc, Mutex};
use std::time::{Duration, Instant};

/// The tools: name, description, input schema, bridge route and how args map to the body.
pub fn tools() -> Vec<(&'static str, &'static str, Value)> {
    let path = |d: &str| json!({ "type": "string", "description": d });
    vec![
        ("eurus_show_image", "Show an image file in a floating overlay window. Use when you want to display an image to the user.",
            json!({ "type": "object", "properties": { "path": path("Absolute path to the image file"), "title": path("Window title"), "mimeType": path("Image MIME type (e.g. image/png)") }, "required": ["path"] })),
        ("eurus_show_gallery", "Show several image files together as a grid in a floating window; clicking one enlarges it. Use for comparing or browsing images.",
            json!({ "type": "object", "properties": { "paths": { "type": "array", "items": { "type": "string" }, "description": "Absolute paths to the image files" }, "title": path("Window title") }, "required": ["paths"] })),
        ("eurus_show_audio", "Play an audio file in a floating window with native playback controls. Use when you want the user to listen to a clip.",
            json!({ "type": "object", "properties": { "path": path("Absolute path to the audio file"), "title": path("Window title"), "mimeType": path("Audio MIME type (e.g. audio/mpeg)") }, "required": ["path"] })),
        ("eurus_show_video", "Play a video file in a floating window with native playback controls. Use when you want the user to watch a clip.",
            json!({ "type": "object", "properties": { "path": path("Absolute path to the video file"), "title": path("Window title"), "mimeType": path("Video MIME type (e.g. video/mp4)") }, "required": ["path"] })),
        ("eurus_show_text", "Show text or code in a floating editor window with syntax highlighting. The text is saved to a temp file whose path is returned; the window follows that file, so edit the file to update it. To show an existing file use its path without content.",
            json!({ "type": "object", "properties": { "content": path("The text content to display; omit to show the file at path"), "title": path("Window title"), "path": path("File to show, or with content only its extension (language)"), "language": path("Language for syntax highlighting (e.g. typescript, python)") } })),
        ("eurus_show_markdown", "Show rendered markdown in a floating window. The markdown is saved to a temp file whose path is returned; the window follows that file, so edit the file to update it.",
            json!({ "type": "object", "properties": { "content": path("Markdown content to render; omit to show the file at path"), "title": path("Window title"), "path": path("Markdown file to show") } })),
        ("eurus_show_diff", "Show a visual side-by-side diff between two texts. Use when comparing file versions or showing changes.",
            json!({ "type": "object", "properties": { "oldText": path("Original text (left side)"), "newText": path("Modified text (right side)"), "title": path("Window title"), "path": path("File path for context") }, "required": ["oldText", "newText"] })),
        ("eurus_show_3d", "Show a 3D model file (GLTF, GLB, OBJ, FBX) in a floating viewer window with orbit controls. Use when you want to display a 3D model to the user.",
            json!({ "type": "object", "properties": { "path": path("Absolute path to the 3D model file (.glb, .gltf, .obj, .fbx)"), "title": path("Window title") }, "required": ["path"] })),
        ("eurus_close_window", "Close a specific floating content window by its ID.",
            json!({ "type": "object", "properties": { "windowId": path("ID of the window to close") }, "required": ["windowId"] })),
        ("eurus_list_windows", "List all open floating content windows. Returns window IDs, titles, and types.",
            json!({ "type": "object", "properties": {} })),
        ("eurus_close_by_source", "Close all floating windows that were opened by a specific source. Useful for cleanup.",
            json!({ "type": "object", "properties": { "sourceId": path("Source identifier to match") }, "required": ["sourceId"] })),
        ("eurus_confirm", "Show a confirmation dialog to the user and wait for their yes/no response. Use when you need explicit user approval before proceeding.",
            json!({ "type": "object", "properties": { "question": path("The question to ask the user") }, "required": ["question"] })),
        ("eurus_get_editor_context", "Get the active editor context: which file is open, selected text, cursor position, language, and which agent sessions are working in that project directory.",
            json!({ "type": "object", "properties": {} })),
        ("eurus_read_clipboard", "Read the current contents of the user's clipboard.",
            json!({ "type": "object", "properties": {} })),
        ("eurus_list_sessions", "List all active agent sessions managed by Eurus.",
            json!({ "type": "object", "properties": {} })),
        ("eurus_create_session", "Create a new agent session. Optionally set a working directory and initial message.",
            json!({ "type": "object", "properties": { "cwd": path("Working directory for the new session"), "message": path("Initial message to send to the session") } })),
        ("eurus_send_to_session", "Send a message to another active agent session and wait for its response. Use for orchestrating work across multiple agents.",
            json!({ "type": "object", "properties": { "session": path("Session ID to send the message to"), "message": path("Message to send") }, "required": ["session", "message"] })),
        ("eurus_cancel_session", "Cancel a running agent session.",
            json!({ "type": "object", "properties": { "sessionId": path("ID of the session to cancel") }, "required": ["sessionId"] })),
    ]
}

/// Tools a task session does not get: they open, write to or stop other sessions, which are not
/// write-protected. The ACP host marks those sessions with `EURUS_SESSION_KIND=task`.
const SESSION_CONTROL: [&str; 3] = ["eurus_create_session", "eurus_send_to_session", "eurus_cancel_session"];

/// Eurus' ears and voice (docs/external-voice.md), only for agents outside Eurus.
const VOICE: [&str; 3] = ["eurus_listen", "eurus_speak", "eurus_voice_stop"];

pub fn voice_tools() -> Vec<(&'static str, &'static str, Value)> {
    vec![
        ("eurus_listen", "Listen to the user through Eurus' microphone and return what they say as text. The first call asks the user for permission and turns voice mode on. Use it to hold a spoken conversation: answer with eurus_speak, then call it again. In voice mode the user does not read your screen: they only hear what goes through eurus_speak, never your normal text. What the user says while you work reaches you between two steps or with the next call: you decide whether it means stop, correct what you are doing, or something for later. Your permissions are asked aloud too, and what they answer reaches you as the reason of a refusal. Results: `heard` (with `text`), `silence` (nobody spoke before the timeout), `unspoken` (you have not said your answer aloud: call eurus_speak with it, then listen again), `mic_muted`, `elsewhere` (another device is listening), `busy` (another agent has the voice), `denied`, `no_call` (the Eurus app has no call open), `text_mode`, `unsupported`. After anything but `heard` or `unspoken`, do not insist: go on in writing.",
            json!({ "type": "object", "properties": { "timeout": { "type": "number", "description": "Seconds of silence to wait for the user, 5 to 600 (default 120). Outside Claude Code it is 45 at most, because other agents cut longer tool calls: call it again to keep waiting." } } })),
        ("eurus_speak", "Say a text aloud with Eurus' voice. In voice mode it is the only way to answer: put every answer here and do not write it as normal text too. It returns at once and speaks in order, so make one call per sentence, all in the same message and with eurus_listen last: each sentence sounds as soon as you write it. Before long work, say in one sentence what you are going to do. Plain short spoken sentences, without code, paths or lists. `interrupted` means the user said something meanwhile: say no more of that answer and call eurus_listen to read it.",
            json!({ "type": "object", "properties": { "text": { "type": "string", "description": "What to say, in plain spoken language" }, "more": { "type": "boolean", "description": "True when more sentences of the same answer follow" } }, "required": ["text"] })),
        ("eurus_voice_stop", "Turn voice mode off and give the microphone and the voice back to Eurus. Call it when the spoken conversation ends.",
            json!({ "type": "object", "properties": {} })),
    ]
}

fn hosted() -> bool {
    std::env::var("EURUS_HOSTED").is_ok()
}

fn allowed(tool: &str, kind: &str) -> bool {
    kind != "task" || !SESSION_CONTROL.contains(&tool)
}

pub fn tools_for(kind: &str) -> Vec<(&'static str, &'static str, Value)> {
    tools().into_iter().filter(|(name, _, _)| allowed(name, kind)).collect()
}

fn session_kind() -> String {
    std::env::var("EURUS_SESSION_KIND").unwrap_or_default()
}

/// (method, path, body) on the bridge for one tool call.
pub fn bridge_call(tool: &str, a: &Value) -> Option<(&'static str, &'static str, Value)> {
    let source = json!({ "sourceType": "mcp", "sourceId": "eurus" });
    // The agent runs this server in its project: inline text lands in that project's `.eurus/tmp`.
    let cwd = std::env::current_dir().ok().map(|d| d.to_string_lossy().to_string());
    let show = |kind: &str, extra: Value| {
        let mut body = json!({ "type": kind, "source": source });
        for (k, v) in extra.as_object().unwrap() {
            body[k] = v.clone();
        }
        Some(("POST", "/content/show", body))
    };
    match tool {
        "eurus_show_image" => show("image", json!({ "path": a["path"], "title": a["title"], "mimeType": a["mimeType"] })),
        "eurus_show_gallery" => show("gallery", json!({ "paths": a["paths"], "title": a["title"] })),
        "eurus_show_audio" => show("audio", json!({ "path": a["path"], "title": a["title"], "mimeType": a["mimeType"] })),
        "eurus_show_video" => show("video", json!({ "path": a["path"], "title": a["title"], "mimeType": a["mimeType"] })),
        "eurus_show_text" => show("text", json!({ "content": a["content"], "title": a["title"], "path": a["path"], "language": a["language"], "cwd": cwd })),
        "eurus_show_markdown" => show("markdown", json!({ "content": a["content"], "title": a["title"], "path": a["path"], "cwd": cwd })),
        "eurus_show_diff" => show("diff", json!({ "oldText": a["oldText"], "newText": a["newText"], "title": a["title"], "path": a["path"] })),
        "eurus_show_3d" => show("3d", json!({ "path": a["path"], "title": a["title"] })),
        "eurus_close_window" => Some(("POST", "/content/close", json!({ "windowId": a["windowId"] }))),
        "eurus_list_windows" => Some(("GET", "/content/list", Value::Null)),
        "eurus_close_by_source" => Some(("POST", "/content/close-by-source", json!({ "sourceId": a["sourceId"] }))),
        "eurus_confirm" => Some(("POST", "/surface/confirm", json!({ "question": a["question"] }))),
        "eurus_get_editor_context" => Some(("GET", "/editor/context", Value::Null)),
        "eurus_read_clipboard" => Some(("GET", "/clipboard/read", Value::Null)),
        "eurus_list_sessions" => Some(("GET", "/sessions/list", Value::Null)),
        "eurus_create_session" => Some(("POST", "/sessions/create", json!({ "cwd": a["cwd"], "message": a["message"] }))),
        "eurus_send_to_session" => Some(("POST", "/sessions/send", json!({ "session": a["session"], "message": a["message"] }))),
        "eurus_cancel_session" => Some(("POST", "/sessions/cancel", json!({ "sessionId": a["sessionId"] }))),
        _ => None,
    }
}

#[derive(Clone)]
struct EurusTools {
    http: reqwest::Client,
    /// Voice mode is on: the lease in Eurus is renewed until it ends.
    voice: Arc<AtomicBool>,
    /// The user spoke and has heard nothing back yet.
    unanswered: Arc<AtomicBool>,
    /// When the agent last got the user's words: what it started since is this turn's.
    turn: Arc<Mutex<Instant>>,
}

const LISTEN_POLL: f64 = 6.0; // seconds per poll, under LiveKit's RPC timeout

/// Who asks for the voice.
fn voice_client() -> String {
    std::env::var("CLAUDE_CODE_SESSION_ID").unwrap_or_else(|_| format!("mcp-{}", std::process::id()))
}

/// The name the user reads, from what the client calls itself.
fn agent_name(client: &str) -> String {
    let id = client.to_lowercase();
    let known = [("claude", "Claude Code"), ("codex", "Codex"), ("gemini", "Gemini CLI"), ("opencode", "OpenCode")];
    match known.iter().find(|(k, _)| id.starts_with(k)) {
        Some((_, name)) => name.to_string(),
        None if client.is_empty() => "Un agente externo".into(),
        None => client.into(),
    }
}

impl EurusTools {
    async fn voice_op(&self, mut body: Value) -> Result<Value, String> {
        body["client"] = json!(voice_client());
        self.call("POST", "/voice", body).await
    }

    async fn voice_call(&self, tool: &str, a: &Value, name: String, cancelled: impl std::future::Future<Output = ()>) -> Result<Value, String> {
        if tool == "eurus_voice_stop" {
            self.voice.store(false, Ordering::Relaxed);
            self.unanswered.store(false, Ordering::Relaxed);
            return self.voice_op(json!({ "op": "close" })).await;
        }
        // Agents forget and answer in writing, which the user does not see: said once per turn.
        if self.unanswered.swap(false, Ordering::Relaxed) && tool == "eurus_listen" {
            return Ok(json!({ "ok": false, "code": "unspoken" }));
        }
        let cwd = std::env::current_dir().map(|d| d.to_string_lossy().to_string()).unwrap_or_default();
        let opened = self.voice_op(json!({ "op": "open", "name": name, "cwd": cwd })).await?;
        if opened["ok"] != true {
            return Ok(opened);
        }
        self.voice.store(true, Ordering::Relaxed);
        if tool == "eurus_speak" {
            return self.voice_op(json!({ "op": "say", "text": a["text"], "final": a["more"] != true })).await;
        }
        // Codex cuts a tool call at 60 s by default; Claude Code waits for hours.
        let claude = std::env::var("CLAUDE_CODE_SESSION_ID").is_ok();
        let limit = Duration::from_secs_f64(a["timeout"].as_f64().unwrap_or(120.0).clamp(5.0, if claude { 600.0 } else { 45.0 }));
        let whole = Instant::now();
        let mut quiet = Duration::ZERO;
        tokio::pin!(cancelled);
        loop {
            let started = Instant::now();
            let r = tokio::select! {
                _ = &mut cancelled => return Err("cancelled".into()),
                r = self.voice_op(json!({ "op": "listen", "wait": LISTEN_POLL })) => r?,
            };
            if r["code"] == "silence" {
                // While someone talks (the agent's own answer included) the silence has not begun.
                quiet = if r["speaking"] == true { Duration::ZERO } else { quiet + started.elapsed() };
                if quiet < limit && (claude || whole.elapsed().as_secs() < 45) {
                    continue;
                }
            }
            self.unanswered.store(r["code"] == "heard", Ordering::Relaxed);
            *self.turn.lock().unwrap() = Instant::now();
            return Ok(r);
        }
    }

    /// The user spoke while a command runs: it is held at once and the model of
    /// Eurus' brain tells whether they meant to cut it, in any language. Cut, the agent sees a failed command and its
    /// hook tells it why; otherwise, or without an answer in time, the command goes on.
    // ponytail: only Claude Code, whose commands are known; the others learn it when they speak or listen.
    async fn judge_commands(self, text: Value, since: Duration) {
        #[cfg(unix)]
        let parent = std::os::unix::process::parent_id();
        #[cfg(not(unix))]
        let parent = 0;
        if parent == 0 || std::env::var("CLAUDE_CODE_SESSION_ID").is_err() {
            return;
        }
        let Some(ps) = ps().await else { return };
        let (groups, commands): (Vec<_>, Vec<_>) = commands_of(&ps, parent, since).into_iter().unzip();
        if groups.is_empty() {
            return; // nothing to cut: the hook holds the next step
        }
        let held = Held(groups);
        held.signal("-STOP");
        let verdict = tokio::select! {
            v = self.voice_op(json!({ "op": "judge", "text": text, "command": commands.join("\n") })) => v,
            _ = self.over(&held) => {
                let _ = self.voice_op(json!({ "op": "judge", "text": "" })).await;
                return;
            }
        };
        if verdict.is_ok_and(|v| v["code"] == "cut") {
            held.signal("-TERM");
            held.signal("-CONT"); // on hold it would not get the other
            // Decided: a newer phrase does not bring the command back.
            tokio::spawn(async move {
                tokio::time::sleep(Duration::from_millis(1500)).await;
                held.signal("-KILL");
            });
        }
    }

    /// The commands are gone (cut in the terminal) or the voice mode ended.
    async fn over(&self, held: &Held) {
        while self.voice.load(Ordering::Relaxed) && held.alive() {
            tokio::time::sleep(Duration::from_millis(300)).await;
        }
    }

    async fn call(&self, method: &str, path: &str, body: Value) -> Result<Value, String> {
        let (port, token) = crate::bridge::read_address(&crate::bridge::address_file()).ok_or("the Eurus app is not running")?;
        let url = format!("http://127.0.0.1:{port}{path}");
        let req = if method == "GET" { self.http.get(url) } else { self.http.post(url).json(&body) };
        let req = req.header("X-Eurus-Token", token);
        let text = req.send().await.map_err(|e| e.to_string())?.text().await.map_err(|e| e.to_string())?;
        Ok(serde_json::from_str(&text).unwrap_or_else(|_| json!({ "raw": text })))
    }
}

impl ServerHandler for EurusTools {
    fn get_info(&self) -> rmcp::model::ServerConfig {
        rmcp::model::ServerConfig::new(ServerCapabilities::builder().enable_tools().build())
    }

    async fn list_tools(&self, _r: Option<PaginatedRequestParams>, _c: RequestContext<RoleServer>) -> Result<ListToolsResult, rmcp::ErrorData> {
        let voice = if hosted() { vec![] } else { voice_tools() };
        let tools = tools_for(&session_kind()).into_iter().chain(voice).map(|(name, desc, schema)| {
            Tool::new(name, desc, Arc::new(schema.as_object().cloned().unwrap_or_default()))
        }).collect();
        Ok(ListToolsResult { tools, ..Default::default() })
    }

    async fn call_tool(&self, r: CallToolRequestParams, c: RequestContext<RoleServer>) -> Result<rmcp::model::CallToolResponse, rmcp::ErrorData> {
        let args = Value::Object(r.arguments.clone().unwrap_or_else(Map::new));
        if !hosted() && VOICE.contains(&&*r.name) {
            // What the agent calls itself (`claude-code`, `codex-mcp-client`…): new clients say it in
            // each request, the others in the handshake.
            let name = c.client_info().map(|i| i.title.unwrap_or(i.name));
            let name = agent_name(&name.unwrap_or_default());
            return Ok(match self.voice_call(&r.name, &args, name, c.ct.cancelled()).await {
                Ok(v) => CallToolResult::success(vec![Content::text(v.to_string())]),
                Err(e) => CallToolResult::error(vec![Content::text(format!("Voice error: {e}"))]),
            }.into());
        }
        let call = allowed(&r.name, &session_kind()).then(|| bridge_call(&r.name, &args)).flatten();
        let result = match call {
            None => CallToolResult::error(vec![Content::text(format!("Unknown tool: {}", r.name))]),
            Some((method, path, body)) => match self.call(method, path, body).await {
                Ok(v) => CallToolResult::success(vec![Content::text(v.to_string())]),
                Err(e) => {
                    eprintln!("[eurus-mcp] tool {} error: {e}", r.name);
                    CallToolResult::error(vec![Content::text(format!("Bridge error: {e}"))])
                }
            },
        };
        Ok(result.into())
    }
}

/// The commands Claude Code (`parent`) started in the last `since`, as (process group, command),
/// from `ps -axo pid=,ppid=,pgid=,etime=,command=`. Older ones, like a server left running, stay.
fn commands_of(ps: &str, parent: u32, since: Duration) -> Vec<(String, String)> {
    let secs = |etime: &str| etime.split(['-', ':']).rev().zip([1, 60, 3600, 86400])
        .map(|(n, unit)| n.parse::<u64>().unwrap_or(0) * unit).sum::<u64>();
    ps.lines().filter_map(|l| {
        let mut f = l.split_whitespace();
        let (pid, ppid, pgid, etime) = (f.next()?, f.next()?, f.next()?, f.next()?);
        // Its shells source this file; its MCP servers and hooks do not.
        let ours = ppid == parent.to_string() && pid == pgid && secs(etime) <= since.as_secs() && l.contains("/shell-snapshots/");
        ours.then(|| (pid.to_string(), l.split_once(" eval ").map_or(l, |(_, c)| c).chars().take(600).collect()))
    }).collect()
}

/// Commands on hold; they go on when this is dropped, whatever happened meanwhile.
struct Held(Vec<String>);

impl Held {
    /// True if it reached any of them.
    fn signal(&self, name: &str) -> bool {
        self.0.iter().filter(|g| {
            std::process::Command::new("kill").args([name, "--", &format!("-{g}")]).stderr(std::process::Stdio::null())
                .status().is_ok_and(|s| s.success())
        }).count() > 0
    }

    fn alive(&self) -> bool {
        self.signal("-0")
    }
}

impl Drop for Held {
    fn drop(&mut self) {
        self.signal("-CONT");
    }
}

/// `--eurus-voice-hook`: Claude Code's hook before each tool, after a failed one and when it asks
/// for a permission. If the user said something meanwhile, the agent reads it before it does
/// anything else. Any problem lets the tool, or the terminal's question, go on.
pub fn run_voice_hook() {
    let Ok(d) = serde_json::from_reader::<_, Value>(std::io::stdin()) else { return };
    let file = std::fs::read_to_string(crate::bridge::voice_hook_file()).unwrap_or_default();
    let Some(client) = hook_client(&d, file.lines().nth(1)) else { return };
    let Some((port, token)) = crate::bridge::read_address(&crate::bridge::address_file()) else { return };
    let Ok(rt) = tokio::runtime::Builder::new_current_thread().enable_all().build() else { return };
    let answer = rt.block_on(async {
        let http = reqwest::Client::new();
        let op = |mut body: Value, secs: u64| {
            body["client"] = json!(client);
            let r = http.post(format!("http://127.0.0.1:{port}/voice")).header("X-Eurus-Token", &token)
                .timeout(Duration::from_secs(secs)).json(&body).send();
            async { serde_json::from_str::<Value>(&r.await.ok()?.text().await.ok()?).ok() }
        };
        if d["hook_event_name"] == "PermissionRequest" {
            return ask_permission(&d, |body| op(body, 15)).await;
        }
        let said = op(json!({ "op": "take" }), 2).await?;
        Some(hook_answer(d["hook_event_name"].as_str().unwrap_or(""), said["text"].as_str()?))
    });
    if let Some(answer) = answer {
        println!("{answer}");
    }
}

/// Asked aloud while the terminal shows the same question: whoever answers first decides.
async fn ask_permission<F: std::future::Future<Output = Option<Value>>>(d: &Value, op: impl Fn(Value) -> F) -> Option<Value> {
    let id = format!("{}-{}", std::process::id(), d["session_id"].as_str().unwrap_or(""));
    let started = Instant::now();
    let agent = ps().await.and_then(|ps| grandparent(&ps, std::process::id()));
    loop {
        let r = op(json!({ "op": "permission", "id": id, "tool": d["tool_name"], "input": d["tool_input"].to_string(), "wait": 2 })).await?;
        if r["code"] != "asking" {
            return permission_answer(&r);
        }
        // Accepted by hand, its command runs or its result is written; Eurus stops asking without polls.
        let running = match (agent, ps().await) {
            (Some(agent), Some(ps)) => d["tool_name"] == "Bash" && !commands_of(&ps, agent, started.elapsed()).is_empty(),
            _ => false,
        };
        let transcript = d["transcript_path"].as_str().and_then(|p| std::fs::read_to_string(p).ok()).unwrap_or_default();
        if running || has_result(&transcript, d) {
            return None;
        }
    }
}

fn permission_answer(r: &Value) -> Option<Value> {
    let decision = match r["code"].as_str()? {
        "allow" => json!({ "behavior": "allow" }),
        "deny" => json!({ "behavior": "deny", "message": format!("Eurus asked the user aloud, in the voice mode of this conversation, and these are the user's own words: «{}». Do what they mean: if it is a no, leave it; if they correct you, change it; if they ask, answer with eurus_speak and try again.", r["text"].as_str().unwrap_or("")) }),
        _ => return None, // only the terminal can answer
    };
    Some(json!({ "hookSpecificOutput": { "hookEventName": "PermissionRequest", "decision": decision } }))
}

/// Whether the last call of this tool with this input already has a result in the transcript.
fn has_result(transcript: &str, d: &Value) -> bool {
    let blocks = |l: &str| serde_json::from_str::<Value>(l).ok().and_then(|v| v["message"]["content"].as_array().cloned()).unwrap_or_default();
    let mut results = std::collections::HashSet::new();
    for line in transcript.lines().rev() {
        for b in blocks(line) {
            if b["type"] == "tool_result" {
                results.insert(b["tool_use_id"].to_string());
            } else if b["type"] == "tool_use" && b["name"] == d["tool_name"] && b["input"] == d["tool_input"] {
                return results.contains(&b["id"].to_string());
            }
        }
    }
    false
}

async fn ps() -> Option<String> {
    let out = tokio::process::Command::new("ps").args(["-axo", "pid=,ppid=,pgid=,etime=,command="])
        .stdin(std::process::Stdio::null()).output().await.ok()?;
    Some(String::from_utf8_lossy(&out.stdout).into_owned())
}

/// Claude Code starts a shell that starts the hook.
fn grandparent(ps: &str, pid: u32) -> Option<u32> {
    let parent = |pid: u32| ps.lines().find_map(|l| {
        let mut f = l.split_whitespace();
        (f.next()? == pid.to_string()).then(|| f.next()?.parse().ok())?
    });
    parent(parent(pid)?)
}

/// The voice client to ask for; None for another session or Eurus' own tools. A subagent does not
/// get the user's words, but its permissions are asked like any other.
fn hook_client(d: &Value, session: Option<&str>) -> Option<String> {
    let id = d["session_id"].as_str().filter(|id| Some(*id) == session)?;
    let own = d["tool_name"].as_str().is_some_and(|t| VOICE.iter().any(|v| t.ends_with(v)));
    let subagent = d["agent_id"].is_string() && d["hook_event_name"] != "PermissionRequest";
    (!own && !subagent).then(|| id.to_string())
}

fn hook_answer(event: &str, text: &str) -> Value {
    let note = format!("The user just said aloud, while you were working: «{text}». This step was held or cut so that you read it first. Decide what it means: if they ask you to stop, stop; if they correct you, change course; if it is something to add or for later, repeat the step and go on. Tell them in one sentence with eurus_speak what you will do.");
    json!({ "hookSpecificOutput": if event == "PreToolUse" {
        json!({ "hookEventName": event, "permissionDecision": "deny", "permissionDecisionReason": note })
    } else {
        json!({ "hookEventName": event, "additionalContext": note })
    } })
}

/// `--eurus-mcp`: stdio MCP server for the agents. Returns when stdin closes.
pub fn run_server() {
    let rt = tokio::runtime::Runtime::new().expect("tokio runtime");
    rt.block_on(async move {
        let server = EurusTools { http: reqwest::Client::new(), voice: Arc::default(), unanswered: Arc::default(), turn: Arc::new(Mutex::new(Instant::now())) };
        let lease = server.clone();
        // Keeps the voice and learns at once what the user says while the agent works.
        tokio::spawn(async move {
            let mut judging: Option<tokio::task::JoinHandle<()>> = None;
            loop {
                let r = if lease.voice.load(Ordering::Relaxed) {
                    lease.voice_op(json!({ "op": "watch", "wait": LISTEN_POLL })).await.unwrap_or_default()
                } else {
                    Value::Null
                };
                if r["code"] == "said" {
                    let since = lease.turn.lock().unwrap().elapsed();
                    // A new phrase cancels the evaluation in progress: `text` brings all of them.
                    if let Some(before) = judging.take() {
                        before.abort();
                        let _ = before.await; // it lets go of the commands
                    }
                    judging = Some(tokio::spawn(lease.clone().judge_commands(r["text"].clone(), since)));
                } else if r["code"] != "open" {
                    tokio::time::sleep(Duration::from_secs(1)).await;
                }
            }
        });
        let voice = server.clone();
        match server.serve(rmcp::transport::stdio()).await {
            Ok(running) => { let _ = running.waiting().await; }
            Err(e) => eprintln!("[eurus-mcp] {e}"),
        }
        if voice.voice.load(Ordering::Relaxed) {
            let _ = voice.voice_op(json!({ "op": "close" })).await;
        }
    });
}

/// An MCP server entry is http when it says so, or when it gives a `url` and no `command`.
pub fn is_http(c: &Value) -> bool {
    c["type"] == "http" || (c["type"].is_null() && c["command"].is_null() && c["url"].is_string())
}

/// Settings → "probar": the tools an MCP server offers, `{ tools: [{name, description}] }`.
/// An OAuth server (`auth: "oauth"`, `id` = its connection) goes with the app's token; without
/// one, or on a 401, the answer is `{ needsAuth: true }`.
pub async fn probe(config: &Value) -> Value {
    let mut config = config.clone();
    if config["auth"] == "oauth" {
        let t = crate::oauth::token(config["id"].as_str().unwrap_or(""), false).await;
        let Some(token) = t["access_token"].as_str() else {
            return json!({ "needsAuth": true, "error": t["error"] });
        };
        config["headers"]["Authorization"] = json!(format!("Bearer {token}"));
    }
    let wait = std::time::Duration::from_secs(config["timeoutSecs"].as_u64().unwrap_or(10));
    let listed = tokio::time::timeout(wait, list_remote_tools(&config)).await;
    match listed {
        Ok(Ok(tools)) => json!({ "tools": tools }),
        Ok(Err(e)) if is_unauthorized(&e) => json!({ "needsAuth": true, "error": e }),
        Ok(Err(e)) => json!({ "error": e }),
        Err(_) => json!({ "error": "Timeout" }),
    }
}

fn is_unauthorized(error: &str) -> bool {
    let e = error.to_ascii_lowercase();
    e.contains("401") || e.contains("unauthorized") || e.contains("auth required")
}

async fn list_remote_tools(config: &Value) -> Result<Vec<Value>, String> {
    // rmcp's default is the latest version, which has no `initialize`: Google answers -32601.
    let me = ClientConfig::default().with_protocol_version(ProtocolVersion::LATEST_WITH_INITIALIZE);
    let client = if is_http(config) {
        use rmcp::transport::{streamable_http_client::StreamableHttpClientTransportConfig, StreamableHttpClientTransport};
        let mut headers = std::collections::HashMap::new();
        for (k, v) in config["headers"].as_object().into_iter().flatten() {
            if let (Ok(name), Ok(value)) = (http::HeaderName::try_from(k.as_str()), http::HeaderValue::try_from(v.as_str().unwrap_or(""))) {
                headers.insert(name, value);
            }
        }
        let cfg = StreamableHttpClientTransportConfig::with_uri(config["url"].as_str().unwrap_or("")).custom_headers(headers);
        me.serve(StreamableHttpClientTransport::from_config(cfg)).await.map_err(|e| e.to_string())?
    } else {
        let mut cmd = tokio::process::Command::new(config["command"].as_str().unwrap_or(""));
        for a in config["args"].as_array().into_iter().flatten() {
            cmd.arg(a.as_str().unwrap_or(""));
        }
        for (k, v) in config["env"].as_object().into_iter().flatten() {
            cmd.env(k, v.as_str().unwrap_or(""));
        }
        let transport = rmcp::transport::TokioChildProcess::new(cmd).map_err(|e| e.to_string())?;
        me.serve(transport).await.map_err(|e| e.to_string())?
    };
    let tools = client.list_all_tools().await.map_err(|e| e.to_string())?;
    let _ = client.cancel().await;
    Ok(tools.into_iter().map(|t| json!({ "name": t.name, "description": t.description.unwrap_or_default() })).collect())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn agents_go_by_the_name_the_user_knows() {
        assert_eq!(agent_name("claude-code"), "Claude Code");
        assert_eq!(agent_name("codex-mcp-client"), "Codex");
        assert_eq!(agent_name("zed"), "zed");
        assert_eq!(agent_name(""), "Un agente externo");
    }

    #[test]
    fn stopping_cuts_only_what_this_turn_runs() {
        let sh = "/bin/zsh -c source /u/.claude/shell-snapshots/s.sh && eval 'x'";
        let ps = format!("  10  5  10 00:03 {sh}\n  11  5  11 01:02:03 {sh}\n  12  5  12 00:03 /x/eurus --eurus-mcp\n  13  6  13 00:03 {sh}\n  14 5 14 1-00:00:01 {sh}\n");
        let one = |g: &str| (g.to_string(), "'x'".to_string());
        assert_eq!(commands_of(&ps, 5, Duration::from_secs(20)), [one("10")]);
        assert_eq!(commands_of(&ps, 5, Duration::from_secs(4000)), [one("10"), one("11")]);
    }

    #[test]
    fn the_hook_only_asks_for_the_session_in_voice_mode() {
        let d = json!({ "session_id": "s1", "tool_name": "Bash" });
        assert_eq!(hook_client(&d, Some("s1")).as_deref(), Some("s1"));
        assert!(hook_client(&d, Some("s2")).is_none() && hook_client(&d, None).is_none());
        assert!(hook_client(&json!({ "session_id": "s1", "agent_id": "a", "tool_name": "Bash" }), Some("s1")).is_none());
        assert!(hook_client(&json!({ "session_id": "s1", "tool_name": "mcp__eurus__eurus_listen" }), Some("s1")).is_none());
        let sub = json!({ "session_id": "s1", "agent_id": "a", "tool_name": "Bash", "hook_event_name": "PermissionRequest" });
        assert!(hook_client(&sub, Some("s1")).is_some());
        assert_eq!(hook_answer("PreToolUse", "para")["hookSpecificOutput"]["permissionDecision"], "deny");
        assert!(hook_answer("PostToolUseFailure", "para")["hookSpecificOutput"]["additionalContext"].as_str().unwrap().contains("para"));
    }

    #[test]
    fn a_permission_is_answered_by_voice_or_left_to_the_terminal() {
        let decision = |r: Value| permission_answer(&r).map(|a| a["hookSpecificOutput"]["decision"].clone());
        assert_eq!(decision(json!({ "code": "allow" })), Some(json!({ "behavior": "allow" })));
        let no = decision(json!({ "code": "deny", "text": "usa otra" })).unwrap();
        assert!(no["behavior"] == "deny" && no["message"].as_str().unwrap().contains("usa otra"));
        for code in ["terminal", "closed", "no_call"] {
            assert!(decision(json!({ "code": code })).is_none());
        }
        let d = json!({ "tool_name": "Bash", "tool_input": { "command": "ls" } });
        let call = |id: &str| json!({ "message": { "content": [{ "type": "tool_use", "id": id, "name": "Bash", "input": { "command": "ls" } }] } }).to_string();
        let done = json!({ "message": { "content": [{ "type": "tool_result", "tool_use_id": "1" }] } }).to_string();
        assert!(has_result(&format!("{}\n{done}", call("1")), &d));
        assert!(!has_result(&format!("{}\n{done}\n{}", call("1"), call("2")), &d)); // the same command again
        assert_eq!(grandparent(" 9 7 9 00:01 hook\n 7 3 7 00:01 sh\n 3 1 3 01:00 claude", 9), Some(3));
    }

    #[test]
    fn a_task_session_cannot_drive_other_sessions() {
        let names = |kind| tools_for(kind).into_iter().map(|t| t.0).collect::<Vec<_>>();
        for tool in SESSION_CONTROL {
            assert!(names("").contains(&tool), "{tool}");
            assert!(!names("task").contains(&tool), "{tool}");
            assert!(!allowed(tool, "task"));
        }
        assert_eq!(names("task").len(), names("code").len() - SESSION_CONTROL.len());
        assert!(names("task").contains(&"eurus_show_markdown"));
    }

    #[test]
    fn every_tool_maps_to_the_bridge() {
        for (name, _, schema) in tools() {
            assert!(bridge_call(name, &json!({})).is_some(), "{name}");
            assert_eq!(schema["type"], "object");
        }
        let (method, path, body) = bridge_call("eurus_show_markdown", &json!({ "content": "# x" })).unwrap();
        assert_eq!((method, path), ("POST", "/content/show"));
        assert_eq!(body["source"]["sourceType"], "mcp");
        assert!(bridge_call("nope", &json!({})).is_none());
        assert!(is_http(&json!({ "url": "https://x" })));
        assert!(!is_http(&json!({ "command": "npx", "url": "https://x" })));
        assert!(!is_http(&json!({ "type": "stdio", "url": "https://x" })));
        assert!(is_unauthorized("HTTP status client error (401 Unauthorized)"));
        assert!(!is_unauthorized("connection refused"));
    }

    /// Google's servers answer -32601 to `initialize` with a protocol version that no longer has it.
    #[tokio::test]
    async fn probe_asks_for_a_version_with_initialize() {
        let _ = rustls::crypto::ring::default_provider().install_default();
        let server = tiny_http::Server::http("127.0.0.1:0").unwrap();
        let url = format!("http://127.0.0.1:{}/mcp", server.server_addr().to_ip().unwrap().port());
        std::thread::spawn(move || {
            for mut req in server.incoming_requests() {
                let msg: Value = serde_json::from_reader(req.as_reader()).unwrap_or_default();
                let answer = match msg["method"].as_str() {
                    Some("initialize") if msg["params"]["protocolVersion"] != "2026-07-28" => json!({ "result": {
                        "protocolVersion": msg["params"]["protocolVersion"], "capabilities": { "tools": {} }, "serverInfo": { "name": "fake", "version": "1" } } }),
                    Some("tools/list") => json!({ "result": { "tools": [{ "name": "search", "inputSchema": { "type": "object" } }] } }),
                    _ if msg["id"].is_null() => {
                        let _ = req.respond(tiny_http::Response::empty(202));
                        continue;
                    }
                    _ => json!({ "error": { "code": -32601, "message": "Method not supported" } }),
                };
                let mut body = json!({ "jsonrpc": "2.0", "id": msg["id"] });
                body.as_object_mut().unwrap().extend(answer.as_object().unwrap().clone());
                let kind = tiny_http::Header::from_bytes("Content-Type", "application/json").unwrap();
                let _ = req.respond(tiny_http::Response::from_string(body.to_string()).with_header(kind));
            }
        });
        let out = probe(&json!({ "url": url })).await;
        assert_eq!(out["tools"][0]["name"], "search", "{out}");
    }
}
