// Helper STT: micrófono → SpeechAnalyzer + SpeechTranscriber (o DictationTranscriber con --vocab) → JSON por línea.
// {"text": "...", "final": false}
// Uso: ./stt-helper [--locale es-MX] [--vocab "Palabra1\nPalabra2"] [--preparar] [--archivo audio.wav] [--stdin]
// --preparar: baja el modelo y pide permisos, sin grabar.
// --stdin: audio por stdin en marcos `uint32 LE longitud + PCM16 mono 16 kHz`; longitud 0 = fin de turno
// (finaliza los resultados sin cerrar el proceso); EOF cierra.

import AVFoundation
import Foundation
import Speech

func arg(_ name: String) -> String? {
    let a = CommandLine.arguments
    guard let i = a.firstIndex(of: name), i + 1 < a.count else { return nil }
    return a[i + 1]
}

func log(_ msg: String) { FileHandle.standardError.write(Data((msg + "\n").utf8)) }
func fail(_ msg: String) -> Never { log(msg); exit(1) }

func emit(_ text: String, final: Bool) {
    let data = try! JSONSerialization.data(withJSONObject: ["text": text, "final": final])
    FileHandle.standardOutput.write(data + Data("\n".utf8))
}

// TCC le atribuye los permisos al proceso "responsable" (la app de terminal) y exige que
// SU Info.plist tenga las descripciones de uso; si no las tiene, mata al helper (SIGABRT).
// Solución: relanzarse con la responsabilidad "renunciada", así TCC usa el Info.plist
// embebido del helper y los permisos quedan a nombre de stt-helper.
// ponytail: responsibility_spawnattrs_setdisclaim es API privada (la usan Chromium y otros);
// si Apple la quita, empaquetar el helper como .app.
// Los procesos de trabajo de LiveKit ignoran SIGTERM y SIGINT, y el helper lo hereda: sin esto,
// ni el terminate() de Eurus ni el reenvío del padre llegan a cerrar al hijo.
signal(SIGTERM, SIG_DFL)
signal(SIGINT, SIG_DFL)
var hijo: pid_t = 0
if getenv("STT_HELPER_HIJO") == nil {
    typealias Disclaim = @convention(c) (UnsafeMutablePointer<posix_spawnattr_t?>, Int32) -> Int32
    guard let sym = dlsym(UnsafeMutableRawPointer(bitPattern: -2), "responsibility_spawnattrs_setdisclaim"),
          let exe = Bundle.main.executablePath else { fail("No se pudo relanzar el helper") }
    var attr: posix_spawnattr_t?
    posix_spawnattr_init(&attr)
    _ = unsafeBitCast(sym, to: Disclaim.self)(&attr, 1)
    setenv("STT_HELPER_HIJO", "1", 1)
    guard posix_spawn(&hijo, exe, nil, &attr, CommandLine.unsafeArgv, environ) == 0 else { fail("posix_spawn falló") }
    signal(SIGTERM) { _ in kill(hijo, SIGTERM) }  // stt.py termina al padre → que caiga el hijo
    signal(SIGINT, SIG_IGN)                       // Ctrl+C ya le llega al hijo (mismo grupo)
    // Si Eurus muere mientras el hijo aún arranca (descarga, permisos) y no lee el stdin,
    // el EOF no lo despierta: el padre también vigila y se lleva al hijo.
    Thread.detachNewThread { while getppid() != 1 { sleep(1) }; kill(hijo, SIGTERM); exit(0) }
    var st: Int32 = 0
    while waitpid(hijo, &st, 0) == -1 && errno == EINTR {}
    exit(st & 0x7f == 0 ? (st >> 8) & 0xff : 128 + (st & 0x7f))
}
// Si el padre muere (p. ej. kill -9), no seguir grabando huérfano. En un hilo propio: con
// --stdin el actor principal queda bloqueado leyendo y un Task nunca llegaría a ejecutarse.
Thread.detachNewThread { while getppid() != 1 { sleep(1) }; exit(0) }

let pedido = Locale(identifier: arg("--locale") ?? "es-MX")

// Por defecto SpeechTranscriber: el modelo nuevo y más preciso. Con --vocab se usa
// DictationTranscriber, el único que acepta vocabulario propio (contextualStrings).
let transcriber: any SpeechModule
let escuchar: () -> Task<Void, Error>
if arg("--vocab") != nil {
    guard let locale = await DictationTranscriber.supportedLocale(equivalentTo: pedido) else {
        fail("Locale no soportado por DictationTranscriber: \(pedido.identifier)")
    }
    let t = DictationTranscriber(locale: locale, preset: .progressiveLongDictation)
    transcriber = t
    escuchar = { Task { for try await r in t.results { emit(String(r.text.characters), final: r.isFinal) } } }
    log("Modelo: DictationTranscriber \(locale.identifier)")
} else {
    guard let locale = await SpeechTranscriber.supportedLocale(equivalentTo: pedido) else {
        fail("Locale no soportado por SpeechTranscriber: \(pedido.identifier)")
    }
    let t = SpeechTranscriber(locale: locale, preset: .progressiveTranscription)
    transcriber = t
    escuchar = { Task { for try await r in t.results { emit(String(r.text.characters), final: r.isFinal) } } }
    log("Modelo: SpeechTranscriber \(locale.identifier)")
}

if let req = try await AssetInventory.assetInstallationRequest(supporting: [transcriber]) {
    log("Descargando modelo…")
    try await req.downloadAndInstall()
}
log("Modelo instalado.")

// Permisos (TCC). El micrófono solo hace falta cuando el helper graba él mismo: con --stdin
// (Eurus) o --archivo el audio llega de fuera.
let usaMicro = !CommandLine.arguments.contains("--stdin") && arg("--archivo") == nil
if usaMicro, !(await AVCaptureDevice.requestAccess(for: .audio)) {
    fail("Sin permiso de micrófono: actívalo para tu terminal en Ajustes > Privacidad y seguridad > Micrófono.")
}
let permisoVoz = await withCheckedContinuation { c in SFSpeechRecognizer.requestAuthorization { c.resume(returning: $0) } }
guard permisoVoz == .authorized else {
    fail("Sin permiso de reconocimiento de voz: actívalo para tu terminal en Ajustes > Privacidad y seguridad > Reconocimiento de voz.")
}
log("Permisos OK.")
if CommandLine.arguments.contains("--preparar") { exit(0) }

let analyzer = SpeechAnalyzer(modules: [transcriber])

if let path = arg("--vocab") {  // palabras separadas por saltos de línea
    let palabras = path
        .split(whereSeparator: \.isNewline)
        .map { $0.trimmingCharacters(in: .whitespaces) }
        .filter { !$0.isEmpty }
    let ctx = AnalysisContext()
    ctx.contextualStrings = [.general: palabras]
    try await analyzer.setContext(ctx)
}

guard let formato = await SpeechAnalyzer.bestAvailableAudioFormat(compatibleWith: [transcriber]) else {
    fail("Sin formato de audio compatible")
}
try await analyzer.prepareToAnalyze(in: formato)

// Audio (micrófono o archivo) → convertir al formato del analizador → stream de entrada.
let (entrada, cont) = AsyncStream<AnalyzerInput>.makeStream()
var conv: AVAudioConverter?

// El micrófono del MacBook entrega 3 canales crudos (el array de micrófonos); AVAudioConverter
// no sabe mezclar 3→1 sin layout de canales, así que se mezcla a mono a mano antes de convertir.
func aMono(_ buf: AVAudioPCMBuffer) -> AVAudioPCMBuffer {
    let n = Int(buf.format.channelCount)
    guard n > 1, let ch = buf.floatChannelData,
          let fmt = AVAudioFormat(standardFormatWithSampleRate: buf.format.sampleRate, channels: 1),
          let mono = AVAudioPCMBuffer(pcmFormat: fmt, frameCapacity: buf.frameLength) else { return buf }
    mono.frameLength = buf.frameLength
    for i in 0..<Int(buf.frameLength) {
        var suma: Float = 0
        for c in 0..<n { suma += ch[c][i] }
        mono.floatChannelData![0][i] = suma / Float(n)
    }
    return mono
}

func alimentar(_ entradaBuf: AVAudioPCMBuffer) {
    let buf = aMono(entradaBuf)
    if conv == nil || conv!.inputFormat != buf.format { conv = AVAudioConverter(from: buf.format, to: formato) }
    guard let conv else { fail("No se puede convertir \(buf.format) → \(formato)") }
    let cap = AVAudioFrameCount(Double(buf.frameLength) * formato.sampleRate / buf.format.sampleRate) + 1
    guard let out = AVAudioPCMBuffer(pcmFormat: formato, frameCapacity: cap) else { return }
    var entregado = false
    var err: NSError?
    conv.convert(to: out, error: &err) { _, status in
        if entregado { status.pointee = .noDataNow; return nil }
        entregado = true
        status.pointee = .haveData
        return buf
    }
    if let err { log("Error convirtiendo audio: \(err)") }
    if out.frameLength > 0 { cont.yield(AnalyzerInput(buffer: out)) }
}

// Global: si fuera local al bloque del micrófono, se liberaría y la captura se cortaría.
let engine = AVAudioEngine()
let resultados = escuchar()
try await analyzer.start(inputSequence: entrada)

if let path = arg("--archivo") {
    // Prueba sin micrófono: mismo camino de conversión y análisis, leyendo un archivo.
    let f = try AVAudioFile(forReading: URL(fileURLWithPath: path))
    while let buf = AVAudioPCMBuffer(pcmFormat: f.processingFormat, frameCapacity: 4096),
          (try? f.read(into: buf)) != nil, buf.frameLength > 0 {
        alimentar(buf)
    }
    cont.finish()
    try await analyzer.finalizeAndFinishThroughEndOfInput()
} else if CommandLine.arguments.contains("--stdin") {
    // Proceso persistente (Eurus): el audio llega ya en PCM16 mono 16 kHz. Se lee en un hilo
    // propio, como un servidor de streaming: el actor principal queda libre para emitir los
    // parciales en tiempo real, y un cierre que tarde nunca detiene la entrada de audio.
    let formatoIn = AVAudioFormat(commonFormat: .pcmFormatInt16, sampleRate: 16000, channels: 1, interleaved: true)!
    func leer(_ n: Int) -> Data? {
        var datos = Data()
        while datos.count < n {
            guard let trozo = try? FileHandle.standardInput.read(upToCount: n - datos.count), !trozo.isEmpty else { return nil }
            datos += trozo
        }
        return datos
    }
    log("Escuchando…")
    Thread.detachNewThread {
        // Un hilo propio no vacía el autorelease pool: sin uno por marco, cada lectura y cada
        // buffer convertido se quedaban en memoria toda la sesión (~10 MB por minuto de audio).
        var seguir = true
        while seguir {
            autoreleasepool {
                guard let cabecera = leer(4) else { seguir = false; return }
                let n = Int(cabecera.withUnsafeBytes { $0.loadUnaligned(as: UInt32.self) }.littleEndian)
                if n == 0 {
                    // Fin de frase (el VAD de Eurus vía flush): el dictado entrega su resultado final.
                    Task { do { try await analyzer.finalize(through: nil) } catch { log("Error al cerrar la frase: \(error)") } }
                    return
                }
                guard let datos = leer(n) else { seguir = false; return }
                let frames = AVAudioFrameCount(n / 2)
                guard let buf = AVAudioPCMBuffer(pcmFormat: formatoIn, frameCapacity: frames) else { return }
                buf.frameLength = frames
                _ = datos.withUnsafeBytes { memcpy(buf.int16ChannelData![0], $0.baseAddress!, Int(frames) * 2) }
                alimentar(buf)
            }
        }
        // EOF: Eurus cerró el stdin (aclose o murió); nadie espera ya resultados.
        exit(0)
    }
} else {
    let mic = engine.inputNode.outputFormat(forBus: 0)
    log("Micrófono: \(Int(mic.sampleRate)) Hz, \(mic.channelCount) canal(es)")
    var muestras = 0.0, picos = [Float](repeating: 0, count: Int(mic.channelCount)), avisado = false
    engine.inputNode.installTap(onBus: 0, bufferSize: 4096, format: mic) { buf, _ in
        // Aviso si los primeros 3 s llegan en silencio absoluto (permiso o dispositivo mal).
        if !avisado, let ch = buf.floatChannelData {
            for c in picos.indices { for i in 0..<Int(buf.frameLength) { picos[c] = max(picos[c], abs(ch[c][i])) } }
            muestras += Double(buf.frameLength)
            if muestras > mic.sampleRate * 3 {
                avisado = true
                log(picos.max()! < 0.0001 ? "⚠️ El micrófono solo entrega silencio." : "Micrófono OK (picos por canal \(picos)).")
            }
        }
        alimentar(buf)
    }
    engine.prepare()
    try engine.start()
    log("Escuchando… (Ctrl+C para salir)")
}
try await resultados.value
