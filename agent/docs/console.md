# Consola y pipeline de voz

`uv run eurus console_v2` ejecuta el mismo agente con audio local y una interfaz
animada en la terminal. Requiere `EURUS_OPENAI_API_KEY`, acceso al micrófono y una terminal
interactiva en macOS/Linux. No necesita una sala ni credenciales de LiveKit.

Pulsa **Tab** durante la sesión para alternar entre voz y texto, sin reiniciar ni
perder el contexto. En texto, el micrófono y la reproducción quedan suspendidos;
tampoco se ejecuta TTS (ElevenLabs, OpenAI, Kokoro, Pocket TTS o Phonon). Con Realtime se solicita
salida de solo texto al servidor, evitando generar audio. Las llamadas al modelo
de texto siguen teniendo su consumo normal. Al volver a voz se conserva el
estado anterior de silencio del micrófono. El
motor elegido con `--mode pipeline` o `--mode realtime` no cambia con Tab.

En modo texto, la conversación ocupa todo el ancho y el campo de escritura
muestra hasta tres líneas. La esfera, los medidores y el estado del micrófono
quedan en la vista de voz. Puedes consultar la actividad técnica con `Ctrl+L`.

En modo texto:

- Escribe tu mensaje; `Enter` lo envía y `Backspace` permite corregirlo.
- `PgUp` / `PgDn`: recorrer el historial sin modificar el borrador.
- El texto pegado ocupa una sola línea; sus saltos de línea se convierten en espacios.
- `Ctrl+X`: interrumpir; `Ctrl+L`: abrir/cerrar logs; `Esc`: volver desde logs.
- `Ctrl+C`: salir. Las letras `q`, `m`, `i`, etc. se escriben normalmente.
- `Ctrl+N`: comenzar una nueva conversación en texto, voz o desde la vista de logs.
- Mientras Eurus responde o cambia de modo, el borrador se conserva; pulsa `Enter`
  cuando termine. Cambiar de modo o abrir logs también conserva el borrador.
- Si falla la restauración del audio, puedes seguir escribiendo y reintentar con Tab.

Los mismos controles se pueden probar con `--demo`, sin dispositivos ni red.
En voz se mantienen los atajos originales:

- `m`: silenciar/reactivar el micrófono.
- `i`: interrumpir la respuesta del agente.
- `k` / `j`: recorrer el historial hacia arriba/abajo.
- `c` o `Ctrl+N`: comenzar una nueva conversación.
- `l`: abrir/cerrar la vista de logs en tiempo real; `Esc` vuelve a la conversación.
- `q` o `Ctrl+C`: cerrar la sesión.

Nueva conversación interrumpe el turno activo y espera a que se resuelvan sus
herramientas antes de borrar el contexto de mensajes y resultados anteriores,
la actividad visible y el borrador. Conserva identidad, memoria persistente,
herramientas, motor, modo y preferencia de micrófono. No borra logs ni archivos,
no revierte efectos de herramientas y no genera un saludo automático; en texto
continúa sin TTS. Si falla el reinicio, conserva la vista y el borrador, muestra
el error y bloquea nuevos turnos hasta reintentar con `Ctrl+N`; `Ctrl+C` permite salir.

Por voz o texto también puedes pedirlo ("hablemos de otra cosa", "empecemos de cero"):
Eurus contesta con una frase corta y el reinicio, el mismo de `Ctrl+N` y del RPC
`resetContext`, se ejecuta al terminar de hablar. Una pregunta de otro tema no reinicia,
y con el puente a un agente de código activo la frase va al agente. Si falla, no reintenta.

En logs, `espacio` pausa/reactiva el seguimiento, `k` / `j` recorren las líneas y
`f` alterna los filtros Todos, INFO+, WARNING+ y ERROR+. El modo de interacción se mantiene
y en voz los controles `m` / `i` siguen disponibles. La pausa conserva la vista
mientras llegan nuevas entradas. Se mantienen hasta 1000 líneas en memoria;
el archivo completo sigue disponible en disco.
Al abrir la vista se reactiva el seguimiento con el filtro Todos. El archivo
incluye los niveles TRACE/DEBUG del SDK, los campos adicionales de sus eventos,
las transcripciones, los cambios de estado y los errores de sesión.

Prueba la interfaz sin audio ni llamadas al modelo con
`uv run eurus console_v2 --demo`. La cabecera muestra una esfera de partículas blancas
con profundidad y giro suave. Al escuchar se expande con el micrófono.
En reposo, ondas lentas recorren su superficie como pequeñas dunas; se suavizan
cuando detecta voz para dar paso a la reacción al audio. Al pensar
gira más rápido y cambia su inclinación. Al hablar pulsa con el audio de Eurus.
Al silenciar el micrófono queda tenue y quieta, salvo mientras habla Eurus.
Los caracteres braille aportan ocho posiciones de puntos por celda, sin fondos
pintados. El demo permite ver el movimiento sin abrir dispositivos de audio.
Usa `--list-devices` para listar dispositivos y
`--input-device "nombre"` / `--output-device "nombre"` para seleccionarlos.
Los logs se guardan en `eurus/storage/logs/console_v2.log`.
El interior del cubo se llena de partículas según la ventana de contexto usada;
la ventana por modelo se define en `context_windows` de `eurus/config/config.yaml`.

La conversación muestra el texto de Eurus conforme LiveKit lo entrega, tanto en
voz como en texto. Al finalizar, el mensaje definitivo reemplaza el texto parcial
sin duplicarlo en el historial.

La consola original (`uv run eurus console`) sigue disponible.

### Pipeline con Whisper local

Además de Realtime, `console_v2` permite separar transcripción, razonamiento y voz:
Whisper local → LLM de texto → TTS configurable (ElevenLabs, OpenAI, Kokoro, Pocket TTS o Phonon).
Reutiliza herramientas, memoria,
partículas, interrupciones y vista de logs.

```bash
uv sync   # incluye el grupo voice (Whisper, Kokoro, Phonon, MLX)
uv run eurus console_v2 --mode pipeline
```

Usa `--no-sync` para conservar la dependencia opcional instalada con `uv pip`.
Para volver a Realtime: `uv run --no-sync eurus console_v2 --mode realtime`.
También puedes cambiar `voice.mode` en `eurus/config/config.yaml`; esto aplica
al worker y a la consola original. La configuración actual usa `pipeline`.

El STT es Whisper en Metal con MLX (`pipeline.mlx_whisper`, ver más abajo). Se carga
antes de abrir el micrófono y procesa cada turno en un hilo. No ofrece
transcripciones parciales mientras hablas; espera al final del turno.

`pipeline.llm_model`, `tts_model` y `tts_voice` son independientes de Realtime.
El LLM usa `gpt-4.1-mini` y necesita `EURUS_OPENAI_API_KEY`: el texto transcrito se
envía a OpenAI. Con `tts_provider: kokoro`, la síntesis de voz es local.
`gpt-4o-mini-tts` y `coral` se conservan para el proveedor TTS opcional `openai`.
La latencia y el ahorro dependerán del equipo, modelos y uso.

El pipeline filtra ruidos breves con `pipeline.vad`: umbral de voz `0.8`,
voz mínima `0.25 s` y silencio mínimo `0.45 s`, conservando `0.5 s` de audio
previo. Los dos primeros son altos a propósito: un fragmento de ruido sin voz
hace que Whisper invente frases como "Suscríbete" o "Gracias por ver", y la
forma de evitarlo es que ese audio no llegue al STT. Tras el silencio,
`pipeline.endpointing` (`min_delay 0.2 s`, `max_delay 2.5 s`, `mode: dynamic`)
fija la espera antes de confirmar el turno. `pipeline.interruption.min_duration`
exige `0.8 s` de voz para cortar al agente; bájalo a `0.5` si quieres reaccionar
antes al interrumpir. Si pierde voz suave, baja `activation_threshold` hacia
`0.7`. La tecla `i` sigue interrumpiendo al instante. El fin de turno lo decide un modelo local de audio (`turn_detection:
model`, ver [docs/turn-detection.md](docs/turn-detection.md)): confirma tras
`endpointing.min_delay` cuando la frase suena terminada y espera hasta `max_delay`
si pareces a mitad de idea. `turn_detection: vad` vuelve al silencio fijo.
Mientras Eurus habla, el micrófono se cierra solo y se reabre al volver
a escuchar, así su propia voz por los altavoces nunca lo interrumpe; para cortarlo
hablando, pulsa `m` y habla, o `i` para cortar sin hablar.
`min_words` queda en cero porque Whisper entrega texto al terminar la
frase; exigir palabras retrasaría la interrupción hasta recibir esa transcripción.
Estos ajustes reducen falsos positivos, pero no eliminan voces de fondo o eco.

Cada turno de voz deja en el log una línea `Turn latency | speech=... eou_ms=...
stt_ms=... ttft_ms=... ttfb_ms=... stt=... llm=... tts=...` con milisegundos y
proveedores, sin texto ni audio. `eou_ms` es la espera desde que dejas de hablar
hasta confirmar el turno, `stt_ms` lo que tarda la transcripción final tras ese
silencio, `ttft_ms` el primer token del LLM y `ttfb_ms` el primer audio del TTS.
Un valor `-` significa que el SDK no lo informó en ese turno (interrupción o texto).
Si `stt_ms` supera a `eou_ms` de forma habitual, el STT llega tarde: sube
`min_delay` o reduce la carga del servidor STT.

### STT local en Metal con MLX Whisper

`pipeline.stt_provider: mlx_whisper` (activo) ejecuta Whisper `small` en la GPU
de Apple Silicon y transcribe 6 s de voz en unos 0.4 s. Viene en el
grupo `voice` del `pyproject.toml`, que `uv sync` instala. Modelo, idioma
y carpeta de descarga en `pipeline.mlx_whisper`; consulta
[instalación, medidas y reversión](docs/mlx-whisper-stt.md).

### STT local incremental con Nemotron

`pipeline.stt_provider: nemotron` conecta a Nemotron 3.5 ASR Streaming Q8 mediante
NeMo-Speech.cpp en loopback. Procesa voz mientras llega y entrega parciales; el
VAD de LiveKit sigue confirmando los turnos. Es opcional: sin esa clave se conserva
Whisper small int8. Consulta [instalación fijada, configuración, evaluación y
reversión](docs/nemotron-stt.md). El servidor se inicia por separado; no requiere CUDA.

### STT en streaming con WhisperLiveKit

`pipeline.stt_provider: whisperlivekit` usa un servidor local de WhisperLiveKit (SimulStreaming)
con el mismo MLX Whisper `small`: da texto parcial mientras hablas. Es opcional y se arranca
aparte, desde `eurus-agent/`:

```bash
uv tool install whisperlivekit --with mlx-whisper
HF_HUB_CACHE=$PWD/storage/models/whisper-mlx HF_HUB_OFFLINE=1 \
  wlk serve --host 127.0.0.1 --port 8000 --backend mlx-whisper \
    --backend-policy simulstreaming --model small --lan es --pcm-input -l WARNING
```

En esta Mac el texto final llega más tarde que con Whisper por lotes; consulta
[configuración, funcionamiento y medidas](docs/whisperlivekit-stt.md).

### TTS local con Kokoro

Kokoro es una alternativa con `tts_provider: kokoro`: voz femenina española `ef_dora`,
velocidad `1.0`, modelo Kokoro v1.0 en precisión completa y ONNX Runtime en CPU.
Se ejecuta dentro del proceso de Eurus: no necesita Docker ni un servidor TTS.
La síntesis ocurre en un hilo, por frases mediante el adaptador de LiveKit;
la inferencia de una frase ya iniciada puede terminar en segundo plano al interrumpir.
Se usan dos hilos de inferencia para compartir CPU con Whisper en el M1.

```bash
uv sync
uv run eurus console_v2
```

La primera ejecución descarga el modelo y las voces desde las releases de
[kokoro-onnx](https://github.com/thewh1teagle/kokoro-onnx) a
`storage/models/kokoro/` (aproximadamente 350 MB). Las descargas completadas se
reutilizan; las incompletas no se usan como modelos. No se abre el micrófono
hasta terminar de cargar. Después de esa descarga, el TTS funciona sin conexión.
Puedes borrar esa carpeta con Eurus cerrado para liberar espacio.

Configura `pipeline.kokoro.voice` (`ef_dora`, `em_alex` o `em_santa` para español),
`language: es`, `speed`, `download_root` y `cpu_threads` en el YAML.
La voz preferida es subjetiva; `ef_dora` es el punto de partida, no una garantía
de superar a las otras voces. Si falla la carga de espeak-ng en macOS, instala
`brew install espeak-ng` y vuelve a iniciar.

Para volver al TTS de OpenAI, cambia `pipeline.tts_provider` a `openai`;
`tts_model` y `tts_voice` se conservan para esa opción. Con Kokoro, el texto de la
respuesta no se envía a una API TTS: solo el LLM de texto sigue usando OpenAI.

### LLM con OAuth de OpenAI

El login reutiliza el flujo PKCE del script `../agents/test.mjs`, guardando las
credenciales sin mostrarlas en la terminal:

```bash
node scripts/openai-login.mjs
```

Abre la URL indicada y autoriza tu cuenta. Las credenciales quedan en
`storage/auth/openai-oauth.json`, excluido de Git y con permisos privados.
El acceso se renueva automáticamente cuando existe un refresh token.
Para desconectar, elimina ese archivo con Eurus cerrado.

En `pipeline`, selecciona `llm_provider: openai_oauth` y configura `llm_model`
con un modelo disponible para tu cuenta. Después inicia
`uv run --no-sync eurus console_v2`. Con Whisper y Kokoro locales, esta opción
no requiere `EURUS_OPENAI_API_KEY`. Realtime y el TTS de OpenAI sí siguen requiriéndola.
Se usa el adaptador Responses de LiveKit con streaming HTTP y `store: false`,
conservando las herramientas del agente. El proveedor `openai` sigue disponible.
La disponibilidad de modelos y los límites dependen de la cuenta autorizada.

### LLM con Claude vía OpenRouter

Alternativa sin OAuth: define `EURUS_OPENROUTER_API_KEY` en `.env` y en `pipeline` usa
`llm_provider: openrouter` con `llm_model: anthropic/claude-haiku-5.5` (o cualquier
modelo de OpenRouter). Usa la API compatible con OpenAI de LiveKit apuntando a
`https://openrouter.ai/api/v1`.

Para configurar OAuth de forma interactiva:

```bash
uv run --no-sync eurus oauth_setup
```

El asistente ofrece login por URL con guardado automático o pegar un access token
con entrada oculta. Verifica el acceso, lista los modelos de la cuenta y permite
seleccionar uno. Actualiza `voice.mode`, `pipeline.llm_provider` y `llm_model`;
las credenciales se guardan separadamente en `storage/auth/openai-oauth.json`.
Si pegas un token, indica su tiempo de validez restante: sin refresh token tendrás
que repetir el asistente cuando expire. El login por navegador es la opción recomendada.


### ElevenLabs TTS

ElevenLabs es una alternativa desactivada; su bloque de configuración está comentado.
El modelo se configura en `pipeline.elevenlabs.model`.
Añade `voice_id` en
`pipeline.elevenlabs.voice_id` y tu clave a `.env` como `EURUS_ELEVENLABS_API_KEY`.
El plugin viene en el grupo `voice` (`uv sync`); reinicia la consola. Kokoro sigue disponible en
el código; su bloque de configuración está comentado para la prueba.

### Pocket TTS Rust local

`tts_provider: pocket_tts` permite entrada de texto y salida de audio incrementales
con un proceso Rust persistente, español por defecto e int8. No instala PyTorch ni
MLX en Eurus. Es el proveedor activo, con español, voz `lola`, int8 y cuatro hilos.
Consulta [instalación, preparación de caché, streaming y rollback](docs/pocket-tts.md).

### Phonon 40M Multilingual local

`tts_provider: phonon` añade síntesis local incremental mediante el runtime Rust
`ptts`, con español por defecto y normalización configurable en cinco idiomas.
Consulta [instalación opcional, acceso a pesos y configuración](docs/phonon-tts.md).
La evaluación de voz y rendimiento queda a cargo del usuario.
