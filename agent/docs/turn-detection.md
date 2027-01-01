# Fin de turno con modelo local

Decide cuándo has terminado de hablar escuchando cómo suena la frase, no solo
cuánto silencio hay. Por defecto usa Smart Turn v3.2 (`turn_detection: smart_turn`,
`adapters/audio/smart_turn.py`), un modelo de audio local que se descarga la primera
vez; `model` usa `turn-detector-v1-mini`, que viene dentro de `livekit-agents`.
Ambos miran el audio y no el texto, así que valen con cualquier STT.

## Cómo decide

1. El VAD (Silero) detecta el fin de voz tras `vad.min_silence_duration` (0.45 s).
2. El modelo estima la probabilidad `p` de que el turno haya terminado (línea
   `Smart Turn | p=…` del registro).
3. Si `p` llega a `turn_threshold` (0.6), el turno se confirma tras
   `endpointing.min_delay`. Si no, espera hasta `endpointing.max_delay` (2 s) y, si
   vuelves a hablar en ese margen, la continuación pertenece al mismo turno. Los dos
   tiempos se cuentan desde el fin real de la voz.

Medido del 22 al 30 de diciembre de 2026 (2044 turnos): del fin de voz al turno
cerrado pasan 763 ms de mediana (p90 1158 ms), y solo un 18 % de las predicciones
queda por debajo de 0.5. Subir `max_delay` de 1.2 a 2 s y el umbral de 0.5 a 0.6
solo alarga la espera de los turnos que suenan a media frase; los demás responden
igual de pronto. `agent/scripts/baseline.py` da las cifras para comparar.

Con `endpointing.mode: dynamic` la espera se adapta a tus pausas recientes dentro
de ese rango; `fixed` usa `min_delay` sin adaptación.

## Configuración

En `eurus/config/config.yaml`, dentro de `pipeline` (y en Ajustes → Turnos):

```yaml
turn_detection: smart_turn # o model, o vad
turn_threshold: 0.6 # solo Smart Turn
endpointing:
  mode: dynamic # o fixed
  min_delay: 0.2
  max_delay: 2.0
```

`turn_detection: vad` usa solo el fin de voz más el `min_delay` fijo, sin modelo.
La versión del detector de LiveKit está fijada a `v1-mini`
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
