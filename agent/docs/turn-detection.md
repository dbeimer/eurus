# Fin de turno con modelo local

Decide cuándo has terminado de hablar escuchando cómo suena la frase, no solo
cuánto silencio hay. Usa `turn-detector-v1-mini`, un modelo de audio que viene
dentro de `livekit-agents` (`livekit.local_inference`): sin descarga, sin red y
sin dependencias nuevas. Funciona con cualquier STT, incluido Whisper por lotes,
porque mira el audio y no el texto.

## Cómo decide

1. El VAD (Silero) detecta el fin de voz tras `vad.min_silence_duration`.
2. El modelo estima la probabilidad de que el turno haya terminado.
3. Si supera el umbral para español (0.35, calibrado por LiveKit), el turno se
   confirma tras `endpointing.min_delay`. Si no, espera hasta `endpointing.max_delay`
   y, si vuelves a hablar en ese margen, la continuación pertenece al mismo turno.

```
fin de voz --> modelo: ¿terminó?  --si--> espera min_delay (0.2 s) --> commit
                      \--no--> espera hasta max_delay (2.5 s) o hasta que sigas
```

Con `endpointing.mode: dynamic` la espera se adapta a tus pausas recientes dentro
de ese rango; `fixed` usa `min_delay` sin adaptación.

## Configuración

En `eurus/config/config.yaml`, dentro de `pipeline`:

```yaml
turn_detection: model # o vad
endpointing:
  mode: dynamic # o fixed
  min_delay: 0.2
  max_delay: 2.5
```

`turn_detection: vad` recupera el comportamiento anterior: fin de voz más el
`min_delay` fijo, sin modelo. La versión del detector está fijada a `v1-mini`
en el código para que una variable `LIVEKIT_INFERENCE_URL` no active el modelo
en la nube sin avisar.

## Memoria y latencia

Construir el detector cuesta 0 s y ~130 MB de RSS; la inferencia sube hasta unos
250 MB. En un M1 de 8 GB convive con MLX Whisper (~1 GB) y Phonon. La línea
`Turn latency` del log añade `eot_ms`, el tiempo que tardó el modelo en decidir;
con `turn_detection: vad` aparece como `-`.

## Caché antigua

`~/.cache/huggingface/hub/models--livekit--turn-detector` (847 MB) pertenece al
plugin `livekit-plugins-turn-detector`, que este proyecto no instala. Este SDK no
lo lee; puedes borrar ese directorio sin afectar a Eurus.

## Límites

- La interrupción adaptativa (distinguir un "ajá" de una interrupción real) solo
  existe en LiveKit Cloud; aquí la interrupción sigue siendo por VAD y, mientras
  Eurus habla, el micrófono permanece cerrado salvo que pulses `m`.
- El umbral por idioma no se expone en YAML; si el modelo corta frases con
  entonación descendente, usa `turn_detection: vad` y repórtalo.
