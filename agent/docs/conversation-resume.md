# Reanudar la conversación

Cada conexión abre una sala nueva y un agente con el contexto vacío. Para que un reinicio
del cliente (por ejemplo "Eurus, reinicia la app") no pierda el hilo, Eurus guarda la
conversación activa en disco y la retoma solo cuando el cliente lo pide.

## Cómo funciona

- **Guardado**: `eurus/application/transcript.py` escribe `storage/conversation.json` (lista
  de pares `[rol, texto]`) tras cada mensaje de usuario o asistente, incluidos los turnos
  del puente. Escritura atómica; un fallo se registra y no interrumpe nada.
- **Vaciado**: `resetContext`, una conversación nueva y cualquier arranque sin la marca
  `resume` dejan el archivo vacío. Un arranque normal siempre es una conversación nueva.
- **Reanudación**: si los metadatos de la sala traen `{"resume": true}`, el worker carga los
  últimos `conversation.resume_limit` mensajes en el `chat_ctx` del agente y en el estado
  visible, emite `SESSION_RETRIEVED` y saluda retomando ("seguimos donde estábamos") en vez
  de presentarse. En Realtime se comprueba que el servidor aceptó los mensajes; si no, se
  registra y se sigue.
- **Quién pide `resume`**: el cliente de escritorio, en la primera conexión de **todo
  arranque** (también en frío, no solo tras `app.restart`, `Cmd+Shift+R` o IPC), para que el
  contexto del modelo coincida con la transcripción que el cliente restaura. Consume la marca
  al emitir el primer token; la segunda conexión del mismo arranque no la lleva. El
  auto-reinicio sigue usando `--resume`, que además enciende el micro solo (conecta la voz). El saludo de retoma va en el idioma de los mensajes restaurados.

## Contexto por conversación

Aparte de la transcripción, cada conversación deja dos archivos: `storage/conversations/<id>.md`,
pequeño, con lo mínimo para retomarla, y `<id>.jsonl`, con todos sus mensajes (`{role, text, at}`;
`role: summary` marca una compactación). Con el `.jsonl` el historial vuelve a una conversación
completa ([conversations.md](conversations.md)). El id es la hora de inicio
(`YYYYMMDD-HHMMSS`, con `-2`, `-3`… si coincide el segundo), y `storage/conversations/last`
guarda el de la última conversación escrita. Código: `eurus/application/context_files.py`
(archivos) y `eurus/adapters/livekit/conversation_context.py` (eventos, resumen y oferta).

```text
# Conversación 20261118-093012

## Título
revisa el informe anual y dime si la tabla 3 está bien

## Resumen
Se revisó el informe anual y se pidió a Claude que corrigiera la tabla 3 en `informes`;
quedó confirmada la corrección, falta enviarlo. El panel de `informes · claude` estaba abierto.

## Eventos
09:31 ventana abierta: «Informe anual.pdf» (pdf, content-3)
09:35 tarea a informes · claude: corrige la tabla 3 del informe
09:41 informes · claude terminó: Tabla 3 corregida.
```

- **Nace con su primer evento, mensaje del usuario o resumen**: una conversación sin nada no deja archivo. Al
  crear uno se actualiza `last` y los más antiguos por encima de `context_keep` pasan a `archive/`,
  fuera del historial; `memory_search` los sigue encontrando ([memory.md](memory.md)).
- **Título**: la primera frase del usuario, recortada; es lo único literal que se guarda. No crea
  el archivo por sí sola, y la respuesta a una oferta de retomar no cuenta.
- **Eventos sin modelo**: un suscriptor del bus escribe una línea `HH:MM tipo: detalle` por
  evento. Sirven de evidencia para el resumen, no son una lista cerrada de lo que importa:
  - `WINDOWS`: cada ventana abierta o cerrada, con título, tipo e id;
  - `CODE_AGENT_OUTBOX` en `sent`: la tarea enviada a una sesión de agente (su propósito);
  - `CODE_AGENT_TURN_DONE` en `received`: cómo terminó la sesión (su último estado);
  - `TOOL_CALLED`: lectura en voz alta e imagen vista, con su ruta;
  - `SESSION_RETRIEVED`: la reanudación por el cliente.

  Un cierre añade su línea y no borra la de apertura: la referencia y el propósito siguen
  como historia.
- **Resumen al compactar**: `/compact` (`conversationCompact`) pide a una llamada aparte al
  modelo el resumen, que sustituye a los mensajes en su contexto. Un reinicio ya no resume: la
  conversación queda entera en el `.jsonl`. El resumen se escribe con los últimos `context_window` mensajes y
  las líneas de eventos. El criterio es el contexto mínimo cuya pérdida obligaría a repetir
  explicaciones, decisiones o búsquedas, sin categorías fijas, separando lo confirmado de lo
  pendiente. Las sesiones y ventanas se describen como estaban, nunca como abiertas ahora.
  Un resumen nuevo sustituye al anterior. Tiempo límite de 45 s; un fallo deja la
  conversación como estaba. Sin mensajes del usuario no hay llamada.
- **Tamaño**: al pasar de `context_max_bytes` se borran las líneas de eventos más antiguas;
  el resumen se conserva y, si solo él se pasa, se recorta por el final.

## Ofrecer retomar al arrancar

Sin la marca `resume`, el worker (`_opening`) mira `last`:

- **Sin archivo**: saludo normal.
- **Con archivo**: en vez del saludo, Eurus pregunta en una frase si quiere retomar lo último,
  diciendo cuándo fue (hoy por la mañana, ayer o la fecha), aunque sea de hace un rato. No
  dice de qué iba, no lo resume y no carga nada. Mientras la oferta está abierta existe la
  herramienta `resume_last_conversation`, y las líneas de eventos esperan en memoria.
- **El usuario acepta**: el modelo llama a la herramienta, que carga la conversación completa
  (sus mensajes desde la última compactación) y sigue escribiendo en ese mismo archivo con el
  mismo id. Si son más de 20 mensajes, se compactan al terminar la respuesta. Las antiguas sin
  `.jsonl` entran como su resumen. No reabre ventanas ni sesiones.
- **Rechaza o cambia de tema**: si su respuesta no lleva a la herramienta, la oferta se cierra
  en el turno siguiente; la conversación nueva escribe en otro archivo y no se vuelve a
  ofrecer. Un reinicio también cierra la oferta.

Con `resume: true` manda la reanudación del cliente: no hay oferta, y los eventos siguen en el
archivo de `last`. Como el cliente la envía en todo arranque (escenario «Arranque en frío» de
`restore-desktop-state`), la oferta solo suena cuando la transcripción está vacía, es decir,
tras una conversación nueva; una marca sin transcripción se trata como arranque normal.

## Volver a la misma sala

Una app que se reinicia por dentro, o que pierde la red, puede volver a la llamada sin que Eurus
cargue de nuevo:

- publica el atributo `eurus.rejoin` = `1` al entrar; si sale sin borrarlo, la sesión sigue
  abierta y los avisos esperan a que vuelva;
- vuelve con un token para la misma sala y la misma identidad; no hay saludo ni reanudación;
- al colgar lo borra antes de salir, y la sesión se cierra como siempre;
- si la sesión se cierra (por colgar o por un fallo del modelo), Eurus sale de la sala, y la app
  que vuelva sin encontrarlo pide una sala nueva;
- si nadie vuelve, LiveKit cierra la sala vacía a los 2 minutos (`departure_timeout` del token) y
  la sesión termina.

## Recuperación automática

El escritorio distingue colgar de perder la sala, y solo en el segundo caso vuelve solo
(`desktop/src/hooks/useRejoin.ts`), con el micrófono como estaba:

- **Se cae la red**: pide volver a la misma sala; si su agente ya no está, abre una nueva con
  `resume: true`. Con un servidor remoto fuera de alcance espera a que responda, sin gastar intentos.
- **Se va el agente** (muere, falla el modelo o nunca entra): 3 s de margen si ya había atendido, 30 s
  si no; después, sala nueva con `resume: true`.
- **Muere el servidor local o el agente que lanzó la app**: lo nota por `launcher:log` y
  `launcher::ensure` los levanta antes de volver.
- **Intentos**: 0, 3 y 15 s; se recuperan tras 1 minuto conectado. Agotados, la app avisa y queda
  «Sin conexión». Si el servidor vuelve después, se conecta sola.
- **Colgar o «Detener» en Ajustes** no se recupera.

LiveKit no reparte una sala a un worker que declara más de 0,7 de carga, y no lo reintenta. Eurus
atiende a una sola persona, así que declara siempre carga 0 (`eurus/cli.py`) y la CPU ocupada en otra
cosa no lo deja fuera de la llamada.

## Configuración

```yaml
conversation:
  transcript: storage/conversation.json
  resume_limit: 400 # mensajes que entran al volver a una conversación
  context_dir: storage/conversations
  context_max_bytes: 8192 # mínimo 512
  context_keep: 30 # en el historial; 0 desactiva los archivos y la oferta
  context_window: 20
```

El archivo contiene lo que se dijo en la conversación: está en `.gitignore` y no debe
compartirse. Las sesiones de los agentes de código no pasan por aquí; Claude Code las guarda
y se recuperan con `acp_load_session`.
