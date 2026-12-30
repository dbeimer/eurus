//! The app's menu bar (macOS): everything Eurus does from its windows, in Spanish. Window and
//! app actions run here; those of the conversation (new, call, sidebars…) live in the main
//! window's React state, so they go to it as `menu:command` with the item's id.

use tauri::menu::{AboutMetadata, Menu, MenuBuilder, MenuEvent, MenuItemBuilder, PredefinedMenuItem, SubmenuBuilder};
use tauri::{AppHandle, Wry};

use super::{on_main, relaunch, windows, State};

/// Items handled by the main window (InputWindow.tsx, `onMenuCommand`).
const IN_WINDOW: [&str; 10] = ["new", "new-agent", "task", "compact", "history", "map", "call", "sidebar", "details", "updates"];

pub fn build(app: &AppHandle) -> tauri::Result<Menu<Wry>> {
    let item = |id: &str, text: &str, key: Option<&str>| {
        let b = MenuItemBuilder::with_id(id, text);
        match key {
            Some(k) => b.accelerator(k).build(app),
            None => b.build(app),
        }
    };
    let about = AboutMetadata {
        name: Some("Eurus".into()),
        version: Some(app.package_info().version.to_string()),
        website: Some("https://github.com/dbeimer/eurus".into()),
        ..Default::default()
    };
    let eurus = SubmenuBuilder::new(app, "Eurus")
        .item(&PredefinedMenuItem::about(app, Some("Acerca de Eurus"), Some(about))?)
        .item(&item("updates", "Buscar actualizaciones…", None)?)
        .separator()
        .item(&item("settings", "Ajustes…", Some("CmdOrCtrl+,"))?)
        .item(&item("setup", "Configuración inicial…", None)?)
        .separator()
        .item(&PredefinedMenuItem::services(app, Some("Servicios"))?)
        .separator()
        .item(&PredefinedMenuItem::hide(app, Some("Ocultar Eurus"))?)
        .item(&PredefinedMenuItem::hide_others(app, Some("Ocultar otros"))?)
        .item(&PredefinedMenuItem::show_all(app, Some("Mostrar todo"))?)
        .separator()
        // Cmd+Shift+R is also a global shortcut (mod.rs): here it is shown and reachable.
        .item(&item("restart", "Reiniciar Eurus", Some("CmdOrCtrl+Shift+R"))?)
        .item(&PredefinedMenuItem::quit(app, Some("Salir de Eurus"))?)
        .build()?;
    let file = SubmenuBuilder::new(app, "Archivo")
        .item(&item("new", "Nueva conversación", Some("CmdOrCtrl+N"))?)
        .item(&item("new-agent", "Nueva sesión de agente", Some("CmdOrCtrl+Shift+N"))?)
        .item(&item("task", "Nueva tarea", Some("CmdOrCtrl+Alt+T"))?)
        .separator()
        .item(&item("compact", "Compactar conversación", None)?)
        .separator()
        .item(&PredefinedMenuItem::close_window(app, Some("Cerrar ventana"))?)
        .build()?;
    let edit = SubmenuBuilder::new(app, "Edición")
        .item(&PredefinedMenuItem::undo(app, Some("Deshacer"))?)
        .item(&PredefinedMenuItem::redo(app, Some("Rehacer"))?)
        .separator()
        .item(&PredefinedMenuItem::cut(app, Some("Cortar"))?)
        .item(&PredefinedMenuItem::copy(app, Some("Copiar"))?)
        .item(&PredefinedMenuItem::paste(app, Some("Pegar"))?)
        .item(&PredefinedMenuItem::select_all(app, Some("Seleccionar todo"))?)
        .build()?;
    // ⌘⇧M, ⌘⇧T, ⌘⇧I and ⌘⇧Space are global shortcuts (mod.rs): the menu shows them and does
    // the same thing.
    let voice_shortcut = crate::store::text(super::shortcut::VOICE.key);
    let conversation = SubmenuBuilder::new(app, "Conversación")
        .item(&item("call", "Iniciar o terminar llamada", Some("CmdOrCtrl+Shift+L"))?)
        .item(&item("talk", "Hablar con Eurus", Some(voice_shortcut.as_str()).filter(|k| !k.is_empty()))?)
        .item(&item("mic", "Activar o silenciar micrófono", Some("CmdOrCtrl+Shift+M"))?)
        .item(&item("text", "Modo texto", Some("CmdOrCtrl+Shift+T"))?)
        .separator()
        .item(&item("history", "Historial", Some("CmdOrCtrl+Y"))?)
        .item(&item("map", "Mapa de la conversación", None)?)
        .build()?;
    let bar_shortcut = crate::store::text(super::shortcut::BAR.key);
    let view = SubmenuBuilder::new(app, "Visualización")
        .item(&item("sidebar", "Mostrar u ocultar barra lateral", Some("Ctrl+CmdOrCtrl+S"))?)
        .item(&item("details", "Mostrar u ocultar detalles", Some("Alt+CmdOrCtrl+I"))?)
        .separator()
        .item(&item("bar", "Llamar a la barra", Some(bar_shortcut.as_str()).filter(|k| !k.is_empty()))?)
        .item(&item("view", "Vista normal o compacta", Some("CmdOrCtrl+Shift+Space"))?)
        .item(&item("presentation", "Presentación: orbe o inmersiva", Some("CmdOrCtrl+Shift+I"))?)
        .build()?;
    let window = SubmenuBuilder::new(app, "Ventana")
        .item(&item("main", "Eurus", Some("CmdOrCtrl+0"))?)
        .item(&item("agents", "Agentes", Some("CmdOrCtrl+1"))?)
        .item(&item("flows", "Flujos", Some("CmdOrCtrl+2"))?)
        .item(&item("context", "Contexto en vivo", Some("CmdOrCtrl+3"))?)
        .separator()
        .item(&PredefinedMenuItem::minimize(app, Some("Minimizar"))?)
        .item(&PredefinedMenuItem::maximize(app, Some("Zoom"))?)
        .build()?;
    let help = SubmenuBuilder::new(app, "Ayuda")
        .item(&item("help", "Eurus en GitHub", None)?)
        .build()?;
    MenuBuilder::new(app).items(&[&eurus, &file, &edit, &conversation, &view, &window, &help]).build()
}

pub fn on_event(app: &AppHandle, event: MenuEvent) {
    let id = event.id().0.clone();
    on_main(app, move |app, st| run(app, st, &id));
}

pub fn run(app: &AppHandle, st: &mut State, id: &str) {
    if IN_WINDOW.contains(&id) {
        // The main window in its normal view, then the command (its state lives there).
        windows::show_input(app, st);
        if !matches!(id, "call" | "task") {
            windows::expand_input(app, st);
        }
        super::emit(app, "input", "menu:command", vec![id.into()]);
        return;
    }
    match id {
        "settings" => windows::create_settings(app, st),
        "setup" => windows::create_setup(app, st),
        "restart" => relaunch(app, st),
        "main" => {
            windows::show_input(app, st);
            windows::expand_input(app, st);
        }
        "agents" => windows::show_agents(app, st, true),
        "flows" => windows::create_flows(app, st, None, None),
        "context" => windows::create_context(app, st),
        "bar" => windows::call_bar(app, st),
        "view" => {
            windows::show_input(app, st);
            if windows::input_is_normal(st) {
                windows::collapse_input(app, st)
            } else {
                windows::expand_input(app, st)
            }
        }
        "talk" => windows::talk(app, st),
        "mic" => windows::send_mic(app, st, "toggle"),
        "text" => {
            windows::show_input(app, st);
            windows::send_mic(app, st, "text");
        }
        "presentation" => {
            let next = if crate::store::presentation() == "immersive" { "orb" } else { "immersive" };
            windows::apply_presentation(app, st, next);
        }
        "help" => {
            let _ = std::process::Command::new("open").arg("https://github.com/dbeimer/eurus").spawn();
        }
        _ => {}
    }
}
