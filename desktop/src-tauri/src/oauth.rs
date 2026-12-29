//! OAuth connections of the user (add-oauth-connections): the app signs in, keeps the tokens in
//! the Keychain and hands Eurus only a current access token (`oauth:token`, RPC `oauthToken`).
//!
//! A connection is an MCP server of the settings with `auth: "oauth"`; its id is the server's.
//! The protocol (discovery, dynamic registration, PKCE, refresh) is rmcp's `auth`: this module
//! adds the store, the loopback callback and the status the UI shows.

use rmcp::transport::auth::{AuthError, AuthorizationManager, AuthorizationRequest, CredentialStore, OAuthClientConfig, OAuthState, StoredCredentials};
use serde_json::{json, Value};
use std::collections::HashMap;
use std::sync::{Arc, Mutex, OnceLock};
use std::time::Duration;
use tauri::AppHandle;
use tokio::io::{AsyncReadExt, AsyncWriteExt};
use tokio::sync::mpsc;

const SERVICE: &str = "ai.eurus.oauth";
const CLIENT_SERVICE: &str = "ai.eurus.oauth.client";
const WAIT: Duration = Duration::from_secs(300);
const DONE_PAGE: &str = "<!doctype html><meta charset=utf-8><title>Eurus</title><body style=\"font:15px -apple-system,sans-serif;padding:3em;text-align:center\">Listo. Ya puedes cerrar esta pestaña y volver a Eurus.";

#[derive(Default)]
struct Conn {
    manager: Option<Arc<AuthorizationManager>>,
    pending: Option<(String, mpsc::Sender<String>)>,
    needs_auth: bool,
    error: Option<String>,
}

fn conns() -> &'static Mutex<HashMap<String, Conn>> {
    static CONNS: OnceLock<Mutex<HashMap<String, Conn>>> = OnceLock::new();
    CONNS.get_or_init(Default::default)
}

static APP: OnceLock<AppHandle> = OnceLock::new();

/// The IPC layer hands the app over once, so status changes reach every window.
pub fn set_app(app: &AppHandle) {
    let _ = APP.set(app.clone());
}

fn with<R>(id: &str, f: impl FnOnce(&mut Conn) -> R) -> R {
    f(conns().lock().unwrap().entry(id.to_string()).or_default())
}

// ── Keychain store ──────────────────────────────────────────────────────────

/// One Keychain item: rmcp's credentials (client id + token response) of a connection, or the
/// secret of a client registered by hand.
struct Keychain(&'static str, String);

#[cfg(target_os = "macos")]
impl Keychain {
    fn read(&self) -> Option<Vec<u8>> {
        security_framework::passwords::get_generic_password(self.0, &self.1).ok()
    }
    fn write(&self, bytes: &[u8]) -> Result<(), String> {
        security_framework::passwords::set_generic_password(self.0, &self.1, bytes).map_err(|e| e.to_string())
    }
    fn delete(&self) {
        let _ = security_framework::passwords::delete_generic_password(self.0, &self.1);
    }
}

#[cfg(not(target_os = "macos"))]
impl Keychain {
    // ponytail: macOS only; another OS needs its secret store here.
    fn read(&self) -> Option<Vec<u8>> {
        None
    }
    fn write(&self, _: &[u8]) -> Result<(), String> {
        Err("OAuth solo está disponible en macOS".into())
    }
    fn delete(&self) {}
}

impl Keychain {
    fn tokens(id: &str) -> Self {
        Self(SERVICE, id.to_string())
    }
    /// By `client_id`, not by connection: servers that share a client share its secret.
    fn client_secret(client_id: &str) -> Self {
        Self(CLIENT_SERVICE, client_id.to_string())
    }
    fn text(&self) -> Option<String> {
        self.read().and_then(|b| String::from_utf8(b).ok())
    }
    fn stored(&self) -> Option<Value> {
        self.read().and_then(|b| serde_json::from_slice(&b).ok())
    }
}

#[async_trait::async_trait]
impl CredentialStore for Keychain {
    async fn load(&self) -> Result<Option<StoredCredentials>, AuthError> {
        Ok(self.read().and_then(|b| serde_json::from_slice(&b).ok()))
    }
    async fn save(&self, credentials: StoredCredentials) -> Result<(), AuthError> {
        let bytes = serde_json::to_vec(&credentials).map_err(|e| AuthError::CredentialStoreError(e.to_string()))?;
        self.write(&bytes).map_err(AuthError::CredentialStoreError)
    }
    async fn clear(&self) -> Result<(), AuthError> {
        self.delete();
        Ok(())
    }
}

// ── Definitions and status ──────────────────────────────────────────────────

struct Def {
    url: String,
    client_id: Option<String>,
    scopes: Vec<String>,
}

/// The connection behind `id`: an MCP server of the settings marked `auth: "oauth"`.
// ponytail: presets (e.g. OpenAI for models) add a second source here, with fixed endpoints
// through AuthorizationManager::set_metadata/configure_client.
fn def(id: &str) -> Result<Def, String> {
    let entry = &crate::store::read()["mcpServers"][id];
    if entry["auth"] != "oauth" {
        return Err(format!("{id}: no es un servidor con OAuth"));
    }
    let url = entry["url"].as_str().filter(|u| u.starts_with("http")).ok_or(format!("{id}: falta la URL"))?;
    let oauth = &entry["oauth"];
    Ok(Def {
        url: url.to_string(),
        client_id: oauth["clientId"].as_str().filter(|s| !s.trim().is_empty()).map(|s| s.trim().to_string()),
        scopes: oauth["scopes"].as_array().into_iter().flatten().filter_map(|s| s.as_str().map(String::from)).collect(),
    })
}

fn has_tokens(id: &str) -> bool {
    Keychain::tokens(id).stored().is_some_and(|v| v["token_response"].is_object())
}

/// `connected | pending | needs_auth | disconnected`, plus the pending URL or the last error and
/// whether its client has a secret saved (never the secret).
pub fn status(id: &str) -> Value {
    let (state, url, error) = with(id, |c| {
        let state = if c.pending.is_some() {
            "pending"
        } else if c.needs_auth {
            "needs_auth"
        } else if c.manager.is_some() {
            "connected"
        } else {
            ""
        };
        (state, c.pending.as_ref().map(|p| p.0.clone()), c.error.clone())
    });
    let state = match state {
        "" if has_tokens(id) => "connected",
        "" => "disconnected",
        s => s,
    };
    let has_secret = def(id).ok().and_then(|d| d.client_id).is_some_and(|c| Keychain::client_secret(&c).read().is_some());
    json!({ "id": id, "status": state, "url": url, "error": error, "hasSecret": has_secret })
}

/// Every OAuth server of the settings with its status.
pub fn status_all() -> Value {
    let servers = crate::store::read()["mcpServers"].clone();
    let ids = servers.as_object().into_iter().flatten().filter(|(_, e)| e["auth"] == "oauth").map(|(id, _)| status(id));
    Value::Array(ids.collect())
}

fn changed(id: &str) {
    if let Some(app) = APP.get() {
        crate::app::broadcast(app, "oauth:status", vec![status(id)]);
    }
}

// ── Sign in ─────────────────────────────────────────────────────────────────

/// Starts signing in: opens the authorization page and returns `{status: "pending", url}` at
/// once; the callback (or a pasted redirect URL) finishes it in the background.
/// `secret`: the client's secret, saved for its `client_id` (empty: forgotten, `None`: unchanged).
pub async fn connect(id: String, secret: Option<String>) -> Result<Value, String> {
    if with(&id, |c| c.pending.is_some()) {
        return Ok(status(&id));
    }
    let d = def(&id)?;
    if let (Some(client_id), Some(secret)) = (&d.client_id, secret) {
        let item = Keychain::client_secret(client_id);
        match secret.trim() {
            "" => item.delete(),
            secret => item.write(secret.as_bytes())?,
        }
    }
    start(id, d).await
}

async fn start(id: String, d: Def) -> Result<Value, String> {
    let listener = tokio::net::TcpListener::bind("127.0.0.1:0").await.map_err(|e| e.to_string())?;
    let port = listener.local_addr().map_err(|e| e.to_string())?.port();
    let redirect = format!("http://127.0.0.1:{port}/callback");

    let mut manager = AuthorizationManager::new(d.url.as_str()).await.map_err(|e| e.to_string())?;
    manager.set_credential_store(Keychain::tokens(&id));
    let mut state = OAuthState::Unauthorized(manager);
    let mut request = AuthorizationRequest::new(redirect).with_client_name("Eurus");
    if let Some(client_id) = &d.client_id {
        request = request.with_preregistered_client(client_id);
        if let Some(secret) = Keychain::client_secret(client_id).text() {
            request = request.with_client_secret(secret);
        }
    }
    if !d.scopes.is_empty() {
        request = request.with_scopes(d.scopes.clone());
    }
    state.start_authorization(request).await.map_err(|e| match e {
        AuthError::RegistrationFailed(_) | AuthError::NoAuthorizationSupport if d.client_id.is_none() => {
            "El servidor no permite el registro automático: indica un client_id (y su secreto, si lo tiene) en Ajustes → MCP.".to_string()
        }
        e => e.to_string(),
    })?;
    let url = state.get_authorization_url().await.map_err(|e| e.to_string())?;

    let (tx, rx) = mpsc::channel(1);
    with(&id, |c| {
        c.pending = Some((url.clone(), tx));
        c.error = None;
    });
    #[cfg(not(test))] // tests play the browser themselves
    let _ = std::process::Command::new("open").arg(&url).spawn();
    changed(&id);
    tokio::spawn(finish(id.clone(), state, listener, port, rx));
    Ok(status(&id))
}

/// A redirect URL the user pasted (the browser could not reach the callback).
pub fn paste(id: &str, url: &str) -> Value {
    let tx = with(id, |c| c.pending.as_ref().map(|p| p.1.clone()));
    let ok = tx.is_some_and(|tx| tx.try_send(url.trim().to_string()).is_ok());
    json!({ "ok": ok })
}

async fn finish(id: String, mut state: OAuthState, listener: tokio::net::TcpListener, port: u16, mut pasted: mpsc::Receiver<String>) {
    let redirect = tokio::select! {
        url = callback(&listener, port) => url,
        url = pasted.recv() => match url {
            Some(url) => Some(url),
            None => return, // Cancelar / Desconectar dropped the sender: nothing to report
        },
        _ = tokio::time::sleep(WAIT) => None,
    };
    drop(listener);
    let result = match redirect {
        None => Err("Se agotó el tiempo para iniciar sesión.".to_string()),
        Some(url) if url.contains("error=") && !url.contains("code=") => Err("La autorización fue rechazada.".to_string()),
        Some(url) => async {
            state.handle_callback_url(&url).await.map_err(|e| e.to_string())?; // also completes it
            state.into_authorization_manager().ok_or_else(|| "estado OAuth inesperado".to_string())
        }
        .await,
    };
    with(&id, |c| {
        c.pending = None;
        match result {
            Ok(manager) => {
                c.manager = Some(Arc::new(manager));
                c.needs_auth = false;
                c.error = None;
            }
            Err(e) => c.error = Some(e),
        }
    });
    changed(&id);
}

/// The first `/callback` request on the loopback port, as a full URL; answers it with a short page.
async fn callback(listener: &tokio::net::TcpListener, port: u16) -> Option<String> {
    loop {
        let (mut sock, _) = listener.accept().await.ok()?;
        let mut buf = vec![0u8; 8192];
        let n = sock.read(&mut buf).await.unwrap_or(0);
        let head = String::from_utf8_lossy(&buf[..n]);
        let path = head.lines().next().and_then(|l| l.split_whitespace().nth(1)).unwrap_or("").to_string();
        if !path.starts_with("/callback") {
            let _ = sock.write_all(b"HTTP/1.1 404 Not Found\r\nContent-Length: 0\r\nConnection: close\r\n\r\n").await;
            continue;
        }
        let reply = format!("HTTP/1.1 200 OK\r\nContent-Type: text/html; charset=utf-8\r\nContent-Length: {}\r\nConnection: close\r\n\r\n{DONE_PAGE}", DONE_PAGE.len());
        let _ = sock.write_all(reply.as_bytes()).await;
        return Some(format!("http://127.0.0.1:{port}{path}"));
    }
}

// ── Tokens and sign out ─────────────────────────────────────────────────────

async fn manager(id: &str) -> Result<Option<Arc<AuthorizationManager>>, String> {
    if let Some(m) = with(id, |c| c.manager.clone()) {
        return Ok(Some(m));
    }
    if !has_tokens(id) {
        return Ok(None);
    }
    let m = restore(id, &def(id)?.url).await?.map(Arc::new);
    with(id, |c| c.manager = m.clone());
    Ok(m)
}

/// The connection as its last sign-in left it in the Keychain.
async fn restore(id: &str, url: &str) -> Result<Option<AuthorizationManager>, String> {
    let mut m = AuthorizationManager::new(url).await.map_err(|e| e.to_string())?;
    m.set_credential_store(Keychain::tokens(id));
    if !m.initialize_from_store().await.map_err(|e| e.to_string())? {
        return Ok(None);
    }
    // The store brings back the client id alone: without its secret the renewal is refused.
    let client_id = Keychain::tokens(id).stored().and_then(|v| v["client_id"].as_str().map(String::from)).unwrap_or_default();
    if let Some(secret) = Keychain::client_secret(&client_id).text() {
        m.configure_client(OAuthClientConfig::new(client_id, url).with_client_secret(secret)).map_err(|e| e.to_string())?;
    }
    Ok(Some(m))
}

fn needs_auth(id: &str) -> Value {
    let was = with(id, |c| {
        c.manager = None;
        std::mem::replace(&mut c.needs_auth, true)
    });
    if !was {
        changed(id);
    }
    json!({ "ok": false, "code": "needs_auth" })
}

/// A current access token for `id` (`refresh`: after a 401, renew first). Never the refresh
/// token: `{ok, access_token, expires_at}` or `{ok: false, code}`. Never opens the browser.
pub async fn token(id: &str, refresh: bool) -> Value {
    let m = match manager(id).await {
        Ok(Some(m)) => m,
        Ok(None) => return needs_auth(id),
        Err(e) => return json!({ "ok": false, "code": "error", "error": e }),
    };
    if refresh {
        match m.refresh_token().await {
            Err(AuthError::AuthorizationRequired | AuthError::TokenRefreshRejected(_)) => return needs_auth(id),
            Err(e) => return json!({ "ok": false, "code": "error", "error": e.to_string() }),
            Ok(_) => {}
        }
    }
    match m.get_access_token().await {
        Ok(token) => {
            let stored = Keychain::tokens(id).stored().unwrap_or_default();
            let expires_at = match (stored["token_response"]["expires_in"].as_u64(), stored["token_received_at"].as_u64()) {
                (Some(ttl), Some(at)) => json!(at + ttl),
                _ => Value::Null,
            };
            if with(id, |c| std::mem::replace(&mut c.needs_auth, false)) {
                changed(id);
            }
            json!({ "ok": true, "access_token": token, "expires_at": expires_at })
        }
        Err(AuthError::AuthorizationRequired) => needs_auth(id),
        Err(e) => json!({ "ok": false, "code": "error", "error": e.to_string() }),
    }
}

/// Signs out: forgets the tokens (Keychain and memory) and cancels a pending sign-in.
pub fn disconnect(id: &str) -> Value {
    Keychain::tokens(id).delete();
    conns().lock().unwrap().remove(id);
    changed(id);
    status(id)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[tokio::test]
    async fn callback_skips_other_paths_and_returns_the_full_url() {
        let listener = tokio::net::TcpListener::bind("127.0.0.1:0").await.unwrap();
        let port = listener.local_addr().unwrap().port();
        let client = tokio::spawn(async move {
            for path in ["/favicon.ico", "/callback?code=abc&state=xyz"] {
                let mut s = tokio::net::TcpStream::connect(("127.0.0.1", port)).await.unwrap();
                s.write_all(format!("GET {path} HTTP/1.1\r\nHost: x\r\n\r\n").as_bytes()).await.unwrap();
                let mut out = String::new();
                s.read_to_string(&mut out).await.unwrap();
                assert!(out.starts_with(if path == "/favicon.ico" { "HTTP/1.1 404" } else { "HTTP/1.1 200" }));
            }
        });
        let url = callback(&listener, port).await.unwrap();
        client.await.unwrap();
        assert_eq!(url, format!("http://127.0.0.1:{port}/callback?code=abc&state=xyz"));
    }

    /// A minimal MCP authorization server: discovery, dynamic registration, an authorize page
    /// that approves at once, and a token endpoint that issues `at1` and, on refresh, `at2`.
    /// With a `secret` it is Google-like: no registration, and no token without the secret.
    fn fake_authorization_server(secret: Option<&'static str>) -> String {
        let server = tiny_http::Server::http("127.0.0.1:0").unwrap();
        let base = format!("http://127.0.0.1:{}", server.server_addr().to_ip().unwrap().port());
        let b = base.clone();
        std::thread::spawn(move || {
            for mut req in server.incoming_requests() {
                let url = reqwest::Url::parse(&format!("{b}{}", req.url())).unwrap();
                let path = url.path().to_string();
                let mut body = String::new();
                let _ = std::io::Read::read_to_string(req.as_reader(), &mut body);
                let json_reply = |v: Value| {
                    tiny_http::Response::from_string(v.to_string())
                        .with_header(tiny_http::Header::from_bytes("Content-Type", "application/json").unwrap())
                };
                let reply = if path.contains("oauth-protected-resource") {
                    json_reply(json!({ "resource": format!("{b}/mcp"), "authorization_servers": [b] }))
                } else if path.contains("oauth-authorization-server") || path.contains("openid-configuration") {
                    let mut metadata = json!({
                        "issuer": b, "authorization_endpoint": format!("{b}/authorize"), "token_endpoint": format!("{b}/token"),
                        "registration_endpoint": format!("{b}/register"), "response_types_supported": ["code"],
                        "grant_types_supported": ["authorization_code", "refresh_token"], "code_challenge_methods_supported": ["S256"],
                        "token_endpoint_auth_methods_supported": ["none"],
                    });
                    if secret.is_some() {
                        metadata.as_object_mut().unwrap().remove("registration_endpoint");
                        metadata["token_endpoint_auth_methods_supported"] = json!(["client_secret_post", "client_secret_basic"]);
                    }
                    json_reply(metadata)
                } else if path == "/register" {
                    let asked: Value = serde_json::from_str(&body).unwrap_or_default();
                    json_reply(json!({ "client_id": "client-1", "redirect_uris": asked["redirect_uris"], "token_endpoint_auth_method": "none" }))
                } else if path == "/authorize" {
                    let q: HashMap<String, String> = url.query_pairs().into_owned().collect();
                    let to = format!("{}?code=abc&state={}", q["redirect_uri"], q["state"]);
                    let _ = req.respond(tiny_http::Response::empty(302).with_header(tiny_http::Header::from_bytes("Location", to).unwrap()));
                    continue;
                } else if path == "/token" && secret.is_some_and(|s| !sends_secret(&req, s)) {
                    json_reply(json!({ "error": "invalid_request", "error_description": "client_secret is missing." })).with_status_code(400)
                } else if path == "/token" {
                    let access = if body.contains("grant_type=refresh_token") { "at2" } else { "at1" };
                    json_reply(json!({ "access_token": access, "token_type": "Bearer", "expires_in": 3600, "refresh_token": "rt1" }))
                } else {
                    tiny_http::Response::from_string("").with_status_code(404)
                };
                let _ = req.respond(reply);
            }
        });
        base
    }

    fn sends_secret(req: &tiny_http::Request, secret: &str) -> bool {
        use base64::Engine;
        let basic = req.headers().iter().find(|h| h.field.equiv("Authorization")).and_then(|h| h.value.as_str().strip_prefix("Basic "));
        basic
            .and_then(|b| base64::engine::general_purpose::STANDARD.decode(b).ok())
            .is_some_and(|b| b.ends_with(format!(":{secret}").as_bytes()))
    }

    /// Conectar → browser → callback, until the sign-in ends.
    async fn sign_in(id: &str, def: Def) {
        let _ = rustls::crypto::ring::default_provider().install_default(); // as lib.rs does at startup
        let started = start(id.to_string(), def).await.unwrap();
        assert_eq!(started["status"], "pending");
        let auth_url = started["url"].as_str().unwrap().to_string();

        // The browser: the authorize page approves and redirects to the loopback callback.
        let browser = reqwest::Client::builder().redirect(reqwest::redirect::Policy::none()).build().unwrap();
        let to = browser.get(&auth_url).send().await.unwrap();
        let callback = to.headers()["location"].to_str().unwrap().to_string();
        assert!(callback.starts_with("http://127.0.0.1:"));
        let page = browser.get(&callback).send().await.unwrap();
        assert!(page.text().await.unwrap().contains("Listo"));

        for _ in 0..100 {
            if status(id)["status"] != "pending" {
                break;
            }
            tokio::time::sleep(Duration::from_millis(50)).await;
        }
    }

    /// The whole path a user takes: Conectar → browser → callback → token → refresh → Desconectar.
    /// Uses the real Keychain under a test account and removes it at the end.
    #[tokio::test]
    async fn sign_in_token_refresh_and_sign_out_end_to_end() {
        let base = fake_authorization_server(None);
        let id = format!("eurus-test-{}", fastrand::u32(..));
        sign_in(&id, Def { url: format!("{base}/mcp"), client_id: None, scopes: vec![] }).await;
        assert_eq!(status(&id)["status"], "connected", "{}", status(&id));
        assert!(has_tokens(&id));

        let first = token(&id, false).await;
        assert_eq!(first["access_token"], "at1", "{first} {}", status(&id));
        assert!(status(&id)["error"].is_null());
        assert!(first["expires_at"].as_u64().is_some());
        assert!(first.get("refresh_token").is_none());
        let renewed = token(&id, true).await;
        assert_eq!(renewed["access_token"], "at2", "{renewed}");

        assert_eq!(disconnect(&id)["status"], "disconnected");
        assert!(!has_tokens(&id));
        assert_eq!(token(&id, false).await["code"], "needs_auth");
        conns().lock().unwrap().remove(&id);
    }

    /// A client registered by hand with a secret (Google): the sign-in needs it, and so does the
    /// renewal after a restart, when the credentials come back from the Keychain.
    #[tokio::test]
    async fn a_client_secret_signs_in_and_renews_after_a_restart() {
        let base = fake_authorization_server(Some("s3cret"));
        let id = format!("eurus-test-{}", fastrand::u32(..));
        let client_id = format!("client-{id}");
        let def = || Def { url: format!("{base}/mcp"), client_id: Some(client_id.clone()), scopes: vec![] };

        sign_in(&id, def()).await;
        assert!(status(&id)["error"].as_str().unwrap().contains("client_secret is missing"), "{}", status(&id));
        assert!(!has_tokens(&id));

        Keychain::client_secret(&client_id).write(b"s3cret").unwrap();
        sign_in(&id, def()).await;
        assert_eq!(status(&id)["status"], "connected", "{}", status(&id));

        conns().lock().unwrap().remove(&id); // the app restarts
        let manager = restore(&id, &format!("{base}/mcp")).await.unwrap().unwrap();
        manager.refresh_token().await.unwrap();
        assert_eq!(Keychain::tokens(&id).stored().unwrap()["token_response"]["access_token"], "at2");

        disconnect(&id);
        Keychain::client_secret(&client_id).delete();
    }

    #[test]
    fn paste_without_a_pending_sign_in_is_refused() {
        assert_eq!(paste("nobody", "http://127.0.0.1:1/callback?code=a&state=b")["ok"], false);
    }
}
