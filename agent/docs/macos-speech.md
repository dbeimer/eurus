# Voz nativa de macOS (STT y TTS)

Dos proveedores opcionales que usan los motores de voz del sistema, sin modelos que
descargar en el repo ni servidores aparte. Ninguno es el activo por defecto: `mlx_whisper`
y `phonon` siguen en `config.yaml`.

- `macos_stt`: un helper Swift persistente (`SpeechAnalyzer`) recibe el audio de la sesión por
  stdin y devuelve parciales en tiempo real. `model: dictation` (por defecto) admite
  vocabulario propio; `model: transcriber` usa el modelo nuevo, sin vocabulario.
- `macos_tts`: `AVSpeechSynthesizer` por PyObjC, en proceso. Entrega buffers PCM16 mono a la
  frecuencia de la voz (22 050 Hz con Paulina mejorada) sin reproducir por los altavoces.
  También lo usa la herramienta de lectura en voz alta.

## Requisitos

- macOS 26 o superior (`SpeechAnalyzer`) y Xcode Command Line Tools (`xcode-select --install`)
  para compilar el helper. El TTS solo necesita macOS y PyObjC.
- `uv sync` instala `pyobjc-framework-AVFoundation` (grupo `voice`).

## Instalar el STT

Desde la raíz del repo:

```sh
uv sync
sh helpers/macos-stt/build.sh
storage/bin/stt-helper --preparar --locale es-MX
```

`build.sh` compila `helpers/macos-stt/main.swift` a `storage/bin/stt-helper` (ignorado por
git) con un `Info.plist` embebido e identificador `io.github.dbeimer.eurus-stt-helper`.
`--preparar` descarga el modelo del sistema y pide los permisos una sola vez; debe terminar
con «Permisos OK.». Concede **Micrófono** y **Reconocimiento de voz** en Ajustes del Sistema >
Privacidad y seguridad. En la ejecución normal el helper no se prepara de nuevo: arranca una vez
por sesión en `load()`, antes del micrófono, y se reutiliza en todos los turnos.

Nota sobre permisos: macOS atribuye los permisos al proceso «responsable» (la terminal o
`uv`), que no tiene las descripciones de uso. El helper se relanza a sí mismo con
`responsibility_spawnattrs_setdisclaim` para que TCC use su propio `Info.plist`. Es una API
privada (la usan Chromium y otros); si Apple la retira, empaqueta el helper como `.app`.

## Instalar las voces

Descarga la voz mejorada o premium en Ajustes del Sistema > Accesibilidad > Contenido
leído > Voz del sistema > Gestionar voces (por ejemplo, Paulina). Elegir la voz por prefijo
(`voice: Paulina`) toma la de mayor calidad instalada; si no está, se usa la mejor del
`language` (sin voces heredadas «eloquence») y el log lo avisa. Sin voces del idioma, la
preparación falla indicando esta ruta.

## Configurar y activar

Los bloques ya están en `eurus/config/config.yaml`, comentados. Descoméntalos y selecciona:

```yaml
pipeline:
  stt_provider: macos_stt
  macos_stt:
    binary_path: storage/bin/stt-helper
    locale: es-MX
    model: dictation        # o transcriber (sin vocabulario)
    startup_timeout_seconds: 30
    vocabulary: [Acme, TaskHub, Billify, Eurus, Ana, LiveKit, FastAPI, NestJS, Next.js, Claude Code, Codex, OpenSpec, AeroSpace, Linear, Docker]
  tts_provider: macos_tts
  macos_tts:
    voice: Paulina          # prefijo del nombre
    language: es            # respaldo
    rate: 0.5               # 0.0-1.0; 0.5 es el neutro de AVSpeech
    pitch: 1.0              # 0.5-2.0
    segment_chars: 80
    segment_timeout_ms: 100
```

El vocabulario del STT es la unión, sin duplicados y en orden, de `macos_stt.vocabulary` y los
términos de `eurus/memory/VOCABULARY.md` (se lee al arrancar el helper). Con `transcriber` se
ignora y el log avisa una vez.

Si desde el último cierre no llegó audio nuevo, un flush de LiveKit no envía el cierre al helper.

Prueba con `uv run eurus console`. En modo texto no se arranca ni el helper ni el sintetizador;
se preparan al activar voz y se reutilizan.

## Troceo del TTS

Reutiliza `segment_cut`: corta tras `. ! ? … ; :` solo si sigue un espacio, y en saltos de
línea, de modo que `3.5`, `Next.js` o `v1.2.3` no se parten. Una sola palabra seguida de
punto no se corta (salvo tras `…`). Prueba: `uv run python -m pytest tests/adapters/audio/test_segment_cut.py`.

## Limitaciones

- AVSpeech solo entrega los buffers por el run loop del hilo principal: el event loop debe
  correr en el hilo principal (así es en `eurus console` y en el worker).
- Si el helper no emite el final tras cerrar el turno, a los 3 s se usa el último parcial.
- Si el helper muere, el stream falla con un error no reintentable; al cerrar Eurus el helper
  sale solo al cerrarse su stdin.

## Rollback

Vuelve a `stt_provider: mlx_whisper` y `tts_provider: phonon` en `config.yaml`. No hay datos
que migrar; `storage/bin/stt-helper` se puede borrar.
