//! ACP helpers the desktop still needs. The agents themselves live in Eurus' ACP host
//! (`eurus-agent/eurus/code_agents/host`); the panels are its viewers (`app/core_link.rs`).

use serde_json::{json, Value};

// ── Session state helpers ───────────────────────────────────────────────────

/// `{ available: [{id, name}], current }` of a select config option.
pub fn extract_select(config_options: &Value, id: &str) -> Value {
    let Some(option) = config_options.as_array().and_then(|a| a.iter().find(|o| o["id"] == id)) else { return Value::Null };
    let Some(options) = option["options"].as_array() else { return Value::Null };
    json!({
        "available": options.iter().map(|o| json!({ "id": o["value"], "name": if o["name"].is_string() { o["name"].clone() } else { o["value"].clone() } })).collect::<Vec<_>>(),
        "current": option["currentValue"],
    })
}

/// The model config option id ("model" or category "model"), when the agent has one.
pub fn model_option_id(session: &Value) -> Option<String> {
    session["configOptions"].as_array()?.iter().find(|o| o["id"] == "model" || o["category"] == "model")?["id"].as_str().map(String::from)
}

/// Model catalog: legacy `session.models` or the "model" config option.
pub fn extract_models(session: &Value) -> Value {
    if session["models"].is_object() {
        let m = &session["models"];
        return json!({
            "availableModels": m["availableModels"].as_array().into_iter().flatten()
                .map(|x| json!({ "modelId": x["modelId"], "name": x["name"], "description": x["description"] })).collect::<Vec<_>>(),
            "currentModelId": m["currentModelId"],
        });
    }
    let Some(id) = model_option_id(session) else { return Value::Null };
    let option = session["configOptions"].as_array().unwrap().iter().find(|o| o["id"] == id.as_str()).unwrap();
    let Some(options) = option["options"].as_array() else { return Value::Null };
    json!({
        "availableModels": options.iter().map(|o| json!({
            "modelId": o["value"], "name": if o["name"].is_string() { o["name"].clone() } else { o["value"].clone() }, "description": o["description"],
        })).collect::<Vec<_>>(),
        "currentModelId": option["currentValue"],
    })
}

/// `{ models, effort, agent, mode }` from a session/new, set_config_option or update result.
pub fn state_from(result: &Value) -> Option<Value> {
    match result["configOptions"].as_array() {
        Some(_) => {
            let co = &result["configOptions"];
            Some(json!({
                "models": extract_models(&json!({ "configOptions": co })),
                "effort": extract_select(co, "effort"),
                "agent": extract_select(co, "agent"),
                "mode": extract_select(co, "mode"),
            }))
        }
        None if result["models"].is_object() => Some(json!({ "models": extract_models(result), "effort": null, "agent": null, "mode": null })),
        None => None,
    }
}

/// The `eurus` MCP server: this executable in MCP mode, calling the desktop's bridge.
pub fn eurus_mcp_entry(port: u16) -> Option<Value> {
    let exe = std::env::current_exe().ok()?;
    Some(json!({
        "name": "eurus",
        "command": exe.to_string_lossy(),
        "args": ["--eurus-mcp"],
        "env": [
            { "name": "EURUS_BRIDGE_PORT", "value": port.to_string() },
            { "name": "EURUS_BRIDGE_TOKEN", "value": crate::bridge::token() },
        ],
    }))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn models_from_config_option_or_legacy() {
        let s = json!({ "configOptions": [{ "id": "model", "currentValue": "b", "options": [{ "value": "a" }, { "value": "b", "name": "B" }] }] });
        assert_eq!(model_option_id(&s).as_deref(), Some("model"));
        let m = extract_models(&s);
        assert_eq!(m["currentModelId"], "b");
        assert_eq!(m["availableModels"][0]["name"], "a");
        let legacy = json!({ "models": { "currentModelId": "x", "availableModels": [{ "modelId": "x", "name": "X" }] } });
        assert_eq!(state_from(&legacy).unwrap()["models"]["currentModelId"], "x");
        assert!(state_from(&json!({})).is_none());
    }
}
