//! Press to Mute de los AirPods (macOS 14+), como la app del iPhone: la pulsación del tallo
//! llega al orbe como `input:mic` `mute` / `unmute`; en llamada, silenciar apaga el micro y
//! activarlo despierta a Eurus. El orbe devuelve el estado del micro con `set_muted`; a macOS solo
//! se le comunica cuando hace falta, porque hace sonar su propio aviso.
//!
//! macOS solo entrega la pulsación a una app que graba el micro y tiene el manejador puesto. El
//! micro de la llamada lo graba el proceso GPU de WebKit (que no lo acepta), así que durante la
//! llamada, con el micro activo, la app abre su propia captura (`set_capture`), que descarta el
//! audio. Silenciado se cierra (micro apagado de verdad): ahí los AirPods no reactivan.

use tauri::AppHandle;

#[cfg(target_os = "macos")]
mod mac {
    use block2::RcBlock;
    use objc2::rc::Retained;
    use objc2::runtime::{AnyClass, AnyObject, Bool};
    use objc2::msg_send;
    use std::cell::RefCell;
    use std::ptr;
    use std::sync::atomic::{AtomicI8, AtomicU64, Ordering};
    use std::time::{SystemTime, UNIX_EPOCH};

    /// Último estado del micro, puesto por el orbe (`set_muted`) o por una pulsación ya enviada
    /// (-1: ninguno). macOS llama al manejador también por nuestro propio `setInputMuted` y lo
    /// repite varias veces seguidas: lo que coincide con este estado no es una pulsación.
    static LAST_SET: AtomicI8 = AtomicI8::new(-1);
    /// Al abrirse la captura (llamada nueva, AirPods que se conectan o desconectan) macOS reenvía
    /// su estado al manejador; durante este margen no se toma como pulsación.
    static STARTED_MS: AtomicU64 = AtomicU64::new(0);
    const REPLAY_MS: u64 = 1500;

    fn now_ms() -> u64 {
        SystemTime::now().duration_since(UNIX_EPOCH).map_or(0, |d| d.as_millis() as u64)
    }

    #[link(name = "AVFAudio", kind = "framework")]
    extern "C" {}

    thread_local! {
        // ponytail: una captura en el hilo principal (los IPC llegan ahí); nada más la toca.
        static ENGINE: RefCell<Option<Retained<AnyObject>>> = const { RefCell::new(None) };
        static HANDLER: RefCell<Option<RcBlock<dyn Fn(Bool) -> Bool>>> = const { RefCell::new(None) };
    }

    /// `AVAudioApplication.sharedInstance`; None before macOS 14.
    fn shared() -> Option<&'static AnyObject> {
        let cls = AnyClass::get(c"AVAudioApplication")?;
        unsafe { msg_send![cls, sharedInstance] }
    }

    pub fn observe(on_change: impl Fn(bool) + 'static) {
        let Some(app) = shared() else { return };
        // macOS solo manda el gesto a la app que pone este manejador; ella silencia y responde
        // si pudo (YES: el orbe lo aplica, o lo ignora fuera de llamada).
        let _ = app;
        let handler: RcBlock<dyn Fn(Bool) -> Bool> = RcBlock::new(move |muted: Bool| -> Bool {
            let muted = muted.as_bool();
            let replay = now_ms().saturating_sub(STARTED_MS.load(Ordering::SeqCst)) < REPLAY_MS;
            eprintln!("[eurus] AirPods: gesto muted={muted} replay={replay} last={}", LAST_SET.load(Ordering::SeqCst)); // DEBUG temporal
            if !replay && LAST_SET.swap(muted as i8, Ordering::SeqCst) != muted as i8 {
                on_change(muted);
            } else if replay {
                // El reenvío no cambia nada: macOS vuelve al estado que tiene el orbe.
                let last = LAST_SET.load(Ordering::SeqCst);
                if last >= 0 && last != muted as i8 {
                    restore_later();
                }
            }
            Bool::YES
        });
        HANDLER.with(|cell| *cell.borrow_mut() = Some(handler));
        register();
    }

    /// Pone el manejador. Se repite con cada captura abierta: como en el iPhone, macOS solo
    /// cuenta como «acepta silenciar» a la app que lo puso con su audio ya activo.
    fn register() {
        let Some(app) = shared() else { return };
        HANDLER.with(|cell| {
            let Ok(slot) = cell.try_borrow() else { return };
            let Some(handler) = slot.as_ref() else { return };
            let mut err: *mut AnyObject = ptr::null_mut();
            let ok: Bool = unsafe {
                msg_send![app, setInputMuteStateChangeHandler: &**handler, error: &mut err]
            };
            if !ok.as_bool() {
                eprintln!("[eurus] AirPods: no se pudo registrar el gesto de silencio");
            } else {
                eprintln!("[eurus] AirPods: manejador registrado"); // DEBUG temporal
            }
        });
    }

    /// Vuelve a poner `LAST_SET` fuera del manejador: macOS lo llama desde su propio
    /// `setInputMuted` (también el de WebKit), y otro dentro de ese cierra la app.
    fn restore_later() {
        let Some(queue_cls) = AnyClass::get(c"NSOperationQueue") else { return };
        let restore = RcBlock::new(|| {
            let last = LAST_SET.load(Ordering::SeqCst);
            if last >= 0 {
                tell_system(last == 1);
            }
        });
        unsafe {
            let main: *mut AnyObject = msg_send![queue_cls, mainQueue];
            let _: () = msg_send![main, addOperationWithBlock: &*restore];
        }
    }

    /// El botón de la app. macOS suena con cada cambio que se le comunica, así que solo se entera
    /// si hace falta: al silenciar se cierra la captura (los AirPods ya no actúan) y basta con
    /// recordarlo; al activar, solo si lo silenció una pulsación y sigue silenciado para él.
    pub fn set_muted(muted: bool) {
        LAST_SET.store(muted as i8, Ordering::SeqCst);
        let Some(app) = shared() else { return };
        let system: Bool = unsafe { msg_send![app, isInputMuted] };
        if !muted && system.as_bool() {
            tell_system(false);
        }
    }

    fn tell_system(muted: bool) {
        let Some(app) = shared() else { return };
        let mut err: *mut AnyObject = ptr::null_mut();
        let _: Bool =
            unsafe { msg_send![app, setInputMuted: Bool::new(muted), error: &mut err] };
    }

    /// AVAudioEngine con un tap vacío en la entrada: la app cuenta como «grabando».
    pub fn set_capture(on: bool) {
        ENGINE.with(|cell| {
            let Ok(mut slot) = cell.try_borrow_mut() else { return };
            if let Some(engine) = slot.take() {
                unsafe {
                    let input: *mut AnyObject = msg_send![&*engine, inputNode];
                    let _: () = msg_send![input, removeTapOnBus: 0usize];
                    let _: () = msg_send![&*engine, stop];
                }
            }
            if !on {
                return;
            }
            let Some(cls) = AnyClass::get(c"AVAudioEngine") else { return };
            unsafe {
                let engine: Retained<AnyObject> = msg_send![cls, new];
                let input: *mut AnyObject = msg_send![&*engine, inputNode];
                let tap = RcBlock::new(|_buffer: *mut AnyObject, _when: *mut AnyObject| {});
                let format: *mut AnyObject = ptr::null_mut(); // nil: el formato de la entrada
                let _: () = msg_send![input, installTapOnBus: 0usize, bufferSize: 4096u32, format: format, block: &*tap];
                let mut err: *mut AnyObject = ptr::null_mut();
                let ok: Bool = msg_send![&*engine, startAndReturnError: &mut err];
                if !ok.as_bool() {
                    eprintln!("[eurus] AirPods: no se pudo abrir la captura del micro");
                    return;
                }
                STARTED_MS.store(now_ms(), Ordering::SeqCst);
                eprintln!("[eurus] AirPods: captura abierta"); // DEBUG temporal
                watch_config(&engine);
                *slot = Some(engine);
                register();
            }
        });
    }

    /// Al abrir la llamada los AirPods pasan a modo manos libres y AVAudioEngine se detiene solo
    /// (`AVAudioEngineConfigurationChangeNotification`): se vuelve a abrir si sigue la llamada.
    unsafe fn watch_config(engine: &AnyObject) {
        let (Some(center_cls), Some(string_cls), Some(queue_cls)) = (
            AnyClass::get(c"NSNotificationCenter"),
            AnyClass::get(c"NSString"),
            AnyClass::get(c"NSOperationQueue"),
        ) else {
            return;
        };
        let center: *mut AnyObject = msg_send![center_cls, defaultCenter];
        let name: *mut AnyObject = msg_send![
            string_cls,
            stringWithUTF8String: c"AVAudioEngineConfigurationChangeNotification".as_ptr()
        ];
        let main: *mut AnyObject = msg_send![queue_cls, mainQueue];
        let restart = RcBlock::new(|_note: *mut AnyObject| {
            // try_borrow: un aviso que llegase dentro de set_capture no debe entrar otra vez.
            if ENGINE.with(|cell| cell.try_borrow().is_ok_and(|e| e.is_some())) {
                set_capture(true);
            }
        });
        // ponytail: el observador no se quita; el motor viejo, ya parado, no vuelve a avisar.
        let _: *mut AnyObject = msg_send![
            center,
            addObserverForName: name,
            object: engine,
            queue: main,
            usingBlock: &*restart
        ];
    }
}

pub fn observe(app: &AppHandle) {
    #[cfg(target_os = "macos")]
    {
        let app = app.clone();
        mac::observe(move |muted| {
            let action = if muted { "mute" } else { "unmute" };
            super::on_main(&app, move |app, st| super::windows::send_mic(app, st, action));
        });
    }
    #[cfg(not(target_os = "macos"))]
    let _ = app;
}

pub fn set_muted(muted: bool) {
    #[cfg(target_os = "macos")]
    mac::set_muted(muted);
    #[cfg(not(target_os = "macos"))]
    let _ = muted;
}

pub fn set_capture(on: bool) {
    #[cfg(target_os = "macos")]
    mac::set_capture(on);
    #[cfg(not(target_os = "macos"))]
    let _ = on;
}
