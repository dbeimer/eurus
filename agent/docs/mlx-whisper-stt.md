# Whisper en Metal con MLX

Proveedor STT por lotes para el pipeline LiveKit de Eurus en Apple Silicon.
Usa los mismos pesos Whisper que faster-whisper, pero la inferencia corre en la
GPU mediante MLX. Misma calidad y mismo contrato (transcribe cuando el VAD cierra
el turno, sin parciales); la diferencia es el tiempo de transcripción.

Solo funciona en macOS con Apple Silicon: `mlx` no existe en Linux ni Windows.

## Instalar

Desde la raíz de Eurus, después de `uv sync`:

```bash
uv sync   # grupo voice del pyproject.toml
.venv/bin/python -c "import mlx_whisper"
```

`mlx-whisper` instala también `torch` (rueda CPU, no se usa para inferir),
`numba` y `tiktoken`: unos 0.5 GB extra en `.venv`.

## Activar

En `eurus/config/config.yaml`, dentro de `pipeline`:

```yaml
stt_provider: mlx_whisper
mlx_whisper:
  model: small # tiny, base, small, medium, large-v3, large-v3-turbo
  download_root: storage/models/whisper-mlx # Relativa a la raíz del repositorio.
  language: es # Código corto o auto.
  prompt: Conversación en español con Eurus, un asistente de voz.
```

`prompt` (opcional, hasta 500 caracteres) es el contexto base del `initial_prompt` de
Whisper. En cada frase se le añade «Nombres que usamos: …» con las entradas de
`eurus/memory/VOCABULARY.md` (las 60 más recientes). Ese archivo es memoria personal
(no versionado) y Eurus lo mantiene con la tool `memory` (`target: vocabulary`) cuando
el usuario corrige un nombre mal reconocido; los cambios aplican desde la siguiente
frase, sin reiniciar. Así se orienta la ortografía de nombres propios. Con voz sintética y `small`, cinco
frases con Acme, Eurus, Ana, TaskHub y Billify pasaron de «URUS», «4GND»,
«Baymer», «factor 8» a escribir bien los cinco nombres. Una frase prácticamente
idéntica al prompt («Acme usa TaskHub y Billify») devolvió texto vacío: es un
fallo conocido de Whisper cuando el audio repite su contexto. Una lista de palabras
sueltas no vacía nada, pero empeora las palabras comunes. El formato actual (frase
base + «Nombres que usamos: …») escribió bien los cinco nombres y no vació ninguna.

La primera preparación de voz descarga `mlx-community/whisper-<model>-mlx`
(`small`: 459 MB) en `download_root`; las siguientes sesiones cargan desde ahí
sin red. En la carga se transcribe medio segundo de silencio para pagar la
compilación Metal antes de abrir el micrófono.

Luego `uv run eurus console`. Si empieza en texto, preparar voz con Tab.

## Medidas en este M1 de 8 GB

Con el modelo ya descargado, 6 s de audio a 16 kHz:

| | faster-whisper small int8 CPU | MLX whisper small |
| --- | ---: | ---: |
| Transcribir 6 s de audio | ~2.5 s (`stt_ms` 270–2700 por turno) | 0.36 s |
| RSS del proceso tras cargar | ~1 GB | ~1 GB (966 MB pico en la prueba) |
| Carga con caché existente | ~3 s | descarga 71 s la primera vez; después segundos |

Prueba manual del 7 de noviembre de 2026 con micrófono, frases de 5–6 s en
español, VAD 0.45 s y endpointing por defecto (`Turn latency` en el log):

| Medida por turno | faster-whisper CPU (sesión previa) | MLX whisper small |
| --- | ---: | ---: |
| `stt_ms` (final STT tras fin de voz) | 270–2700 | 795–980 |
| `eou_ms` (confirmación del turno) | 480–2700 | 804–988 |
| `ttft_ms` (primer token del LLM) | 2000–2900 | 2100–3500 |
| `ttfb_ms` (primer audio Phonon) | 13–80 | 16–92 |

Con voz real la decodificación cuesta más que con silencio (0.36 s): unos 0.8–1 s
por frase larga, de 2 a 3 veces menos que en CPU. `eou_ms` sigue igual a `stt_ms`
porque el turno espera la transcripción final; el STT sigue siendo el tramo que
manda en el fin de turno, y el LLM el mayor del total.

La transcripción escala con la duración de lo que dices: en CPU era ~0.4x del
audio; en Metal queda muy por debajo del tiempo real. El resto del turno (espera
VAD, primer token del LLM, primer audio de Phonon) no cambia; comprobarlo en la
línea `Turn latency` del log (`stt_ms`).

## Errores y reversión

- "grupo voice" en el mensaje: falta el runtime; correr `uv sync` y repetir.
- "no se pudo descargar o cargar el modelo": comprobar red, espacio en disco y
  `download_root`. Los mensajes no incluyen URLs, tokens ni rutas.
- Modelo distinto: cambiar `model`; se descarga el nuevo repositorio al preparar voz.
- Alternativas: `stt_provider: macos_stt` o `elevenlabs`. faster-whisper (CPU) se quitó: tardaba
  2-8 s por frase y encolaba turnos. Los pesos MLX
  pueden borrarse eliminando `storage/models/whisper-mlx/`.

Límites: sin streaming ni parciales, un modelo cargado
por proceso hasta cerrar Eurus, y memoria unificada compartida con Phonon.
