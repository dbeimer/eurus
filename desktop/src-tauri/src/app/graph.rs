//! Config graph (`config:get-graph` and its edits) and the static analysis behind it.
//!
//! Eurus tools and bridge routes come from their own tables, backend modules are the Rust
//! files, and the frontend (api, hooks, windows, components) is parsed from its sources.
// ponytail: sources are read from the repo next to src-tauri (dev). A packaged build has no
// sources and shows only the configuration and table-derived nodes.

use super::*;
use regex::Regex;
use std::path::{Path, PathBuf};

fn root() -> PathBuf {
    Path::new(env!("CARGO_MANIFEST_DIR")).join("..")
}

fn read(p: &Path) -> String {
    std::fs::read_to_string(p).unwrap_or_default()
}

fn rel(p: &Path) -> String {
    p.strip_prefix(root()).map(|r| r.to_string_lossy().to_string()).unwrap_or_else(|_| p.to_string_lossy().to_string())
}

// ── Annotation tags (`@graph-group`, `@graph-summary`, `@graph-hidden`, `@graph-edge`) ──

fn parse_tags(body: &str) -> Option<Value> {
    let mut tags = serde_json::Map::new();
    let mut edges = Vec::new();
    let tag_re = Regex::new(r"^@graph-(\w+)(?:\s+(.*))?$").unwrap();
    for raw in body.lines() {
        let line = raw.trim_start().trim_start_matches('*').trim();
        let Some(c) = tag_re.captures(line) else { continue };
        let value = c.get(2).map_or("", |m| m.as_str()).trim().to_string();
        match &c[1] {
            "hidden" => { tags.insert("hidden".into(), json!(true)); }
            "edge" => {
                let mut to = None;
                let mut kind = "logical".to_string();
                for part in value.split_whitespace() {
                    if let Some((k, v)) = part.split_once('=') {
                        if k == "to" { to = Some(v.to_string()); }
                        if k == "kind" { kind = v.to_string(); }
                    }
                }
                if let Some(to) = to { edges.push(json!({ "to": to, "kind": kind })); }
            }
            key => { tags.insert(key.into(), if value.is_empty() { json!(true) } else { json!(value) }); }
        }
    }
    if !edges.is_empty() {
        tags.insert("edges".into(), Value::Array(edges));
    }
    (!tags.is_empty()).then(|| Value::Object(tags))
}

/// The `/** … */` block right before `index` (only whitespace between).
fn preceding_tags(src: &str, index: usize) -> Value {
    let re = Regex::new(r"/\*\*([\s\S]*?)\*/").unwrap();
    let mut chosen = Value::Null;
    for m in re.captures_iter(src) {
        let whole = m.get(0).unwrap();
        if whole.end() >= index {
            break;
        }
        if src[whole.end()..index].trim().is_empty() {
            if let Some(t) = parse_tags(&m[1]) {
                chosen = t;
            }
        }
    }
    chosen
}

// ── Frontend ────────────────────────────────────────────────────────────────

fn parse_api() -> Vec<(String, String, String, Value)> {
    let src = read(&root().join("src").join("api.ts"));
    let mut out = Vec::new();
    let invoke = Regex::new(r#"(?m)^\s*(\w+):\s*[^=\n]*=>\s*(invoke|send)\(\s*['"]([^'"]+)['"]"#).unwrap();
    for c in invoke.captures_iter(&src) {
        let dir = if &c[2] == "invoke" { "invoke" } else { "send" };
        out.push((c[3].to_string(), dir.to_string(), c[1].to_string(), preceding_tags(&src, c.get(0).unwrap().start())));
    }
    let on = Regex::new(r#"(?m)^\s*(\w+):\s*\([^)]*\)\s*=>\s*on\(\s*['"]([^'"]+)['"]"#).unwrap();
    for c in on.captures_iter(&src) {
        out.push((c[2].to_string(), "listen".to_string(), c[1].to_string(), preceding_tags(&src, c.get(0).unwrap().start())));
    }
    out
}

fn ts_files(dir: &Path, recursive: bool, base: &str, out: &mut Vec<(PathBuf, String, String)>) {
    let Ok(rd) = std::fs::read_dir(dir) else { return };
    let mut entries: Vec<_> = rd.flatten().collect();
    entries.sort_by_key(|e| e.file_name());
    for e in entries {
        let p = e.path();
        let name = e.file_name().to_string_lossy().to_string();
        if p.is_dir() {
            // configGraph is this tool's own UI: keep it out of the user's graph.
            if recursive && name != "configGraph" {
                let sub = if base.is_empty() { name.clone() } else { format!("{base}/{name}") };
                ts_files(&p, true, &sub, out);
            }
        } else if name.ends_with(".tsx") || name.ends_with(".ts") {
            let stem = name.trim_end_matches(".tsx").trim_end_matches(".ts").to_string();
            out.push((p, stem, base.to_string()));
        }
    }
}

fn export_tags(src: &str, name: &str) -> Value {
    let re = Regex::new(&format!(r"export\s+(?:default\s+)?(?:function|const)\s+{name}\b|export\s+default\s+{name}\b")).unwrap();
    re.find(src).map(|m| preceding_tags(src, m.start())).unwrap_or(Value::Null)
}

fn parse_hooks() -> Vec<Value> {
    let mut files = Vec::new();
    ts_files(&root().join("src").join("hooks"), false, "", &mut files);
    let api = Regex::new(r"window\.eurus[!?]?\.(\w+)").unwrap();
    files.into_iter().map(|(p, name, _)| {
        let src = read(&p);
        let mut methods: Vec<String> = api.captures_iter(&src).map(|c| c[1].to_string()).collect();
        methods.sort();
        methods.dedup();
        json!({ "hookName": name, "filePath": rel(&p), "apiMethods": methods, "tags": export_tags(&src, &name) })
    }).collect()
}

fn imports(src: &str, re: &Regex) -> Vec<String> {
    let mut v: Vec<String> = re.captures_iter(src).map(|c| c[1].to_string()).collect();
    v.sort();
    v.dedup();
    v
}

fn parse_components() -> Vec<Value> {
    let mut files = Vec::new();
    ts_files(&root().join("src").join("components"), true, "", &mut files);
    files.retain(|(p, _, _)| p.extension().map_or(false, |e| e == "tsx"));
    let hook_re = Regex::new(r#"from\s+['"][^'"]*/hooks/(\w+)['"]"#).unwrap();
    let comp_re = Regex::new(r#"from\s+['"](\.{1,2}/[^'"]+)['"]"#).unwrap();
    let names: std::collections::HashSet<String> = files.iter().map(|(_, n, _)| n.clone()).collect();
    files.iter().map(|(p, name, sub)| {
        let src = read(p);
        let mut comps: Vec<String> = comp_re.captures_iter(&src).map(|c| c[1].to_string())
            .filter(|i| !i.contains("/hooks/") && !i.contains("/types/"))
            .filter_map(|i| i.rsplit('/').next().map(String::from))
            .filter(|s| s.chars().next().map_or(false, |c| c.is_ascii_uppercase()) && names.contains(s) && s != name)
            .collect();
        comps.sort();
        comps.dedup();
        json!({ "componentName": name, "filePath": rel(p), "subPath": sub, "hooks": imports(&src, &hook_re), "components": comps, "tags": export_tags(&src, name) })
    }).collect()
}

fn parse_windows() -> Vec<Value> {
    let mut files = Vec::new();
    ts_files(&root().join("src").join("windows"), false, "", &mut files);
    let hook_re = Regex::new(r#"from\s+['"][^'"]*/hooks/(\w+)['"]"#).unwrap();
    let comp_re = Regex::new(r#"from\s+['"][^'"]*/components/([A-Za-z0-9/_-]+)['"]"#).unwrap();
    files.into_iter().filter(|(p, _, _)| p.extension().map_or(false, |e| e == "tsx")).map(|(p, name, _)| {
        let src = read(&p);
        let mut comps: Vec<String> = comp_re.captures_iter(&src).filter_map(|c| c[1].rsplit('/').next().map(String::from))
            .filter(|s| s.chars().next().map_or(false, |c| c.is_ascii_uppercase())).collect();
        comps.sort();
        comps.dedup();
        json!({ "windowName": name, "filePath": rel(&p), "hooks": imports(&src, &hook_re), "components": comps, "tags": export_tags(&src, &name) })
    }).collect()
}

// ── Backend (Rust) ──────────────────────────────────────────────────────────

fn rust_files() -> Vec<PathBuf> {
    let src = root().join("src-tauri").join("src");
    let mut out = Vec::new();
    for dir in [src.clone(), src.join("app")] {
        let Ok(rd) = std::fs::read_dir(&dir) else { continue };
        for e in rd.flatten() {
            let p = e.path();
            if p.extension().map_or(false, |x| x == "rs") && p.file_stem().map_or(false, |s| s != "main") {
                out.push(p);
            }
        }
    }
    out.sort();
    out
}

/// IPC handlers live in app/ipc.rs as `"channel" =>` match arms.
fn ipc_handlers() -> Vec<(String, String, usize)> {
    let p = root().join("src-tauri").join("src").join("app").join("ipc.rs");
    let src = read(&p);
    let mut kind = "handle";
    let mut out = Vec::new();
    let arm = Regex::new(r#""([a-z][\w-]*:[\w:-]+)"\s*(?:\|[^=]*)?=>"#).unwrap();
    for (i, line) in src.lines().enumerate() {
        if line.contains("pub fn on_send") {
            kind = "on";
        } else if line.contains("pub async fn on_invoke") || line.contains("pub fn on_invoke") {
            kind = "handle";
        }
        for c in arm.captures_iter(line) {
            out.push((c[1].to_string(), kind.to_string(), i + 1));
        }
    }
    out
}

fn emits(src: &str) -> Vec<String> {
    let re = Regex::new(r#"(?:emit|broadcast)\([^"\n]*"([a-z][\w-]*:[\w:-]+)""#).unwrap();
    imports(src, &re)
}

fn parse_backend_modules(handlers: &[(String, String, usize)]) -> Vec<Value> {
    let use_re = Regex::new(r"(?:crate|super)::(\w+)").unwrap();
    let pub_re = Regex::new(r"(?m)^pub (?:async )?fn (\w+)").unwrap();
    rust_files().into_iter().map(|p| {
        let src = read(&p);
        let stem = p.file_stem().unwrap().to_string_lossy().to_string();
        let name = if stem == "mod" { "app".to_string() } else { stem };
        let mut requires = imports(&src, &use_re);
        requires.retain(|r| *r != name && r.chars().next().map_or(false, |c| c.is_ascii_lowercase()));
        let hs: Vec<Value> = if name == "ipc" { handlers.iter().map(|(c, k, _)| json!({ "kind": k, "channel": c })).collect() } else { vec![] };
        json!({
            "moduleName": name, "filePath": rel(&p), "requires": requires, "handlers": hs,
            "emits": emits(&src), "internalEvents": [], "exports": imports(&src, &pub_re), "tags": null,
        })
    }).collect()
}

fn parse_voice_agent() -> Value {
    let dir = root().join("..").join("agents");
    let Ok(rd) = std::fs::read_dir(&dir) else { return Value::Null };
    let mut py: Vec<String> = rd.flatten().map(|e| e.file_name().to_string_lossy().to_string()).filter(|f| f.ends_with(".py")).collect();
    if py.is_empty() {
        return Value::Null;
    }
    py.sort();
    py.truncate(12);
    json!({ "name": "voice-agent", "runtime": "python", "path": rel(&dir), "files": py })
}

fn tool_params(schema: &Value) -> Vec<Value> {
    let required: Vec<&str> = schema["required"].as_array().into_iter().flatten().filter_map(|r| r.as_str()).collect();
    schema["properties"].as_object().into_iter().flatten().map(|(k, v)| json!({
        "name": k, "type": v["type"].as_str().unwrap_or("unknown"), "description": v["description"], "required": required.contains(&k.as_str()),
    })).collect()
}

pub fn analyze() -> Value {
    let handlers = ipc_handlers();
    let mut emitted = std::collections::HashSet::new();
    for p in rust_files() {
        emitted.extend(emits(&read(&p)));
    }
    let mut channels: Vec<(String, Value)> = Vec::new();
    for (channel, dir, exposed, tags) in parse_api() {
        if let Some((_, bucket)) = channels.iter_mut().find(|(c, _)| *c == channel) {
            bucket["exposures"].as_array_mut().unwrap().push(json!({ "exposedAs": exposed, "direction": dir }));
            if bucket["tags"].is_null() && !tags.is_null() {
                bucket["tags"] = tags;
            }
            continue;
        }
        let handler = handlers.iter().find(|(c, _, _)| *c == channel);
        let (has, kind, line) = match handler {
            Some((_, k, l)) => (true, json!(k), json!(l)),
            None if emitted.contains(&channel) => (true, json!("send"), Value::Null),
            None => (false, Value::Null, Value::Null),
        };
        channels.push((channel.clone(), json!({
            "channel": channel, "exposures": [{ "exposedAs": exposed, "direction": dir }],
            "hasMainHandler": has, "handlerKind": kind, "handlerLine": line, "tags": tags,
        })));
    }
    channels.sort_by(|a, b| a.0.cmp(&b.0));
    let tools: Vec<Value> = crate::mcp::tools().into_iter().map(|(name, desc, schema)| {
        let route = crate::mcp::bridge_call(name, &json!({}));
        json!({
            "name": name, "description": desc, "params": tool_params(&schema), "tags": null,
            "bridgeMethod": route.as_ref().map(|r| r.0), "bridgePath": route.as_ref().map(|r| r.1),
        })
    }).collect();
    let bridge_routes: Vec<Value> = crate::bridge::ROUTES.iter().map(|(m, p, deps)| json!({ "method": m, "path": p, "depsCalls": deps, "tags": null })).collect();
    json!({
        "channels": channels.into_iter().map(|(_, v)| v).collect::<Vec<_>>(),
        "tools": tools, "hooks": parse_hooks(), "windows": parse_windows(), "components": parse_components(),
        "bridgeRoutes": bridge_routes, "backendModules": parse_backend_modules(&handlers), "voiceAgent": parse_voice_agent(),
    })
}

/// Sources that feed the analysis: a change drops the cache and refreshes open graphs.
pub fn watch_sources(app: AppHandle) {
    use notify::Watcher;
    let dirs = [root().join("src"), root().join("src-tauri").join("src")];
    let watcher = notify::recommended_watcher(move |res: notify::Result<notify::Event>| {
        if res.is_ok() {
            on_main(&app, |app, st| {
                st.static_cache = None;
                broadcast(app, "config:changed", vec![]);
            });
        }
    });
    if let Ok(mut w) = watcher {
        for d in dirs {
            let _ = w.watch(&d, notify::RecursiveMode::Recursive);
        }
        std::mem::forget(w); // lives for the whole app
    }
}

fn static_data(st: &mut State) -> Value {
    if st.static_cache.is_none() {
        st.static_cache = Some(analyze());
    }
    st.static_cache.clone().unwrap()
}

// ── Graph ───────────────────────────────────────────────────────────────────

fn edge(id: String, source: &str, target: &str, kind: &str, from: &str) -> Value {
    json!({ "id": id, "source": source, "target": target, "kind": kind, "edgeSource": from })
}

fn hidden(v: &Value) -> bool {
    v["tags"]["hidden"] == true
}

fn annotations(v: &Value) -> Value {
    v["tags"].clone()
}

pub fn build(st: &mut State) -> Value {
    let settings = store::read();
    let mut nodes: Vec<Value> = Vec::new();
    let mut edges: Vec<Value> = Vec::new();
    let has = |nodes: &Vec<Value>, id: &str| nodes.iter().any(|n| n["id"] == id);

    for p in settings["profiles"].as_array().into_iter().flatten() {
        nodes.push(json!({ "id": format!("acp-{}", p["id"].as_str().unwrap_or("")), "kind": "acp-profile", "source": "config", "data": {
            "profileId": p["id"], "name": p["name"].as_str().unwrap_or(""), "command": p["command"].as_str().unwrap_or(""),
            "args": if p["args"].is_array() { p["args"].clone() } else { json!([]) }, "env": if p["env"].is_object() { p["env"].clone() } else { json!({}) },
            "active": p["id"] == settings["activeProfileId"],
        } }));
    }
    let brain = &settings["brainConfig"];
    let brain_ids: Vec<String> = brain["mcpServerIds"].as_array().into_iter().flatten().filter_map(|v| v.as_str().map(String::from)).collect();
    nodes.push(json!({ "id": "brain", "kind": "brain", "source": "config", "data": {
        "acpProfileId": brain["acpProfileId"], "modelId": brain["modelId"], "cwd": brain["cwd"], "mcpServerIds": brain_ids,
    } }));
    for (id, c) in settings["mcpServers"].as_object().into_iter().flatten() {
        nodes.push(json!({ "id": format!("mcp-{id}"), "kind": "mcp-server", "source": "config", "data": {
            "serverId": id, "type": if crate::mcp::is_http(c) { "http" } else { "stdio" }, "command": c["command"], "args": c["args"],
            "url": c["url"], "env": c["env"], "headers": c["headers"], "disabled": c["disabled"] == true,
        } }));
    }
    if let Some(pid) = brain["acpProfileId"].as_str() {
        let target = format!("acp-{pid}");
        if has(&nodes, &target) {
            edges.push(edge(format!("e-brain-{target}"), "brain", &target, "uses-acp", "config"));
        }
    }
    for sid in &brain_ids {
        let target = format!("mcp-{sid}");
        if has(&nodes, &target) {
            edges.push(edge(format!("e-brain-{target}"), "brain", &target, "uses-mcp", "config"));
        }
    }

    let sd = static_data(st);
    let tools = sd["tools"].as_array().cloned().unwrap_or_default();
    nodes.push(json!({ "id": "eurus-mcp", "kind": "eurus-mcp", "source": "static", "data": {
        "builtin": true, "tools": tools.iter().map(|t| json!({ "name": t["name"], "description": t["description"] })).collect::<Vec<_>>(),
    } }));
    edges.push(edge("e-brain-eurus-mcp".into(), "brain", "eurus-mcp", "uses-mcp", "static"));

    let mut endpoint_ids = std::collections::HashMap::new();
    let nonword = Regex::new(r"[^a-zA-Z0-9]").unwrap();
    for r in sd["bridgeRoutes"].as_array().into_iter().flatten().filter(|r| !hidden(r)) {
        let (m, p) = (r["method"].as_str().unwrap_or(""), r["path"].as_str().unwrap_or(""));
        let id = format!("bridge-{}-{}", m.to_lowercase(), nonword.replace_all(p, "_"));
        endpoint_ids.insert(format!("{m} {p}"), id.clone());
        nodes.push(json!({ "id": id, "kind": "bridge-endpoint", "source": "static", "data": { "method": m, "path": p, "depsCalls": r["depsCalls"], "annotations": annotations(r) } }));
    }
    for t in tools.iter().filter(|t| !hidden(t)) {
        let id = format!("tool-{}", t["name"].as_str().unwrap_or(""));
        nodes.push(json!({ "id": id, "kind": "tool", "source": "static", "data": {
            "toolName": t["name"], "description": t["description"], "serverId": "eurus", "params": t["params"],
            "bridgeMethod": t["bridgeMethod"], "bridgePath": t["bridgePath"], "annotations": annotations(t),
        } }));
        edges.push(edge(format!("e-eurus-{id}"), "eurus-mcp", &id, "exposes-tool", "static"));
        if let (Some(m), Some(p)) = (t["bridgeMethod"].as_str(), t["bridgePath"].as_str()) {
            if let Some(ep) = endpoint_ids.get(&format!("{m} {p}")) {
                edges.push(edge(format!("e-{id}-{ep}"), &id, ep, "calls-endpoint", "static"));
            }
        }
    }

    let mut channel_by_exposed = std::collections::HashMap::new();
    for ch in sd["channels"].as_array().into_iter().flatten().filter(|c| !hidden(c)) {
        let id = format!("ipc-{}", ch["channel"].as_str().unwrap_or(""));
        nodes.push(json!({ "id": id, "kind": "ipc-channel", "source": "static", "data": {
            "channel": ch["channel"], "exposures": ch["exposures"], "hasMainHandler": ch["hasMainHandler"],
            "handlerKind": ch["handlerKind"], "handlerLine": ch["handlerLine"], "annotations": annotations(ch),
        } }));
        for e in ch["exposures"].as_array().into_iter().flatten() {
            channel_by_exposed.insert(e["exposedAs"].as_str().unwrap_or("").to_string(), (id.clone(), e["direction"] == "listen"));
        }
    }

    let mut hook_ids = std::collections::HashSet::new();
    for h in sd["hooks"].as_array().into_iter().flatten().filter(|h| !hidden(h)) {
        let name = h["hookName"].as_str().unwrap_or("");
        let id = format!("hook-{name}");
        hook_ids.insert(name.to_string());
        nodes.push(json!({ "id": id, "kind": "hook", "source": "static", "data": { "hookName": name, "filePath": h["filePath"], "apiMethods": h["apiMethods"], "annotations": annotations(h) } }));
        for m in h["apiMethods"].as_array().into_iter().flatten().filter_map(|m| m.as_str()) {
            if let Some((target, listen)) = channel_by_exposed.get(m) {
                edges.push(edge(format!("e-{id}-{target}-{m}"), &id, target, if *listen { "listens-ipc" } else { "sends-ipc" }, "static"));
            }
        }
        for e in h["tags"]["edges"].as_array().into_iter().flatten() {
            let to = e["to"].as_str().unwrap_or("");
            edges.push(edge(format!("e-{id}-{to}-logical"), &id, to, e["kind"].as_str().unwrap_or("logical"), "static"));
        }
    }

    let comps: Vec<Value> = sd["components"].as_array().cloned().unwrap_or_default().into_iter().filter(|c| !hidden(c)).collect();
    let comp_ids: std::collections::HashSet<String> = comps.iter().filter_map(|c| c["componentName"].as_str().map(String::from)).collect();
    for c in &comps {
        let name = c["componentName"].as_str().unwrap_or("");
        let id = format!("component-{name}");
        nodes.push(json!({ "id": id, "kind": "component", "source": "static", "data": {
            "componentName": name, "filePath": c["filePath"], "subPath": c["subPath"], "hooks": c["hooks"], "components": c["components"], "annotations": annotations(c),
        } }));
        for h in c["hooks"].as_array().into_iter().flatten().filter_map(|h| h.as_str()).filter(|h| hook_ids.contains(*h)) {
            edges.push(edge(format!("e-{id}-hook-{h}"), &id, &format!("hook-{h}"), "uses-hook", "static"));
        }
    }
    for c in &comps {
        let id = format!("component-{}", c["componentName"].as_str().unwrap_or(""));
        for child in c["components"].as_array().into_iter().flatten().filter_map(|x| x.as_str()).filter(|x| comp_ids.contains(*x)) {
            edges.push(edge(format!("e-{id}-component-{child}"), &id, &format!("component-{child}"), "uses-component", "static"));
        }
    }
    for w in sd["windows"].as_array().into_iter().flatten().filter(|w| !hidden(w)) {
        let name = w["windowName"].as_str().unwrap_or("");
        let id = format!("window-{name}");
        nodes.push(json!({ "id": id, "kind": "window", "source": "static", "data": {
            "windowName": name, "filePath": w["filePath"], "hooks": w["hooks"], "components": w["components"], "annotations": annotations(w),
        } }));
        for h in w["hooks"].as_array().into_iter().flatten().filter_map(|h| h.as_str()).filter(|h| hook_ids.contains(*h)) {
            edges.push(edge(format!("e-{id}-hook-{h}"), &id, &format!("hook-{h}"), "uses-hook", "static"));
        }
        for c in w["components"].as_array().into_iter().flatten().filter_map(|c| c.as_str()).filter(|c| comp_ids.contains(*c)) {
            edges.push(edge(format!("e-{id}-component-{c}"), &id, &format!("component-{c}"), "uses-component", "static"));
        }
    }

    let mods: Vec<Value> = sd["backendModules"].as_array().cloned().unwrap_or_default();
    let mod_ids: std::collections::HashSet<String> = mods.iter().filter_map(|m| m["moduleName"].as_str().map(String::from)).collect();
    for m in &mods {
        let name = m["moduleName"].as_str().unwrap_or("");
        let id = format!("module-{name}");
        nodes.push(json!({ "id": id, "kind": "backend-module", "source": "static", "data": {
            "moduleName": name, "filePath": m["filePath"], "requires": m["requires"], "exports": m["exports"],
            "handlersCount": m["handlers"].as_array().map_or(0, |a| a.len()), "emitsCount": m["emits"].as_array().map_or(0, |a| a.len()),
            "internalEvents": m["internalEvents"], "annotations": null,
        } }));
        for h in m["handlers"].as_array().into_iter().flatten() {
            let target = format!("ipc-{}", h["channel"].as_str().unwrap_or(""));
            if has(&nodes, &target) {
                edges.push(edge(format!("e-{id}-{target}-handles"), &id, &target, "handles-ipc", "static"));
            }
        }
        for ch in m["emits"].as_array().into_iter().flatten().filter_map(|c| c.as_str()) {
            let target = format!("ipc-{ch}");
            if has(&nodes, &target) {
                edges.push(edge(format!("e-{id}-{target}-emits"), &id, &target, "emits-ipc", "static"));
            }
        }
    }
    for m in &mods {
        let id = format!("module-{}", m["moduleName"].as_str().unwrap_or(""));
        for r in m["requires"].as_array().into_iter().flatten().filter_map(|r| r.as_str()).filter(|r| mod_ids.contains(*r)) {
            edges.push(edge(format!("e-{id}-module-{r}-requires"), &id, &format!("module-{r}"), "requires-module", "static"));
        }
    }

    nodes.push(json!({ "id": "storage-acp-settings", "kind": "storage-file", "source": "static", "data": {
        "label": "acp-settings.json", "description": "Persistencia de perfiles ACP, MCP servers, brain config y posiciones de ventana.",
        "pathHint": store::store_path().to_string_lossy(),
    } }));
    if mod_ids.contains("store") {
        edges.push(edge("e-store-acp-settings".into(), "module-store", "storage-acp-settings", "persists-to", "static"));
    }
    if mod_ids.contains("bridge") {
        for r in sd["bridgeRoutes"].as_array().into_iter().flatten() {
            let key = format!("{} {}", r["method"].as_str().unwrap_or(""), r["path"].as_str().unwrap_or(""));
            if let Some(ep) = endpoint_ids.get(&key) {
                edges.push(edge(format!("e-{ep}-module-bridge-deps"), ep, "module-bridge", "calls-endpoint", "static"));
            }
        }
    }
    let voice = &sd["voiceAgent"];
    if !voice.is_null() {
        nodes.push(json!({ "id": "external-voice-agent", "kind": "external-service", "source": "static", "data": {
            "serviceName": voice["name"], "serviceKind": "voice-agent",
            "description": "Proceso Python que orquesta la voz (LiveKit Agents). Se conecta al Cerebro vía LiveKit.",
            "pathHint": voice["path"], "files": voice["files"],
        } }));
    }
    nodes.push(json!({ "id": "external-livekit", "kind": "external-service", "source": "static", "data": {
        "serviceName": "LiveKit Cloud", "serviceKind": "livekit-cloud",
        "description": "Transporte WebRTC entre el voice agent y la app. El Cerebro obtiene un token de acceso vía livekit:get-connection-details.",
    } }));
    edges.push(edge("e-brain-external-livekit".into(), "brain", "external-livekit", "connects-to", "static"));
    if !voice.is_null() {
        edges.push(edge("e-livekit-voice-agent".into(), "external-livekit", "external-voice-agent", "connects-to", "static"));
    }
    json!({ "nodes": nodes, "edges": edges })
}

// ── Edits from the graph UI ─────────────────────────────────────────────────

pub fn update_node(app: &AppHandle, st: &mut State, p: &Value) -> Result<Value, String> {
    let (Some(id), Some(kind)) = (p["id"].as_str(), p["kind"].as_str()) else { return Err("id, kind, patch required".into()) };
    let patch = p["patch"].as_object().cloned().ok_or("id, kind, patch required")?;
    match kind {
        "acp-profile" => {
            let pid = id.strip_prefix("acp-").ok_or(format!("Invalid acp-profile id: {id}"))?;
            if patch.get("active") == Some(&json!(true)) {
                store_changed(app, store::set_active_profile(pid)?);
            }
            let mut rest = patch.clone();
            rest.remove("active");
            if !rest.is_empty() {
                store_changed(app, store::update_profile(pid, &Value::Object(rest))?);
            }
        }
        "mcp-server" => {
            let sid = id.strip_prefix("mcp-").ok_or(format!("Invalid mcp-server id: {id}"))?;
            let new_id = patch.get("newServerId").and_then(|v| v.as_str()).filter(|n| *n != sid).map(String::from);
            if let Some(n) = &new_id {
                store_changed(app, store::rename_mcp_server(sid, n)?);
            }
            let mut rest = patch.clone();
            rest.remove("newServerId");
            rest.remove("serverId");
            if !rest.is_empty() {
                store_changed(app, store::update_mcp_server(new_id.as_deref().unwrap_or(sid), &Value::Object(rest))?);
            }
        }
        "brain" => {
            store_changed(app, store::update_brain_config(&Value::Object(patch)));
            // Same side effects as settings:set-brain-config: the voice agent gets the new config.
            sessions::teardown_default_assistant(app, st);
            if store::brain_config()["acpProfileId"].is_string() {
                sessions::spawn_default_assistant(app, st);
            }
        }
        other => return Err(format!("Unsupported node kind: {other}")),
    }
    Ok(json!({ "ok": true }))
}

pub fn create_node(app: &AppHandle, p: &Value) -> Result<Value, String> {
    match p["kind"].as_str().unwrap_or("") {
        "acp-profile" => {
            let (id, n) = store::create_profile(&p["data"])?;
            store_changed(app, n);
            Ok(json!({ "ok": true, "id": format!("acp-{id}") }))
        }
        "mcp-server" => {
            let mut data = p["data"].as_object().cloned().unwrap_or_default();
            let sid = data.remove("serverId").and_then(|v| v.as_str().map(String::from)).ok_or("serverId required")?;
            store_changed(app, store::set_mcp_server(&sid, Value::Object(data))?);
            Ok(json!({ "ok": true, "id": format!("mcp-{sid}") }))
        }
        k => Err(format!("Cannot create node of kind: {k}")),
    }
}

pub fn delete_node(app: &AppHandle, p: &Value) -> Result<Value, String> {
    let id = p["id"].as_str().ok_or("id required")?;
    if let Some(pid) = id.strip_prefix("acp-") {
        let (ok, n) = store::delete_profile(pid);
        store_changed(app, n);
        return Ok(json!({ "ok": ok }));
    }
    if let Some(sid) = id.strip_prefix("mcp-") {
        let (ok, n) = store::remove_mcp_server(sid);
        store_changed(app, n);
        return Ok(json!({ "ok": ok }));
    }
    Err(format!("Cannot delete node: {id}"))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn tags_parse() {
        let t = parse_tags("\n * @graph-group Voice\n * @graph-edge to=hook-x kind=calls\n * @graph-hidden\n").unwrap();
        assert_eq!(t["group"], "Voice");
        assert_eq!(t["hidden"], true);
        assert_eq!(t["edges"][0]["to"], "hook-x");
        let src = "/** @graph-summary Hi */\nexport function useX() {}";
        assert_eq!(preceding_tags(src, src.find("export").unwrap())["summary"], "Hi");
    }

    #[test]
    fn analysis_sees_the_repo() {
        let sd = analyze();
        assert!(sd["channels"].as_array().unwrap().iter().any(|c| c["channel"] == "settings:get"));
        assert!(sd["hooks"].as_array().unwrap().iter().any(|h| h["hookName"] == "useAcp"));
        assert_eq!(sd["tools"].as_array().unwrap().len(), crate::mcp::tools().len());
    }
}
