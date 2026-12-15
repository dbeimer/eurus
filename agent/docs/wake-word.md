# Palabra de activación

Con el cliente conectado, Eurus empieza **dormido**: oye y transcribe todo, pero solo atiende
cuando lo llamas por su nombre, «Eurus». Despierto conversa como siempre; vuelve a dormirse cuando se lo
pides o tras un rato sin hablarle.

Solo aplica a la sala (`uv run eurus dev` / `connect`) con `voice.mode: pipeline`. El modo
realtime responde al audio directamente y no tiene dónde filtrar los turnos; la consola local
todavía no muestra el estado, así que no lo usa.

## Cómo funciona

- El audio sigue llegando entero al VAD y a Whisper, también dormido. Con modelo acústico, una
  copia va al detector (`eurus/adapters/audio/wakeword.py`, openWakeWord en ONNX) por una cola
  que descarta tramas viejas si se llena: el detector nunca retrasa el STT.
- Decide la transcripción. Dormido, un turno que contiene el nombre en cualquier posición pasa
  por un clasificador ligero (`eurus/adapters/wake_address.py`: una llamada al
  mismo proveedor y modelo que el cerebro de voz, `pipeline.llm_provider` y `pipeline.llm_model`,
  ~1 s, respuesta SI/NO; con `acp` o sin credenciales decide solo la regla) que distingue si le hablas
  («oye, ¿qué opinas tú, Eurus?») o solo lo mencionas («Eurus es muy lento», «le pregunté a
  Eurus…»). Si le hablas, Eurus despierta y ese turno es el primero. Los turnos sin el nombre se
  descartan sin llamar a nada, y despierto no se usa.
- Dormido no sale nada hacia la API salvo las frases con el nombre. LiveKit empieza a generar la
  respuesta en cuanto llega cada transcripción (generación preventiva); dormido, eso solo ocurre
  si la frase contiene el nombre (`gate_preemptive_generation` en
  `eurus/adapters/livekit/session.py`). Así la respuesta se prepara mientras decide el
  clasificador, y el resto de la charla de la habitación no sale de tu Mac. Despierto funciona
  como siempre.
- Sin `EURUS_ANTHROPIC_API_KEY`, o si la llamada falla o tarda más de 2 s, decide una regla: el nombre
  entre las tres primeras palabras o como última palabra. La comparación del nombre es la del
  puente (`bridge.name`, `bridge.aliases`, `bridge.fuzzy_threshold`): si Whisper escribe el
  nombre de otra forma (p. ej. «euros»), añádela a `bridge.aliases`.
- Con modelo acústico (opcional, ver «Modelo acústico»), además hace falta que el detector haya
  oído la palabra en los 3 s anteriores: filtra las veces que Whisper transcribe mal algo que
  no era «Eurus». Sin modelo basta el texto.
- Dormido, los turnos se descartan antes del modelo y del puente con un agente de código: no
  entran en el historial y el cliente no los muestra.
- Si solo dices «Eurus», el prompt le indica al modelo que responda con una frase breve y espere.
- Despierto, el modelo puede callar con `stay_silent` cuando hablas con otra persona; ese turno
  no reinicia el temporizador.
- Se duerme con la herramienta `sleep` («duérmete», «hasta luego, Eurus»), tras terminar de
  sonar su respuesta, o tras `sleep_after_seconds` sin turnos, contados desde tu último turno o
  la última vez que habló Eurus. Nunca se duerme mientras piensa o habla.
- Voz proactiva: los avisos de fin de tarea de un agente de código se dicen sin despertar. Un
  permiso hablado abre, al terminar de sonar, `reply_window_seconds` en los que respondes sin
  decir el nombre; si no contestas, vuelve a dormirse.
- Una conversación nueva no cambia el estado de escucha.

La lógica de estados vive en `eurus/application/wake.py` (`WakeState`, sin dependencias) y se
prueba con reloj falso en `tests/application/test_wake.py`.

## Cliente

- El agente publica el atributo de participante `eurus.listening`: `asleep`, `awake` u `off`
  (`enabled: false` o modo realtime).
- Por cada turno del usuario publica `eurus.turn` = `<n>:heard` o `<n>:dropped` (dormido sin
  llamarlo, o dictado). El orbe oculta del transcript los segmentos de voz descartados.
- RPC `setAwake` con `{"awake": bool}`; responde `{"ok": bool, "awake": bool}`, `ok: false`
  si el estado es `off`. Despertar a mano equivale a oír el nombre sin orden, pero Eurus no
  habla.
- El orbe del escritorio atenúa el cubo y muestra «Dormido»; un clic en el centro del cubo
  despierta o duerme. Silenciar el micrófono corta también la detección.
- Eurus no saluda al abrir la app (empieza dormido); con `enabled: false` saluda como siempre.

## Instalación

Sin instalar nada funciona por texto. El modelo acústico necesita openWakeWord, opcional como
los demás modelos locales:

```bash
uv pip install --python .venv/bin/python -r requirements-wakeword.txt
```

`uv sync` lo desinstala; vuelve a ejecutar la línea de arriba después.

La primera carga descarga los modelos base (melspectrogram, embedding y VAD, ~5 MB) a
`storage/models/wakeword/`. El modelo de la palabra se lee de `model_path`, por defecto
`storage/models/wakeword/eurus.onnx`; `storage/` no se versiona.

## Configuración

En `eurus/config/config.yaml`, bajo `pipeline.wake_word`:

| Clave | Por defecto | Qué hace |
| --- | --- | --- |
| `enabled` | `true` | `false`: sin estado de reposo; Eurus funciona como antes. |
| `model_path` | `storage/models/wakeword/eurus.onnx` | Modelo acústico ONNX, opcional, relativo a la raíz del proyecto. |
| `threshold` | `0.5` | Confianza mínima del detector acústico (0–1). Súbelo si despierta solo; bájalo si hay que repetir. |
| `sleep_after_seconds` | `120` | Silencio antes de volver a dormir. |
| `reply_window_seconds` | `15` | Tiempo para contestar a una pregunta proactiva sin decir el nombre. |

Las puntuaciones a partir de la mitad del umbral salen en el log con nivel `DEBUG`
(`Wake word | score=…`), para calibrar `threshold`.

## Sin modelo acústico

Es el modo por defecto mientras no exista `model_path`: el log lo dice en nivel `INFO`
(`despierta por texto`) y todo lo demás funciona igual (reposo, `sleep`, `stay_silent`,
control del cubo). Si el modelo existe pero no carga, o falta openWakeWord, el log avisa y
también sigue por texto. El modo voz nunca se bloquea.

## Modelo acústico

Opcional (tarea 6.1 de `add-wake-word-detection`). Los modelos preentrenados de openWakeWord
están en inglés y no se pueden renombrar; uno propio se entrena en Colab con voces sintéticas
en inglés escritas «a la española» y, mejor, con grabaciones tuyas. Procedimiento completo en
[wake-word-training.md](wake-word-training.md). Aquí se anotarán los parámetros usados y las
puntuaciones medidas (≥ 18 de 20 pronunciaciones reales, ≤ 1 falso positivo en 10 min de
conversación ajena).

Para probar el circuito acústico sirve uno preentrenado, por ejemplo `hey_jarvis_v0.1.onnx`
(`openwakeword.utils.download_models(["hey_jarvis"], ...)`) en `model_path`, con `jarvis` en
`bridge.aliases`: la transcripción tiene que contener el nombre.

## Latencias

Pendiente (tarea 2.3): `stt_ms` y `eou_ms` de la línea `Turn latency` con el detector activo
frente a `enabled: false`. Medido aparte: el detector gasta ~1,8 ms por bloque de 80 ms y corre
en un hilo, fuera del camino del turno.

## Prueba manual

Pendiente (tarea 5.3).

## ¿Habla el dueño? (huella de voz)

Con `pipeline.speaker.enabled`, la huella es independiente del STT: la sesión bifurca el mismo audio de entrada, una copia va al reconocedor (cualquiera: Whisper, macOS, ElevenLabs…) y otra a `SpeakerMeter` (`eurus/adapters/audio/speaker.py`, CAM++ de 3D-Speaker con sherpa-onnx en CPU, 20 a 70 ms por ventana). Mientras el VAD de la sesión dice que hablas, puntúa ventanas de 1,5 s en un hilo aparte (más el resto de la frase si llega a 0,5 s, con 0,5 s de audio previo) y lleva una media del turno ponderada por duración. Al cerrarse el turno el agente solo lee esa media, sin latencia añadida. Interrumpir a Eurus o una falsa interrupción la reinicia; una media sin ventanas en los últimos 5 s se ignora (turno que nunca se cerró). El log muestra `Hablante | turno | parecido=0.xx dueño|otro` y, en DEBUG, cada ventana.

- `filter: false` (por defecto) solo registra el parecido: sirve para calibrar `threshold` con tu voz real.
- `filter: true` descarta los turnos de otras voces: ni el modelo, ni el puente al agente de código, ni el dictado los reciben. Un turno sin audio medido (texto, frase muy corta) pasa.
- Solo en el worker de LiveKit; la consola local no compara voces.
- Enrolar: `uv run python -m eurus.adapters.audio.speaker enroll 40` graba 40 s de tu voz y guarda la huella en `storage/models/speaker/voiceprint.npy` (descarga el modelo si falta). Sin modelo o sin huella no se compara nada.
