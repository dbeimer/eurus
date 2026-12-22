# Phonon con mlx-audio

El proveedor `mlx_audio` usa el mismo modelo que `phonon` (`gradium/phonon-40m-es` por
defecto), pero lo corre [mlx-audio](https://github.com/Blaizzy/mlx-audio) en la GPU del Mac con
MLX, como servidor aparte con API tipo OpenAI. Eurus le habla con el plugin `openai.TTS` de
LiveKit apuntando a ese servidor. Es experimental: sirve para compararlo con `phonon` (ptts en
CPU, dentro del agente) antes de decidir.

## Streaming

El plugin de OpenAI no pide streaming, así que el servidor esperaría la frase completa. El
adaptador (`eurus/adapters/audio/mlx_audio.py`) añade `stream: true` y `streaming_interval` a
cada pedido a `/v1/audio/speech`: el PCM llega en fragmentos de `streaming_interval` segundos
mientras se genera la frase. Como `openai.TTS` no es un TTS de streaming de texto, AgentSession
lo envuelve en su StreamAdapter, que corta el texto del LLM por frases; el streaming de audio
ocurre dentro de cada frase. Con `stream: false` vuelve al comportamiento del plugin sin tocar.

## Instalar y arrancar el servidor

Requiere Apple Silicon y mlx-audio 0.6.13 o posterior (Phonon 40M llegó ese día):

```bash
uv tool install "mlx-audio[server]>=0.6.13"
mlx_audio.server --port 8000
```

Los pesos son los mismos repos gated de Gradium (CC BY-NC 4.0): necesitas haber aceptado las
condiciones en Hugging Face y estar autenticado (`uvx --from huggingface-hub hf auth login`).
El servidor carga el modelo con el primer pedido; Eurus manda uno corto al activar la voz para
que el primer turno no espere la descarga.

Prueba rápida sin Eurus:

```bash
curl -s localhost:8000/v1/audio/speech -H 'Content-Type: application/json' \
  -d '{"model":"gradium/phonon-40m-es","input":"Hola, soy Eurus.","voice":"default","response_format":"pcm","stream":true,"streaming_interval":0.16}' \
  -o /dev/null -w 'primer byte %{time_starttransfer}s, total %{time_total}s\n'
```

## Activar

En `eurus/config/config.yaml`, dentro de `pipeline`:

```yaml
tts_provider: mlx_audio
mlx_audio:
  base_url: http://localhost:8000/v1
  model: gradium/phonon-40m-es
  voice: default # o storage/models/phonon-voices/halsey.safetensors
  stream: true
  streaming_interval: 0.16 # 0.04-2.0 s
```

Una ruta relativa a un `.safetensors` se resuelve desde la raíz de Eurus y se manda absoluta: el
servidor la lee del disco, así que tiene que correr en el mismo Mac. mlx-audio lee la clave
`speaker_wavs` que exporta Gradium, igual que ptts. No necesita `EURUS_OPENAI_API_KEY`.

## Comparar con `phonon`

```bash
uv run --group mlx-tts python scripts/benchmark_tts.py --runs 3
```

Compara tres variantes: `phonon` (ptts en CPU), `phonon_mlx` (tu PhononTTS con
`runtime: mlx`, ver docs/phonon-tts.md) y `mlx_audio` (este proveedor). Mide los motores con streaming, en dos modos: la frase entera de una vez, y palabras que
llegan como de un LLM (`--rate`, 25 por segundo por defecto) pasando por el mismo camino que
usa la sesión. Escribe `storage/tts-bench/results/compare.md` y un WAV por frase y motor en
`storage/tts-bench/audio/` para comparar cómo suenan.

## Diferencias que conviene medir

- Tiempo al primer audio y total, con el servidor ya caliente.
- Memoria: ptts vive dentro del agente; mlx-audio es otro proceso.
- Interrupción: al cortar LiveKit cierra la conexión y mlx-audio deja de generar.
- Calidad con tus voces propias.
- mlx-audio cambia rápido: fija la versión que te funcione.
