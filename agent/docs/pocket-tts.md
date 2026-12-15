# Pocket TTS local con Rust

`pocket_tts` recibe texto incremental y entrega PCM16 little-endian mono a 24 kHz
mediante un proceso Rust persistente por sesión. Se usa el binario oficial 3.3.0
de la release v4.0.1, perfil español de 6 capas, voz `lola`, int8 y cuatro hilos.
Python no carga PyTorch ni MLX. No necesita un extra Python nuevo: HTTP asíncrono
reutiliza `aiohttp`, ya instalado por LiveKit. `pyproject.toml` y `uv.lock` no cambian.

El usuario eligió continuar con Rust después de comparar los motores en el M1.
Los resultados aislados están en
[el informe de evaluación](../openspec/changes/add-pocket-tts-adapter/evaluation/results.md).
La escucha española de CPU está aprobada; la calidad de las salidas Rust sigue
pendiente de confirmación y no se extrapola entre motores. El perfil inglés no
se pudo medir por falta de espacio. Esta selección permite implementar el
adaptador, pero aún no es una recomendación validada bajo carga de Whisper/VAD.

## Instalar y preparar

Desde la raíz del proyecto, en macOS ARM64 con Python 3.12:

```sh
uv sync
mkdir -p storage/bin
curl -fL https://github.com/kyutai-labs/pocket-tts/releases/download/v4.0.1/pocket-tts-3.3.0-aarch64-apple-darwin.tar.gz -o /tmp/eurus-pocket-rust.tar.gz
echo 'ee9ca6c7c000ee72c5846e3a8ba01d08f56636d94a614d2259c3f12b8fd69afa  /tmp/eurus-pocket-rust.tar.gz' | shasum -a 256 -c -
tar -xzf /tmp/eurus-pocket-rust.tar.gz -C /tmp
cp /tmp/pocket-tts-3.3.0-aarch64-apple-darwin/pocket-tts storage/bin/pocket-tts
chmod +x storage/bin/pocket-tts
storage/bin/pocket-tts --version
HF_HOME="$PWD/storage/models/pocket-tts" storage/bin/pocket-tts generate --language spanish --voice lola --quantize --text 'Hola. Esta es una prueba de preparación.' --output-path /tmp/pocket-preparacion.wav
```

Comprueba el checksum antes de instalar. La última orden prepara pesos, tokenizer
y estado de voz en la caché; ese WAV es solo una prueba de instalación, no el
transporte usado por Eurus. Las descargas requieren espacio libre suficiente.
Si hay restricciones de acceso, revisa los términos del modelo y autoriza el
acceso tú mismo; el adaptador no acepta términos ni cambia de proveedor.
Errores de binario, pesos, acceso, espacio o warmup se comunican antes del micrófono.

Las rutas relativas se resuelven desde el proyecto, independientemente del
directorio de ejecución. Puedes apuntar `binary_path` y `cache_dir` a una
instalación y caché existentes, sin duplicarlas. No uses `/tmp` como instalación
permanente: el sistema puede borrar sus archivos.

## Configurar y activar

En `eurus/config/config.yaml`, conserva los otros bloques y selecciona explícitamente:

```yaml
pipeline:
  tts_provider: pocket_tts
  pocket_tts:
    binary_path: storage/bin/pocket-tts
    cache_dir: storage/models/pocket-tts
    language: es
    model: spanish
    voice: lola
    quantize: true
    cpu_threads: 4
    segment_chars: 80
    segment_timeout_ms: 100
```

El YAML principal activa Pocket TTS; el bloque ElevenLabs se conserva comentado.
Para inglés explícito usa `language: en`, `model: english`, `voice: alba`; prepara
ese perfil con la orden anterior cambiando idioma y voz. Se carga solo el perfil
configurado. No hay detección ni cambio automático de idioma: texto inglés o mixto
con el modelo español no garantiza pronunciación correcta. Inglés está sin validar
en este equipo; no se ha medido por falta de espacio. `spanish_24l` es compatible
con la configuración española, pero no se comparó porque no se informó un fallo
de calidad de 6 capas.

Inicia `uv run --no-sync eurus console_v2 --mode pipeline`. Texto no carga el
binario, pesos ni voz. Tab prepara voz antes del micrófono y reutiliza el mismo
proceso en activaciones siguientes, sin reemplazar la sesión ni su conversación.
Un fallo de preparación permite seguir en texto y reintentar.
Las credenciales del LLM conservan sus reglas; Pocket TTS no exige claves TTS
de OpenAI o ElevenLabs. Revertir consiste en restaurar el `tts_provider` anterior.

## Contrato de streaming

- `synthesize(text)` también entrega PCM antes de terminar la generación; divide
  textos grandes en unidades acotadas. No espera un WAV completo por unidad.
- `stream()` admite `push_text`, `flush` y `end_input`. Emite por puntuación,
  tamaño (16–120 caracteres, 80 en la configuración activa) o espera (1–1000 ms,
  100 ms activos; sin las claves se usan 120 y 150).
  `flush` drena texto pendiente; `end_input` drena una sola vez. Espacios y Unicode
  se conservan en orden y una entrada vacía no solicita síntesis.
- LiveKit 1.8 mantiene un segmento lógico por stream. Las unidades internas
  se publican dentro de él: hacer flush y después enviar texto no pierde ese texto.
- El emisor SDK y su tee de métricas se regulan mediante créditos del consumidor:
  como máximo cuatro chunks de 80 ms pendientes en el emisor. HTTP tiene su
  propio búfer acotado y el servidor Rust tiene un canal interno de 64 chunks.
  No se acumula la respuesta de audio completa en Python.
- El texto pendiente admite hasta 4096 caracteres. Como `push_text` del SDK es
  síncrono, desbordarlo produce `BufferError`, cierra la entrada y cancela el
  turno; no descarta texto silenciosamente ni deja al consumidor esperando.
  La transcripción y las métricas de texto conservan la contabilidad del SDK.
- Cerrar un stream cancela su HTTP activo y deja de publicar sus frames, incluso
  con el búfer lleno. Cada respuesta tiene una conexión/estado de voz separados y
  el acceso al modelo está serializado. No se reintenta audio parcial.
- Rust puede terminar el paso nativo actual antes de advertir la desconexión.
  Su salida cancelada se descarta; una respuesta posterior nunca lee el cuerpo
  HTTP de la anterior. Cerrar el proveedor cancela streams y espera al proceso;
  si no termina tras SIGINT, se fuerza su cierre. El cierre es idempotente.
- El transporte solo acepta el encabezado PCM16 mono/24 kHz del binario fijado.
  Rechaza formato float, sample rate inesperado y muestras cortadas a mitad.
  NaN/inf no existen en PCM16: el binario convierte/clampa los floats nativos
  antes de enviarlos; el adaptador no recibe tensores ni floats sin validar.
- El escritor nativo Rust añade 200 ms de silencio al terminar cada unidad.
  Las pausas y la prosodia necesitan escucha con la segmentación real; las cifras
  aisladas no prueban continuidad de reproducción dentro del pipeline.

Ejemplo directo que recibe audio antes de cerrar la entrada:

```python
from eurus.adapters.audio.pocket_tts import PocketTTS

speech = PocketTTS()
await speech.load()
try:
    async with speech.stream() as stream:
        stream.push_text("Hola mundo. ")
        first = await anext(stream)  # first.frame ya contiene PCM, entrada aún abierta
        stream.push_text("Esta es la continuación.")
        stream.end_input()
        async for event in stream:
            pass  # entregar event.frame al consumidor de audio, como first.frame
finally:
    await speech.aclose()
```

Con caché preparada, la síntesis puede funcionar sin red. La comprobación local
usó `HF_HUB_OFFLINE=1` y un `HF_ENDPOINT` de loopback inaccesible; solo el HTTP
interno permanece disponible. Esto no sustituye la validación manual final del
pipeline completo sin conexión. El adaptador respeta la caché de Hugging Face y
no modifica variables globales de PyTorch ni abre dispositivos de audio.
