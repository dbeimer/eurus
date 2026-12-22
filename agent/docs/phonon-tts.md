# Phonon 40M local

El proveedor `phonon` usa `ptts==0.6.0`, el binding Python del motor Rust oficial,
con CPU y q8. No necesita servidor ni PyTorch. El checkpoint se selecciona
explícitamente: `model: spanish` selecciona `gradium/phonon-40m-es` (solo español).
Si se omite `model`, se conserva `gradium/phonon-40m-multilingual`; no se usa el modelo inglés de
31M que `ptts` carga por defecto.

## Instalar

Desde la raíz del repositorio:

```bash
uv sync
.venv/bin/python -c 'import ptts; print(ptts.__version__)'
```

`ptts`, Whisper y el resto del pipeline de voz están en el grupo `voice` del
`pyproject.toml`, que es grupo por defecto: `uv sync` y `uv run` los instalan y ya no
los eliminan.

Se comprobó instalación e importación de `ptts 0.6.0` con CPython 3.12.7 ARM64 en
macOS. No se descargaron pesos ni se ejecutó inferencia para esa comprobación.
Las wheels oficiales evitan compilar Rust; si no existe wheel para tu plataforma,
la instalación desde fuente requiere su toolchain.

## Acceso y preparación

Acepta personalmente las condiciones del
[modelo oficial en Hugging Face](https://huggingface.co/gradium/phonon-40m-multilingual).
Para el modelo español, acepta las condiciones de
[`gradium/phonon-40m-es`](https://huggingface.co/gradium/phonon-40m-es).
Los pesos figuran bajo **CC BY-NC 4.0**, separada de la licencia del runtime.
Eurus no acepta términos, distribuye pesos ni guarda tokens en su configuración.

Autentícate con la herramienta oficial, que solicita el token de forma interactiva:

```bash
uvx --from huggingface-hub hf auth login
```

También puedes usar `HF_TOKEN` en el entorno o en tu `.env` local. No lo incluyas
en YAML, comandos compartidos ni registros. Los requisitos del LLM no cambian:
un LLM OpenAI con API sigue necesitando `EURUS_OPENAI_API_KEY`.

Para preparar el checkpoint y consultar las voces incluidas, sin generar audio:

```bash
.venv/bin/python - <<'PY'
import ptts

engine = ptts.TTS(
    "hf://gradium/phonon-40m-multilingual", lang="es", device="cpu", quant="q8"
)
print("Idiomas:", engine.languages)
print("Voces incluidas:", engine.voices)
print("Frecuencia:", engine.sample_rate)
PY
```

Ese comando puede descargar pesos gated y usa la caché oficial de Hugging Face.
Si elegiste `.env`, el script de preparación debe recibir el token en el entorno
o usar la autenticación guardada: no carga `.env` automáticamente.

Para conservar una copia local completa y evitar consultas al Hub al arrancar:

```bash
uvx --from huggingface-hub hf download gradium/phonon-40m-multilingual \
  --local-dir storage/models/phonon
```

La descarga completa puede incluir formatos adicionales a q8. Conserva los
archivos del checkpoint, tokenizer, decoder y voces; no copies solo el GGUF.
No se necesita la herramienta `hf` durante la síntesis desde esa copia local.

## Activar

En `eurus/config/config.yaml`, dentro de `pipeline`, cambia el proveedor y añade:

```yaml
tts_provider: phonon
phonon:
  model: spanish
  language: es
  # voice: default  # Usa solamente un nombre que aparezca en engine.voices.
  # model_path: storage/models/phonon  # Actívalo para usar tu copia local offline.
  segment_chars: 80        # 16-120; sin la clave se usan 120.
  segment_timeout_ms: 100  # 1-1000; sin la clave se usan 150.
```

Si omites `model_path`, se usa el repositorio oficial y su caché. Si lo indicas,
la ruta se resuelve desde la raíz de Eurus, independientemente del directorio
de trabajo. Proporciona una copia del modelo seleccionado; el adaptador comprueba
24 kHz y los idiomas declarados (solo `es` para `spanish`, cinco para `multilingual`),
pero no autentica los pesos locales. `spanish` requiere `language: es`.

Idiomas admitidos: `en`, `fr`, `de`, `es`, `pt`. `language` controla la normalización
de números y símbolos de la sesión. No hay detección automática de idioma ni
garantía de calidad al mezclar idiomas.

Sin `voice`, `ptts` elige la voz predeterminada del checkpoint. No se fija un nombre
ni se afirma que esa voz sea la mejor para español. Una voz explícita debe estar
incluida en el checkpoint; el adaptador rechaza nombres ausentes y no consulta
el catálogo remoto de voces.

Con `voice_path` se añade una voz clonada (un `.safetensors` con el tensor
`speaker_wavs` que exporta Gradium) bajo el nombre dado en `voice`. Las voces
disponibles viven en `storage/models/phonon-voices/` (fuera de git): `halsey`, la
activa, y `jarvis`, la alternativa; para cambiar de voz basta con apuntar `voice` y
`voice_path` al otro archivo, como muestra el comentario en `config.yaml`.

Reinicia la sesión después de cambiar configuración. Iniciar en interacción de
texto no importa `ptts` ni carga modelos; al activar voz se prepara el motor antes
de abrir el micrófono, conservando conversación y streaming. El motor se reutiliza
al alternar texto y voz dentro de la sesión. Realtime usa su propio audio.

## Motor mlx (GPU, experimental)

`runtime: mlx` cambia ptts por [mlx-audio](https://github.com/Blaizzy/mlx-audio) usado como
librería, dentro del mismo proceso: el mismo checkpoint y las mismas voces, pero en la GPU del Mac
con MLX. Todo lo demás de este documento (segmentación, cola acotada, cancelación, voz de
lectura) sigue igual, porque `eurus/adapters/audio/phonon_mlx.py` imita la interfaz de ptts.

```bash
uv sync --group mlx-tts   # mlx-audio >= 0.6.13; trae transformers, por eso no es grupo por defecto
```

```yaml
phonon:
  model: spanish        # obligatorio: mlx-audio no elige idioma
  language: es
  runtime: mlx
  streaming_interval: 0.08  # segundos de audio por fragmento (0.04-2.0)
```

Para comparar los motores: `uv run --group mlx-tts python scripts/benchmark_tts.py`
(ver docs/mlx-audio-tts.md). Que la GPU sea más rápida no está medido: con un modelo de 40M el
costo de lanzar trabajo a la GPU puede comerse la ventaja.

## Streaming e interrupciones

El texto se segmenta por puntuación, tamaño máximo de `segment_chars` (80 en la
configuración activa, 120 si se omite) o espera de `segment_timeout_ms` (100 ms
activos, 150 si se omite) desde el primer fragmento pendiente. Valores menores
adelantan el primer audio a costa de más llamadas al motor; si los cortes entre
segmentos suenan antinaturales, súbelos en YAML. `flush` y cierre drenan el resto.
El límite de texto pendiente es 4096 caracteres: excederlo produce un error
explícito. Los fragmentos nativos se convierten conforme llegan a PCM16 mono a
24 kHz, sin esperar la onda completa.

Los búferes nativos de `ptts`, la cola del adaptador y la publicación hacia LiveKit
están acotados. El motor se usa de forma serial. Al cancelar se deja de publicar
audio, se solicita al productor terminar y se cierra el contexto nativo desde su
hilo. La siguiente respuesta espera ese cierre; no hereda el audio anterior.
El cierre nativo puede esperar el chunk actualmente en cálculo: no se promete
una latencia de interrupción hasta medirla en hardware real.

## Errores y vuelta al proveedor anterior

- Paquete ausente: corre `uv sync` (instala el grupo `voice`).
- Preparación fallida: comprueba condiciones aceptadas, autenticación, espacio,
  acceso a red/caché, checkpoint y voz incluida. Se ocultan detalles nativos que
  podrían contener tokens o URLs sensibles.
- Síntesis fallida o timeout: la respuesta falla sin repetir audio parcial ni
  cambiar a TTS de nube. Comprueba que la copia local esté completa.
- Un fallo al activar voz desde texto conserva texto utilizable y permite reintentar.

La configuración actual selecciona Phonon 40M español con la voz `default`.
La primera carga puede descargar sus propios pesos q8; la caché multilingüe no los sustituye.
Para rollback, restaura
tu `tts_provider` anterior, conserva sus opciones y reinicia
la sesión.

## Evaluación a tu cargo

La creación se verifica con pruebas automatizadas y runtime simulado. La calidad,
velocidad, uso de memoria, interrupción con micrófono y funcionamiento real sin red
quedan para que los evalúes tú. No se publican benchmarks ni resultados de escucha.
Puedes arrancar con el ejemplo anterior y alternar texto/voz desde la consola.

Si registras resultados, incluye equipo, versión `ptts`, revisión descargada,
idioma y voz. Las cifras publicadas para otros dispositivos no son mediciones de tu M1.

Referencias: [API Python oficial](https://github.com/gradium-ai/xn-ptts/blob/main/ptts-pyo3/README.md)
y [modelo](https://huggingface.co/gradium/phonon-40m-multilingual).

## Verificación de creación

- `uv run --no-sync pytest`: **307 aprobadas, 3 fallos** en la suite completa.
  Los fallos corresponden a expectativas anteriores de configuración: sección Realtime `llm` activa y lista exacta de claves en `.env.example` sin ElevenLabs.
  Esas condiciones ya no se cumplían antes de añadir Phonon; no se cambió esa configuración
  para satisfacer las pruebas.
- Pasaron todas las pruebas de Phonon y sesiones diferidas.
- `uv run --no-sync ruff check .`: correcto.
- `openspec validate add-phonon-tts-adapter --strict`: correcto.

Se utilizó `--no-sync` para conservar las dependencias opcionales instaladas.
Estas comprobaciones no evalúan el modelo real ni sustituyen tu prueba de voz.
