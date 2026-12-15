//! The «Diseño» window (add-architecture-canvas D2): an Excalidraw diagram shown as a `canvas`
//! content window. Here: where the file lives, creating it, saving it atomically and opening refs.

use super::*;
use std::path::{Path, PathBuf};

const EMPTY: &str = r#"{"type":"excalidraw","version":2,"source":"eurus","elements":[],"appState":{},"files":{}}"#;

/// Folder for diagrams: in a repo, `<git root>/docs/diagramas` (or `doc/` if only that exists);
/// without one, the `canvasFolder` setting or `~/Documents/Eurus/lienzos`.
pub fn diagram_dir(cwd: Option<&str>, home: &str, setting: Option<&str>) -> PathBuf {
    let root = cwd.and_then(|c| Path::new(c).ancestors().find(|p| p.join(".git").exists()).map(Path::to_path_buf));
    match root {
        Some(r) if !r.join("docs").is_dir() && r.join("doc").is_dir() => r.join("doc/diagramas"),
        Some(r) => r.join("docs/diagramas"),
        None => setting.filter(|s| !s.is_empty()).map(PathBuf::from).unwrap_or_else(|| Path::new(home).join("Documents/Eurus/lienzos")),
    }
}

/// cwd of the active code-agent session, else the last opened one.
fn session_cwd(st: &State) -> Option<String> {
    let id = st.active_chat_panel.clone().or_else(|| st.panel_order.last().cloned())?;
    let p = st.panels.get(&id)?;
    p.acp.as_ref().and_then(|a| a.cwd.clone()).or_else(|| p.data["cwd"].as_str().map(String::from))
}

fn file_name(name: &str) -> String {
    let n = name.trim().trim_end_matches(".excalidraw");
    let n: String = n.chars().map(|c| if c.is_alphanumeric() || c == '-' || c == '_' { c.to_ascii_lowercase() } else { '-' }).collect();
    format!("{}.excalidraw", if n.trim_matches('-').is_empty() { "diseño".to_string() } else { n.trim_matches('-').to_string() })
}

/// Opens (creating if needed) a diagram by `path` or by `name` in the folder of D2. Returns `{id, path}`.
pub async fn show(app: &AppHandle, name: Option<String>, path: Option<String>) -> Result<Value, String> {
    let path = match resolve_path(path.as_deref()) {
        Some(p) => PathBuf::from(p),
        None => {
            let (cwd, setting) = main(app, |_, st| (session_cwd(st), store::read()["canvasFolder"].as_str().map(String::from))).await;
            diagram_dir(cwd.as_deref(), &home(), setting.as_deref()).join(file_name(name.as_deref().unwrap_or("diseño")))
        }
    };
    if !path.exists() {
        if let Some(dir) = path.parent() {
            tokio::fs::create_dir_all(dir).await.map_err(|e| e.to_string())?;
        }
        tokio::fs::write(&path, EMPTY).await.map_err(|e| e.to_string())?;
    }
    let p = path.to_string_lossy().to_string();
    let p2 = p.clone();
    let open = main(app, move |app, st| {
        let id = st.content_order.iter().find(|id| st.contents.get(*id).map_or(false, |c| c.data["type"] == "canvas" && c.data["path"] == p2.as_str()))?.clone();
        windows::show_here(app, st, &id, true); // already open: bring it forward
        Some(id)
    }).await;
    if let Some(id) = open {
        return Ok(json!({ "id": id, "path": p }));
    }
    let stem = path.file_stem().map(|s| s.to_string_lossy().to_string()).unwrap_or_default();
    let id = content::show(app, json!({ "type": "canvas", "path": p, "title": format!("Diseño · {stem}"), "source": { "sourceType": "livekit" } })).await?;
    Ok(json!({ "id": id, "path": p }))
}

/// Write to a sibling temp file and rename: a crash never leaves half a diagram.
pub async fn write_atomic(path: &str, text: &str) -> Result<(), String> {
    let tmp = format!("{path}.tmp-{}", rand36(6));
    tokio::fs::write(&tmp, text).await.map_err(|e| e.to_string())?;
    tokio::fs::rename(&tmp, path).await.map_err(|e| {
        let _ = std::fs::remove_file(&tmp);
        e.to_string()
    })
}

/// `file:<path>#L<a>-<b>` / `dir:<path>`, relative to the diagram's repo root (else its folder).
pub fn ref_path(diagram: &str, r: &str) -> Option<(String, bool, Option<u32>)> {
    let (rest, is_dir) = r.strip_prefix("file:").map(|x| (x, false)).or_else(|| r.strip_prefix("dir:").map(|x| (x, true)))?;
    let (p, frag) = rest.split_once('#').unwrap_or((rest, ""));
    let line = frag.strip_prefix('L').and_then(|l| l.split('-').next()?.parse().ok());
    let d = Path::new(diagram).parent()?;
    let base = d.ancestors().find(|a| a.join(".git").exists()).unwrap_or(d);
    let full = if Path::new(p).is_absolute() { PathBuf::from(p) } else { base.join(p) };
    Some((full.to_string_lossy().to_string(), is_dir, line))
}

/// Opens a ref in the app: a file in a text window, a folder in Finder. `Err` = broken ref.
pub async fn open_ref(app: &AppHandle, diagram: &str, r: &str) -> Result<Value, String> {
    let (path, is_dir, line) = ref_path(diagram, r).ok_or("unsupported_ref")?;
    if !Path::new(&path).exists() {
        return Err("broken_ref".into());
    }
    if is_dir {
        std::process::Command::new("open").arg(&path).spawn().map_err(|e| e.to_string())?;
        return Ok(json!({ "ok": true, "path": path }));
    }
    let id = content::show(app, json!({ "type": "text", "path": path, "line": line, "title": Path::new(&path).file_name().map(|f| f.to_string_lossy().to_string()) })).await?;
    Ok(json!({ "ok": true, "id": id, "path": path }))
}

/// Which `file:`/`dir:` refs of a diagram point nowhere (D3: broken refs are flagged).
pub fn broken_refs(diagram: &str, refs: &[String]) -> Vec<String> {
    refs.iter().filter(|r| matches!(ref_path(diagram, r), Some((p, _, _)) if !Path::new(&p).exists())).cloned().collect()
}

#[cfg(test)]
mod tests {
    use super::*;

    fn tmp(name: &str) -> PathBuf {
        let d = std::env::temp_dir().join(format!("eurus-canvas-{name}-{}", rand36(6)));
        std::fs::create_dir_all(&d).unwrap();
        d
    }

    #[test]
    fn folder_with_repo_and_docs() {
        let r = tmp("docs");
        std::fs::create_dir_all(r.join(".git")).unwrap();
        std::fs::create_dir_all(r.join("docs")).unwrap();
        std::fs::create_dir_all(r.join("src/api")).unwrap();
        let cwd = r.join("src/api").to_string_lossy().to_string();
        assert_eq!(diagram_dir(Some(&cwd), "/h", None), r.join("docs/diagramas"));
        // No docs/ nor doc/: docs/diagramas is created.
        std::fs::remove_dir_all(r.join("docs")).unwrap();
        assert_eq!(diagram_dir(Some(&cwd), "/h", None), r.join("docs/diagramas"));
    }

    #[test]
    fn folder_with_only_doc() {
        let r = tmp("doc");
        std::fs::create_dir_all(r.join(".git")).unwrap();
        std::fs::create_dir_all(r.join("doc")).unwrap();
        assert_eq!(diagram_dir(Some(&r.to_string_lossy()), "/h", None), r.join("doc/diagramas"));
    }

    #[test]
    fn folder_without_repo() {
        let r = tmp("norepo");
        assert_eq!(diagram_dir(Some(&r.to_string_lossy()), "/h", None), PathBuf::from("/h/Documents/Eurus/lienzos"));
        assert_eq!(diagram_dir(None, "/h", Some("/x/lienzos")), PathBuf::from("/x/lienzos"));
    }

    #[test]
    fn names_and_refs() {
        assert_eq!(file_name("Pagos v2"), "pagos-v2.excalidraw");
        assert_eq!(file_name(""), "diseño.excalidraw");
        let r = tmp("refs");
        std::fs::create_dir_all(r.join(".git")).unwrap();
        std::fs::create_dir_all(r.join("src")).unwrap();
        std::fs::write(r.join("src/main.py"), "").unwrap();
        let d = r.join("docs/diagramas/pagos.excalidraw").to_string_lossy().to_string();
        let (p, dir, line) = ref_path(&d, "file:src/main.py#L10-80").unwrap();
        assert_eq!((p, dir, line), (r.join("src/main.py").to_string_lossy().to_string(), false, Some(10)));
        assert!(ref_path(&d, "sim:x#y").is_none());
        assert_eq!(broken_refs(&d, &["file:src/main.py".into(), "dir:nope".into()]), vec!["dir:nope".to_string()]);
    }

    #[tokio::test]
    async fn atomic_write() {
        let p = tmp("write").join("a.excalidraw").to_string_lossy().to_string();
        write_atomic(&p, "uno").await.unwrap();
        write_atomic(&p, "dos").await.unwrap();
        assert_eq!(std::fs::read_to_string(&p).unwrap(), "dos");
        assert_eq!(std::fs::read_dir(Path::new(&p).parent().unwrap()).unwrap().count(), 1);
    }
}
