//! MCP with the official SDK (`rmcp`) and the MCP probe in Settings.
//!
//! Server: agents spawn this same executable with `--eurus-mcp`. Each `eurus_*` tool forwards to the app's HTTP bridge
//! (`EURUS_BRIDGE_PORT`), which owns the windows and sessions.

use rmcp::model::{CallToolRequestParams, CallToolResult, ContentBlock as Content, ListToolsResult, PaginatedRequestParams, ServerCapabilities, Tool};
use rmcp::service::RequestContext;
use rmcp::{RoleServer, ServerHandler, ServiceExt};
use serde_json::{json, Map, Value};
use std::sync::Arc;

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

struct EurusTools {
    port: String,
    token: String,
    http: reqwest::Client,
}

impl EurusTools {
    async fn call(&self, method: &str, path: &str, body: Value) -> Result<Value, String> {
        let url = format!("http://127.0.0.1:{}{}", self.port, path);
        let req = if method == "GET" { self.http.get(url) } else { self.http.post(url).json(&body) };
        let req = req.header("X-Eurus-Token", &self.token);
        let text = req.send().await.map_err(|e| e.to_string())?.text().await.map_err(|e| e.to_string())?;
        Ok(serde_json::from_str(&text).unwrap_or_else(|_| json!({ "raw": text })))
    }
}

impl ServerHandler for EurusTools {
    fn get_info(&self) -> rmcp::model::ServerConfig {
        rmcp::model::ServerConfig::new(ServerCapabilities::builder().enable_tools().build())
    }

    async fn list_tools(&self, _r: Option<PaginatedRequestParams>, _c: RequestContext<RoleServer>) -> Result<ListToolsResult, rmcp::ErrorData> {
        let tools = tools_for(&session_kind()).into_iter().map(|(name, desc, schema)| {
            Tool::new(name, desc, Arc::new(schema.as_object().cloned().unwrap_or_default()))
        }).collect();
        Ok(ListToolsResult { tools, ..Default::default() })
    }

    async fn call_tool(&self, r: CallToolRequestParams, _c: RequestContext<RoleServer>) -> Result<rmcp::model::CallToolResponse, rmcp::ErrorData> {
        let args = Value::Object(r.arguments.clone().unwrap_or_else(Map::new));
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

/// `--eurus-mcp`: stdio MCP server for the agents. Returns when stdin closes.
pub fn run_server() {
    let Ok(port) = std::env::var("EURUS_BRIDGE_PORT") else {
        eprintln!("[eurus-mcp] EURUS_BRIDGE_PORT not set, exiting");
        std::process::exit(1);
    };
    let rt = tokio::runtime::Runtime::new().expect("tokio runtime");
    rt.block_on(async move {
        let token = std::env::var("EURUS_BRIDGE_TOKEN").unwrap_or_default();
        let server = EurusTools { port, token, http: reqwest::Client::new() };
        match server.serve(rmcp::transport::stdio()).await {
            Ok(running) => { let _ = running.waiting().await; }
            Err(e) => eprintln!("[eurus-mcp] {e}"),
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
    let listed = tokio::time::timeout(std::time::Duration::from_secs(10), list_remote_tools(&config)).await;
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
    let client = if is_http(config) {
        use rmcp::transport::{streamable_http_client::StreamableHttpClientTransportConfig, StreamableHttpClientTransport};
        let mut headers = std::collections::HashMap::new();
        for (k, v) in config["headers"].as_object().into_iter().flatten() {
            if let (Ok(name), Ok(value)) = (http::HeaderName::try_from(k.as_str()), http::HeaderValue::try_from(v.as_str().unwrap_or(""))) {
                headers.insert(name, value);
            }
        }
        let cfg = StreamableHttpClientTransportConfig::with_uri(config["url"].as_str().unwrap_or("")).custom_headers(headers);
        ().serve(StreamableHttpClientTransport::from_config(cfg)).await.map_err(|e| e.to_string())?
    } else {
        let mut cmd = tokio::process::Command::new(config["command"].as_str().unwrap_or(""));
        for a in config["args"].as_array().into_iter().flatten() {
            cmd.arg(a.as_str().unwrap_or(""));
        }
        for (k, v) in config["env"].as_object().into_iter().flatten() {
            cmd.env(k, v.as_str().unwrap_or(""));
        }
        let transport = rmcp::transport::TokioChildProcess::new(cmd).map_err(|e| e.to_string())?;
        ().serve(transport).await.map_err(|e| e.to_string())?
    };
    let tools = client.list_all_tools().await.map_err(|e| e.to_string())?;
    let _ = client.cancel().await;
    Ok(tools.into_iter().map(|t| json!({ "name": t.name, "description": t.description.unwrap_or_default() })).collect())
}

#[cfg(test)]
mod tests {
    use super::*;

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
}
