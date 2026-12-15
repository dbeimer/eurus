# STT en streaming con WhisperLiveKit

`pipeline.stt_provider: whisperlivekit` transcribe mientras hablas con un servidor local de
[WhisperLiveKit](https://github.com/QuentinFuxa/WhisperLiveKit) (política SimulStreaming).
Usa el mismo backend y el mismo modelo que el STT por omisión: MLX Whisper `small`, con los
pesos ya descargados en `storage/models/whisper-mlx`. Es opcional; `mlx_whisper` sigue siendo
el proveedor por omisión. El VAD y el detector de fin de turno de LiveKit siguen decidiendo
cuándo terminas de hablar.

## Levantar el servidor en la Mac

Se instala fuera de Eurus, como herramienta aparte (no es dependencia del proyecto):

```bash
uv tool install whisperlivekit --with mlx-whisper   # probado con 0.2.28
```

Desde `eurus-agent/`, con los pesos de Whisper que ya usa Eurus y sin descargar nada:

```bash
HF_HUB_CACHE=$PWD/storage/models/whisper-mlx HF_HUB_OFFLINE=1 \
  wlk serve --host 127.0.0.1 --port 8000 \
    --backend mlx-whisper --backend-policy simulstreaming --model small --lan es \
    --pcm-input -l WARNING
```

- `--pcm-input` es obligatorio: Eurus envía PCM de 16 kHz mono, no WebM.
- `-l WARNING`: con el nivel por omisión el servidor escribe trazas de numba y se vuelve
  decenas de veces más lento (31 s para el primer parcial en la prueba).
- La primera vez que lo arranques sin `HF_HUB_OFFLINE` también baja el decodificador de
  PyTorch: SimulStreaming con `mlx-whisper` usa el codificador MLX y un decodificador PyTorch.
- Comprueba que está listo: `curl 127.0.0.1:8000/health` → `"ready": true`.

El modelo y el backend se fijan al arrancar el servidor; no se eligen por conexión. Al
preparar la voz, Eurus lee `/v1/models` y se niega a seguir si el servidor no sirve el
`backend/model` de la configuración.

## Activarlo

En `eurus/config/config.yaml` (o en Ajustes → Reconocimiento):

```yaml
pipeline:
  stt_provider: whisperlivekit
  whisperlivekit:
    base_url: http://127.0.0.1:8000
    language: es
    model: small          # debe coincidir con --model del servidor
    backend: mlx-whisper  # debe coincidir con --backend
    prompt: Conversación en español con Eurus, un asistente de voz.
```

`prompt` y los términos de `eurus/memory/VOCABULARY.md` viajan en cada conexión como
`context`, el mismo sesgo que el `initial_prompt` de `mlx_whisper`. Reinicia Eurus después de
cambiar el proveedor. Para volver: `stt_provider: mlx_whisper`.

## Cómo funciona

El adaptador (`eurus/adapters/audio/whisperlivekit.py`) usa el WebSocket nativo `/asr`. Cada
mensaje del servidor trae todo lo transcrito hasta ahora (`lines` confirmadas más el
`buffer_transcription` provisional) y se publica como texto parcial. El servidor no tiene
forma de cerrar una frase sin cerrar la sesión: cuando LiveKit da el turno por terminado, el
adaptador envía un frame vacío, espera `ready_to_stop` y ese texto es el final. La siguiente
frase abre otra conexión. No se usa `/v1/listen` (compatible con Deepgram) porque parte las
palabras en trozos sin el espaciado para unirlas («factur» + «ate.»).

## Medidas (2026-12-11)

Mismo audio enviado en tiempo real a trozos de 100 ms con 0,3 s de silencio final, en esta Mac.
«Final» es el tiempo entre el fin de habla (el flush de LiveKit) y el texto final; en
`mlx_whisper` es la transcripción por lotes de la frase.

| audio | WhisperLiveKit: 1.er parcial | WhisperLiveKit: final | mlx_whisper small: final |
|---|---|---|---|
| 2,1 s | 1,4–2,5 s | 1,3–1,9 s | 0,56–0,61 s |
| 3,0 s | 1,4–2,8 s | 1,5–2,6 s | 0,59–0,64 s |
| 10 s | 1,4–2,3 s | 2,2–3,8 s | 0,87–1,26 s |
| 44 s | 1,7 s | 17,0 s | 17,4 s |

Con `small`, el streaming de WhisperLiveKit va por detrás del tiempo real: el texto final
llega **más tarde** que con Whisper por lotes en frases normales y solo empata en dictados
largos. Lo que aporta es el texto parcial mientras hablas. Además, al vaciar el silencio final
inventa a veces una cola («www.», «(Suscríbete»), que el lote no añade. `--confidence-validation`
no lo mejoró. Para medirlo en uso real, compara `stt_ms` en las líneas `Turn latency` del log
con un proveedor y con el otro (README, «Latencia por turno»).
