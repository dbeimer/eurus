# Nemotron STT local

Nemotron 3.5 ASR Streaming 0.6B Q8_0 transcribe español mientras llega el audio.
Whisper small int8 sigue siendo el proveedor por omisión. Nemotron requiere un
servidor local cuyo proceso administra la sesión LiveKit; no sustituye el TTS ni el LLM.

## Runtime y pesos fijados

Verificados en Apple M1 (8 núcleos, 8 GB), macOS 26.5.2:

- NeMo-Speech.cpp **v0.3.0**, commit `20999cc921d2b14aa58708f61756a8b2e787ba20`.
- Binario macOS aarch64 Metal SHA-256:
  `2b972ed8b5dba07492212acf8cb75cbf34ecb141198ffa1997febe84b7c4d9ed`.
- Binario macOS aarch64 CPU SHA-256:
  `2c3a7a719b778daeb14f147e011891f16e4b2ac62388d8b8d8b365cc2eebdf15`.
- Pesos `nvidia/nemotron-3.5-asr-streaming-0.6b`, revisión
  `1c8deaecc64b91f034d73e08dd8b64625eb3395d`, archivo
  `nemotron-3.5-asr-streaming-0.6b.q8_0.gguf` (741548352 bytes), SHA-256
  `a5c435f294eea8f88ce68dd27b8c3bfea7f777cb2fbba04fcd30eaa555f429ae`.
- Runtime: Apache-2.0. Pesos: NVIDIA Open Model License (OpenMDW 1.1), según
  el índice incluido en la release; revisar las condiciones del modelo al distribuirlo.

Fuentes: [release](https://github.com/NVIDIA/NeMo-Speech.cpp/releases/tag/v0.3.0),
[índice fijado](https://github.com/NVIDIA/NeMo-Speech.cpp/blob/v0.3.0/models/index.json),
[modelo y licencia](https://huggingface.co/nvidia/nemotron-3.5-asr-streaming-0.6b).

## Comprobación inicial

Ambos backends reconocieron exactamente una muestra sintética española de 7.2 s
producida con Phonon. Con envío de audio en tiempo real, Metal produjo el primer
parcial a 1.275 s y finalizó 89 ms después de commit; CPU, 1.315 s y 222 ms.
Es una comprobación de funcionamiento, no la comparación completa con Whisper.
Se elige Metal para la receta inicial por su menor espera en esta muestra.
RSS residente observado tras la prueba: servidor Metal 268 MiB, CPU 587 MiB;
RSS no incluye necesariamente toda la memoria GPU/unificada ni representa el pico.
Los servidores estaban cargados simultáneamente; falta medir el pipeline completo.

El protocolo de v0.3.0 confirma `session.created` → `session.update` →
`session.updated`; los eventos `.delta` contienen fragmentos incrementales y
`.completed` contiene el texto final completo. `input_audio_buffer.committed`
llega después del final. No hay identificador de segmento, solo `event_id`.
Los parciales son provisionales y el final es autoritativo.

El servidor se ejecuta con endpointing propio desactivado: LiveKit conserva el
VAD y envía flush/commit al terminar el turno. Así no se añade un segundo silencio
al `min_silence_duration` configurado. End-input también confirma y drena el audio.
Cancelar descarta audio; no debe generar una transcripción final inventada.

## Estado

Integración y evaluación comparativa completadas. Nemotron Q8 está activo
temporalmente para una prueba manual, con Metal en `http://127.0.0.1:18081`.
Whisper sigue disponible como alternativa; la evaluación previa mostró una
regresión de precisión en el conjunto sintético (ver resultados al final).

La configuración opcional es `pipeline.stt_provider: nemotron` y
`pipeline.nemotron: {base_url: 'http://127.0.0.1:8080', language: es-ES,
timeout_seconds: 30, right_context: 1, hotword_boost: 10}`. `right_context` fija el lookahead RNNT
del servidor (`--asr.streaming.rnnt_right_context`) en tramas de 80 ms: 0/1/3/6/13 =
80/160/320/560/1120 ms según la ficha del modelo, -1 = máximo; 1 por omisión. El
servidor acepta otros valores sin avisar, por eso se rechazan. Solo se admite HTTP en loopback sin credenciales ni ruta;
`localhost` se normaliza a 127.0.0.1 para evitar resolución externa. El timeout
debe ser positivo y finito. Omitir `stt_provider` conserva Whisper y sus opciones.

## Arranque local

En este checkout ya están descargados los dos binarios y el GGUF verificados.
Para preparar otro Mac Apple Silicon, desde la raíz del proyecto:

```bash
mkdir -p storage/bin/nemo-speech-metal storage/models/nemotron
curl -fL https://github.com/NVIDIA/NeMo-Speech.cpp/releases/download/v0.3.0/nemo-speech-0.3.0-macos-aarch64-metal.tar.gz -o /tmp/nemo-metal.tar.gz
echo '2b972ed8b5dba07492212acf8cb75cbf34ecb141198ffa1997febe84b7c4d9ed  /tmp/nemo-metal.tar.gz' | shasum -a 256 -c -
tar --strip-components=1 -xzf /tmp/nemo-metal.tar.gz -C storage/bin/nemo-speech-metal
curl -fL https://huggingface.co/nvidia/nemotron-3.5-asr-streaming-0.6b/resolve/1c8deaecc64b91f034d73e08dd8b64625eb3395d/nemotron-3.5-asr-streaming-0.6b.q8_0.gguf -o storage/models/nemotron/nemotron-3.5-asr-streaming-0.6b.q8_0.gguf
echo 'a5c435f294eea8f88ce68dd27b8c3bfea7f777cb2fbba04fcd30eaa555f429ae  storage/models/nemotron/nemotron-3.5-asr-streaming-0.6b.q8_0.gguf' | shasum -a 256 -c -
storage/bin/nemo-speech-metal/bin/nemo-speech --version
```

La extracción elimina el directorio envolvente de la release y conserva el nombre
`nemo-speech-metal`, como en este checkout. No uses archivos cuyo checksum falle.
Runtime y pesos permanecen en `storage/`, excluidos de Git. El runtime externo no
añade NeMo, PyTorch ni CUDA al entorno Python. `aiohttp` es dependencia directa del
adaptador; basta `uv sync` para el cliente. Phonon y Whisper vienen en el grupo
`voice` del `pyproject.toml`.

Con los archivos indicados arriba, `console_v2`, la consola y el worker inician
el servidor Metal automáticamente al preparar voz y lo detienen al cerrar la
sesión, incluso si falla la preparación. Usan el host y puerto de `base_url` y
los binarios/pesos fijados en `storage/`. El arranque espera hasta
`timeout_seconds` (30 s por omisión). No inicies otro servidor en ese puerto.
En modo texto no se inicia hasta preparar voz. Pocket TTS también pertenece al
ciclo de vida de los recursos de voz de LiveKit.

Solo para diagnóstico manual fuera de Eurus, desde la raíz del proyecto:

```bash
storage/bin/nemo-speech-metal/bin/nemo-speech serve \
  --asr-model storage/models/nemotron/nemotron-3.5-asr-streaming-0.6b.q8_0.gguf \
  --backend metal --host 127.0.0.1 --port 8080 --no-ui \
  --asr.endpointing.enable=false
```

Eurus comprueba `/ready` y `/v1/models` antes de preparar voz. Si falla, comprueba
que el proceso sigue abierto, usa el puerto correcto y sirve un ASR streaming.
No se siguen redirecciones ni proxies del entorno; no se envía audio fuera del
equipo. Una desconexión o timeout termina el stream sin reenvío automático ni
fallback oculto a Whisper. Vuelve a preparar voz tras recuperar el servidor.
La cancelación cierra el socket sin confirmar el turno. Al cerrar Eurus se
liberan sus conexiones y se detiene el proceso que inició la sesión. El cliente
STT usado directamente fuera de LiveKit conserva la opción de servidor externo.
Se admiten bloques mono/estéreo de hasta un segundo y hasta cinco segundos de
audio pendiente; superar el límite falla explícitamente para evitar acumular RAM.

En otra terminal selecciona en `eurus/config/config.yaml`:

```yaml
pipeline:
  stt_provider: nemotron
  nemotron:
    base_url: http://127.0.0.1:8080
    language: es-ES
    timeout_seconds: 30
```

Conserva el resto del bloque pipeline, incluido el TTS y el LLM. Ejecuta
`uv run --no-sync eurus console_v2 --mode pipeline` o el worker habitual. Iniciar
en texto no necesita servidor; al preparar voz se verifica su disponibilidad.
Para volver a Whisper, usa `stt_provider: mlx_whisper` o quita la clave y reinicia
la sesión. LiveKit detiene su servidor al cerrar. No es necesario borrar ni descargar pesos.

Para evaluar otros pesos compatibles, cambia `--asr-model` al iniciar el servidor
y ajusta `language` al idioma del modelo. El cliente consulta su identificador y
rechaza modelos que no anuncian streaming. Otras cuantizaciones o el Nemotron
inglés requieren repetir la evaluación; los modelos offline usan otro contrato.

## Evaluación reproducible

`scripts/benchmark_nemotron.py` genera 20 frases sintéticas con Phonon, incluyendo
nombres, números y pausas. No graba al usuario ni abre dispositivos. Reproduce el
mismo PCM en tiempo real por la sesión LiveKit, con los proveedores y VAD del YAML;
el agente de evaluación pide al LLM configurado responder únicamente «Entendido.».
Estas llamadas usan el acceso y consumo habitual del LLM. Los resultados y WAV
van a `/private/tmp/eurus-stt-benchmark`, fuera del repositorio.

```bash
uv run --no-sync python scripts/benchmark_nemotron.py prepare
uv run --no-sync python scripts/benchmark_nemotron.py nemotron
# Detener el servidor libera su memoria antes de medir Whisper.
uv run --no-sync python scripts/benchmark_nemotron.py whisper
```

Cada proveedor recibe un turno de calentamiento excluido y tres repeticiones de
las 20 frases. `--limit 1 --repetitions 1` permite una comprobación breve. Las
medidas de STT parten del último sample del habla (cola de silencio recortada),
antes de la espera VAD. Audio significa primer PCM no silencioso entregado al
sink, no incluye latencia del altavoz físico. LLM/red siguen aportando variación.
RTF se mide aparte enviando el audio sin pausarlo por tiempo real y dividiendo el
tiempo hasta el final por la duración del clip; Phonon sigue cargado. WER ignora
mayúsculas y puntuación, conserva acentos y representaciones de números. La RSS
conjunta suma Python y el servidor Metal; no incluye necesariamente toda memoria
GPU, y no equivale al máximo simultáneo ni al tamaño del GGUF.

Versiones de la evaluación: LiveKit Agents 1.8.11, ptts 0.6.0,
faster-whisper 1.2.1, aiohttp 3.14.5, NumPy 2.5.4. El LLM configurado fue
`gpt-6.1-sol` con OAuth. Se mantiene una sesión por proveedor, con su historial
creciendo durante las repeticiones; la red, caché e inferencia del LLM no son
deterministas. Los WAV se generaron una vez y se reutilizaron sin cambios.

## Resultados en este M1 de 8 GB

Evaluación del 7 de noviembre de 2026: 60 mediciones por proveedor, después de un
turno de calentamiento. Primero Nemotron Metal, después Whisper CPU; el servidor
Metal se detuvo antes de evaluar Whisper. No se ejecutaron pruebas pesadas durante
las series medidas. Una prueba MCP breve terminó durante la preparación y el
calentamiento inicial. No se atribuye causalidad a diferencias pequeñas de
latencia de LLM/red.

| Medida | Nemotron 3.5 Q8 Metal | Whisper small int8 CPU |
| --- | ---: | ---: |
| Fin del habla → final STT, p50 | 0.659 s | 1.622 s |
| Fin del habla → final STT, p95 | 1.426 s | 1.882 s |
| Fin del habla → primer audio generado, p50 | 3.890 s | 4.664 s |
| Fin del habla → primer audio generado, p95 | 5.266 s | 6.279 s |
| Inicio del clip → primer parcial, p50 / p95 | 0.956 / 1.118 s | No disponible |
| RTF de inferencia, p50 / p95 | 0.459 / 0.528 | 0.412 / 0.646 |
| RTF máximo observado | 0.723 | 0.869 |
| WER del conjunto sintético | 29.17% | 13.89% |
| Mayor RSS conjunta muestreada (sin toda la GPU) | 505 MiB | 993 MiB |
| Preparación de voz en Eurus con caché existente | 1.436 s | 3.046 s |

La preparación de Nemotron mide conexión/verificación y carga de Phonon con el
servidor ASR ya listo; no equivale a cargar sus pesos. Las dos columnas de carga
no son comparables como arranque completo. Tampoco debe concluirse menor RAM total
a partir de la RSS: Metal usa memoria unificada que este muestreo no contabiliza
completamente. `memory_pressure -Q` mostró memoria libre alrededor de 32–36% en
las comprobaciones Nemotron y 43–46% en Whisper; la última lectura fue 32% y 45%,
respectivamente. Es un indicador del equipo completo, no un pico aislado del modelo.

Un proceso servidor Metal nuevo tardó **19.474 s** desde lanzarlo hasta responder
`/ready`, con pesos ya descargados y caché de disco existente, incluyendo su
calentamiento por omisión. Se midió aparte y se cerró después. No es el tiempo de
la primera descarga/compilación ni una espera que se repita por turno.

**Conclusión:** en estas muestras, Nemotron ahorra 0.963 s de mediana en el STT y
0.774 s hasta el primer audio generado. Ambos procesan más rápido que tiempo real.
Sin embargo, Nemotron empeora WER en 15.28 puntos porcentuales, por encima del
límite propuesto de dos puntos. No supera el criterio para recomendar activarlo
por defecto. Después se activó Q8 expresamente para una prueba manual.
No se reemplaza el modelo por otro en silencio.

La voz sintética puede introducir errores propios y no representa todas las
voces/acento del usuario. Una comprobación directa adicional con el cliente STT,
sin sesión conversacional, también reprodujo errores en tres clips; no se ha
atribuido la causa exclusivamente al checkpoint, cuantización o runtime. Probar
voz real, otras cuantizaciones o locale es-US requiere una evaluación separada.
No se evaluaron calidad percibida, interrupciones acústicas ni latencia física del
altavoz. Esta comparación no certifica ausencia de cortes audibles en hardware.

### Contexto derecho (14 de noviembre de 2026)

Mismas 20 frases sintéticas, solo STT (sin LLM), audio en tiempo real con 0.45 s de
silencio final y commit: R=1 WER 29.86%, R=6 27.78%, R=-1 29.86%; commit → final
≈0.1–0.2 s en los tres. Ampliar el lookahead no corrige los errores: la mayoría son
palabras inglesas en frases españolas («Choir organiza», «the king's dólares»,
«whenever said to»), no pérdida de contexto. Con `language: es-US`: R=1 33.33%, R=6 28.47%, con
transcripciones casi idénticas a es-ES; el locale no corrige esos errores. `config.yaml` usa es-ES y R=6.

Word boosting (`speech_contexts` en `session.update`) no tiene efecto con este
modelo en v0.3.0: con Acme, Eurus, Ana, TaskHub y Billify, boost 0/5/10 y
`asr.decoder.boosting_tree_alpha` 1 y 4, el servidor confirma la sesión pero las
transcripciones son idénticas («Uris», «Forgendy», «Baymer», «my turno»). Aun así, Eurus
envía los términos de `eurus/memory/VOCABULARY.md` (los mismos que MLX Whisper pone en su
prompt, con el mismo tope) como `speech_contexts` al abrir cada stream, con
`pipeline.nemotron.hotword_boost` (10 por omisión; 0 no envía nada). Así, una versión del
servidor que los aplique, o la voz real, los aprovechan sin cambios en Eurus.

Comprobación del 14 de noviembre de 2026 (20 frases del benchmark y 6 frases sintéticas con
el vocabulario). El servidor **sí aplica el idioma de la sesión**: `session.updated` lo
confirma, y es-ES da un WER del 34,0 % frente al 55,6 % de en-US. `nemo-speech transcribe -l`
se comporta igual (38,9 % frente a 61,8 %; en archivo pierde a veces el inicio de la frase).
Las hotwords (`speech_contexts` en el servidor y `--speech-context` con boost 10 en la CLI)
se aceptan, pero dejan la transcripción idéntica: 0 de 12 palabras del vocabulario en los dos
modos. La distancia con el WER de la ficha del modelo (~4 % en FLEURS) apunta al audio
sintético de Phonon, que el modelo oye en parte como inglés; falta medir con voz real.

## Verificación de integración

- 49 pruebas nuevas de configuración, protocolo, ciclo de vida y sesión LiveKit
  pasan sin modelos ni credenciales de servicios.
- El arranque compartido de consola/worker se verificó con el servidor real:
  inicio en texto sin STT, preparación de voz, cierre y servidor ausente antes
  de capturar audio. No se abrieron dispositivos ni se conectó una sala LiveKit.
- `uv run ruff check .` y comprobación de formato de los archivos modificados pasan.
- La suite completa dio 355 aprobadas y cuatro fallos: tres expectativas previas
  desactualizadas (`test_runtime_config_uses_openai_realtime`,
  `test_environment_template_contains_required_keys` y
  `test_interactive_configuration_preserves_other_settings`) y un timeout de MCP
  stdio que pasó al repetirlo aislado. No se alteran pruebas ajenas al cambio.
