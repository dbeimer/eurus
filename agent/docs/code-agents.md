# Agentes de código por voz

Las sesiones de agentes de código (ACP) son del **host ACP** (`python -m eurus.code_agents.host`), no de
ningún cliente: lanza el agente, guarda el estado de cada sesión, retiene permisos y escrituras
y restaura las sesiones si se reinicia. Eurus es cliente del host ACP por su socket
(`eurus/code_agents`): sus tools `acp_*` y su voz funcionan hable el usuario desde donde hable,
también en la consola. Los clientes con pantalla (paneles del escritorio, ventanas del iPhone)
solo las muestran. Contrato del host ACP y del relé para el iPhone: [acp.md](acp.md).

El contexto `code` lo declaran las propias tools (`agent/contexts.py`) y su señal de estado
`acp_sessions` es el número de sesiones abiertas en el host ACP (cada lista que lee Eurus la
actualiza).

Para enseñar una sesión en la pantalla del usuario, cada cliente ofrece en su manifiesto
`acp.show {session}` (`client_acp_show`, RPC `showAcp`): aparece donde habla el usuario.

## Tools de Eurus

Son nativas (`tools/acp_tool.py`) y llaman al host ACP con las operaciones de
`code_agents/ops.py`, que conservan los nombres y las respuestas que daba el escritorio
(`success`/`error` más `ok`/`code`). La segunda columna es la operación:

| Tool | Operación | Argumentos |
|---|---|---|
| `acp_send` | `sendToAcp` | `message` (obligatorio), `session`, `waitForResponse`, `attachments`, `files`, `replaces` (`id` de un mensaje en cola que se corrige), `interrupt` (`interrupt: true` detiene el turno en curso y entrega la cola, ver «Cola de entradas»). Dos modos, ver tabla siguiente. `attachments: true` (fuerza el modo evento) pasa los adjuntos del último mensaje escrito y `files` las rutas que Eurus nombre; los dos van como referencias (`resource_link` con la ruta), nunca el contenido: el agente lee lo que necesite. Las imágenes pegadas, sin archivo, se guardan en `~/.eurus/tmp/attachments` (un día) para tener ruta |
| `acp_session` | `listAcpSessions`, `cancelAcp`, `endAcp`, `getAcpOptions` | `action` (`list`, `cancel`, `end`, `options`) y `session` opcional (obligatorio en `end`). `list` devuelve los paneles abiertos con su estado, ver «Estado de los paneles», y `queued` por sesión; `cancel` detiene el turno, retiene la cola y devuelve en `queued` cuántos mensajes esperan; `options`, modelo, esfuerzo, agente y modo (valores disponibles y actual) y los perfiles configurados |
| `acp_outbox` | — (solo Eurus) | `action` (`list`, `remove`, `edit`), `session`, `id`, `text`. Gestiona la cola de entradas, ver «Cola de entradas» |
| `acp_create_session` | `createAcpSession` | `cwd`, `message`, `profile` (nombre del perfil: claude, Hermes...), `isolate` (por defecto `true`, ver «Worktree por sesión»). Devuelve `session`, `turnId`, `cwd` efectivo, `isolated` y `branch` si se aisló; con `task`, la única sesión de esa tarea ([tasks.md](tasks.md)); si el `model` pedido no está, `modelError` y `modelInUse`; si falla el worktree, `worktree_failed` con `detail` |
| `acp_set_option` | `setAcpOption` | `configId` (`model`, `effort`, `agent`, `mode`), `value`, `session` opcional. Aplica en caliente a la sesión |
| `acp_list_history` | `listAcpHistory` | `cwd` y `session` opcionales. Sesiones guardadas del agente (`session/list`): `{"success", "sessions": [{"sessionId", "cwd", "title", "updatedAt"}]}` |
| `acp_load_session` | `loadAcpSession` | `sessionId` obligatorio, `cwd` opcional. Restaura la sesión (`session/load`) en un panel libre con ese `cwd` o en uno nuevo: `{"success", "session", "cwd"}` |
| `acp_read_last_turns` | `readAcpLastTurns` | `sessionId` y `cwd` opcionales (al menos uno), `count` (1 a 5, por defecto 2) y `profile` opcional. Últimas respuestas de una sesión guardada sin abrirla: `{"success", "sessionId", "cwd", "title", "updatedAt", "turns": [{"text", "at"}]}`, de la más reciente a la más antigua |

`acp.list_sessions` sigue devolviendo solo paneles abiertos; las sesiones guardadas hay que
cargarlas con `acp.load_session` antes de enviarles nada. El cliente no persiste la lista: la
da el agente en cada consulta.

### Estado de los paneles

Cada entrada de `acp.list_sessions` (la misma lista que alimenta el cajón «Elementos
abiertos») trae, además de `session`, `cwd`, `profileName`, `connected`, `isActive` y `busy`:

| Campo | Valor |
|---|---|
| `state` | `needs_permission` (permiso pendiente), `working` (turno en curso), `error` (falló el último turno o el proceso del agente), `idle`. Se evalúan en ese orden |
| `plan` | `{"done", "total"}` del último plan del agente, o `null` |
| `stopReason` | motivo de fin del último turno (`end_turn`, `cancelled`...), o `null` |

El cajón ordena los paneles por atención (`needs_permission`, `error`, `working`, `idle`) y se
refresca con el evento `panels:changed`. Ante «¿quién me necesita?», Eurus nombra primero los
paneles en `needs_permission`, por proyecto y agente, sin ids.

En el panel, el plan del agente queda fijo sobre el transcript («Plan n/m · entrada en curso»),
la cabecera muestra el modo (config option `mode`) y el porcentaje de contexto usado (de
`usage_update`), y las tool calls seguidas de lectura, búsqueda, ejecución, web o pensamiento se
agrupan en una línea desplegable. Ediciones, subagentes y fallos quedan como filas propias.

### Errores de reanudación

Comunes a `listAcpHistory` y `loadAcpSession`. Eurus no los interpreta: viajan al modelo en la
respuesta de la tool.

| `error` | Cuándo |
|---|---|
| `no_agent` | ningún panel conectado para consultar al agente |
| `unsupported` | el agente no declara `sessionCapabilities.list` o `loadSession` |
| `session_not_found` | `sessionId` ausente en `session/list` (solo si se omitió `cwd`) |
| `cwd_mismatch` | el panel destino tiene otro `cwd` (defensivo; el flujo normal lo evita) |
| `worktree_missing` | la sesión era aislada y su worktree no se pudo recrear (sin rama ni commit base) |
| `load_failed` | `session/load` o la creación del panel fallaron; trae `detail` |

### Últimas respuestas de una sesión guardada

`acp.read_last_turns` lee el transcript que el agente guarda en disco, sin panel ni proceso (hoy
solo el de Claude Code; otro perfil responde `unsupported`). Con `sessionId` lee esa sesión; solo
con `cwd` toma la modificada más recientemente en la carpeta, incluidos los worktrees del
registro `worktrees`. Un turno con varias llamadas a tools y un texto final cuenta como una
respuesta. Para elegir por título, el modelo pasa antes por `acp_list_history`; si no hay
agente (`no_agent`), ofrece la más reciente de la carpeta. Eurus pasa cada `turns[i].text` por
`offload` (1200), así que el historial solo ve un preview por respuesta y el resto queda en
`recall`. No reemplaza a `acp.load_session`: seguir trabajando en la sesión sigue pasando por ella.

| `error` | Cuándo |
|---|---|
| `unsupported` | el perfil no tiene lector de transcript |
| `not_found` | ningún transcript para ese `cwd` o `sessionId` |
| `cwd_required` | ni `sessionId` ni `cwd` |
| `read_failed` | el archivo no se pudo leer; trae `detail` |

### Worktree por sesión

Una sesión creada sobre un directorio dentro de un repo git trabaja en su propio worktree y
rama, para que varios agentes no se pisen. Quedan fuera los directorios sin git, el panel del
asistente por defecto y las peticiones con `isolate: false`.

| Momento | Qué hace el cliente |
|---|---|
| Crear | `git worktree add -b eurus/<panel> ~/.eurus/worktrees/<repo>-<hash>/<panel> HEAD` antes de lanzar el agente; una subcarpeta del repo se mapea a la misma subcarpeta del worktree. Guarda repo, ruta, rama, commit base, id de sesión del agente y modelo activo (actualizado en cada cambio) en el registro (`worktrees` en `acp-settings.json`) |
| Cerrar el panel o salir | Worktree limpio: `git worktree remove` sin `--force`. Rama sin commits nuevos respecto a la base: `git branch -d`. Con cambios sin confirmar se conserva todo |
| Arrancar | `git worktree prune` por repo del registro. Las entradas de sesiones cerradas se conservan para reanudarlas; solo se descartan las que no tienen worktree, rama ni commit base |
| Reanudar | El `cwd` de la sesión se traduce a su entrada; si falta el worktree se recrea en la misma ruta desde la rama o, sin rama, desde el commit base. Si no se puede: `worktree_missing`. Tras cargar se aplica el modelo guardado |
| Historial | `listAcpHistory` sobre la raíz de un repo incluye las sesiones de sus worktrees, con `branch` |

`listAcpSessions` añade `repo` y `branch` a los paneles aislados, y la etiqueta del modo puente
muestra `<repo> · <rama>`. Los archivos ignorados por git (`.env`, `.venv`, `node_modules`) no
se copian al worktree: el agente debe preparar el proyecto si lo necesita (`uv sync`,
`npm install`). Fusionar las ramas es decisión del usuario.

### Modos de `acp.send`

| Modo | Entrada | Respuesta de la tool | Resultado |
|---|---|---|---|
| Evento (por defecto) | `waitForResponse: false` | inmediata: `{"success": true, "session", "turnId"}` | llega después por el RPC `acpResponse` y se anuncia por voz en un momento seguro |
| Inline | `waitForResponse: true` | hasta 15 s: `{"success": true, "response"}`, o `{"timeout": true, "turnId"}` | en la propia tool; pasados 15 s el turno sigue y su resultado llega como en modo evento (`acpResponse`). Solo para preguntas cortas |

Si el panel destino está procesando un turno, `sendToAcp` responde
`{"success": false, "error": "busy"}` y el cliente no encola. Eurus sí, en la **cola de entradas**.
Los mensajes en modo evento esperan en ella hasta que la sesión queda libre y salen como una sola
orden vigente. Más abajo, «Cola de entradas».

### Cola de entradas

La cola vive en memoria, es un `Mailbox` (`application/mailbox.py`, ver «Buzón común» en
[architecture.md](architecture.md)) y la gestiona `AcpOutbox` (`adapters/livekit/acp_outbox.py`),
origen `acp_outbox`.

- **Encolado.** Cada mensaje lleva un `id` por sesión (`q1`, `q2`…), su texto, su llegada y
  como origen el turno del usuario que lo pidió (`(session, turno)`; un flujo, `(session,
  "flow", run)`). `acp_send` devuelve `{"success": true, "queued": true, "session", "id"}`. Dos
  envíos del mismo turno a la misma sesión son una orden partida en dos llamadas: se unen en un
  solo mensaje que conserva el primer `id`. Cada sesión admite 8 (`OUTBOX_LIMIT`); al superarlo
  se descarta el más antiguo con `reason: "limit"`. `resetContext` vacía la cola y reinicia los
  `id`, salvo los mensajes de un flujo, que siguen a su ejecución.
- **Corrección.** `acp_send` acepta `replaces` con el `id` de un mensaje que espera: el texto
  nuevo (completo, ya con la corrección) ocupa su sitio y se emite `CODE_AGENT_OUTBOX` con
  `stage: "replaced"`. Si ese `id` ya salió, `{"success": false, "error": "already_sent",
  "turnId"}` y no se envía nada; si no existe, `not_found`.
- **Detener y corregir.** `acp_send` con `interrupt: true`, solo o con `replaces`: si la sesión
  está ocupada, el mensaje entra en la cola, se cancela el turno y, al terminar este, sale toda la
  cola en orden, una sola vez. Devuelve lo mismo que al encolar más `interrupting: true`: va de
  camino, aún no se ha enviado. Si el turno acabó antes de cancelarlo, el mensaje ya salió con ese
  fin de turno, no se cancela nada y devuelve `turnId`. Si la cancelación falla, `{"success":
  false, "error": "cancel_failed", "queued": true, "session", "id"}` y el mensaje sigue en cola.
  Con la sesión libre se envía directo. Cualquier fin de turno borra la marca de interrupción, y
  `acp_session` cancel también (gana «para»). No se admite en envíos autónomos ni con
  `waitForResponse`: `interrupt_not_allowed`.
- **Comprobación.** Al quedar libre la sesión, antes de entregar, cada mensaje se comprueba: la
  sesión sigue abierta (último `listAcpSessions`) y, si es de un flujo, la ejecución sigue en
  marcha. Los que no pasan salen como `dropped` con `reason: "check"`; si lo había pedido el
  usuario, se publica un aviso `outbox_dropped` (origen `acp`, `subject` = sesión) que Eurus
  cuenta en una frase. Un turno terminado por cancelación no entrega ni descarta
  la cola, salvo que se cancelara para corregir (`interrupt: true`, o las palabras del usuario
  en puente).
- **Entrega.** Al llegar el `acpResponse` de la sesión, o al enviarle algo estando libre
  («continúa» tras cancelar), sale un solo `sendToAcp`: un mensaje, tal cual; varios, bajo la
  cabecera `QUEUED_HEADER` («Instrucciones acumuladas mientras trabajabas, en orden; si chocan,
  manda la última:») y numerados, con el mensaje nuevo al final. Si vuelve `busy` siguen en la
  cola hasta el siguiente fin de turno. Tras enviarse, `CODE_AGENT_OUTBOX` con `stage: "sent"`.
  Los mensajes de un flujo conservan su `turnId` `flow-…`.
- **Eventos.** `CODE_AGENT_OUTBOX`: `stage` (`queued`, `replaced`, `dropped`, `sent`), `session`,
  `id` (en `sent`, el primero, más `ids`), `text` y, en `dropped`, `reason` (`limit`, `check`,
  `user`, `cleared`). La línea de `replaced` entra en el resumen de contexto.
- **Por voz.** La tool `acp_outbox` (contexto `code`) recibe `action` (`list`, `remove`, `edit`),
  `session`, `id` y `text`. `session` se resuelve como en `acp_session` cancel; sin `id`, `remove` y
  `edit` actúan sobre el último mensaje encolado de la sesión. `list` devuelve por sesión
  `{"session", "label", "queued": [{"id", "text", "age", "flow"}]}`. Errores: `not_found`,
  `already_sent` (con `turnId`), `no_session`, `text_required`, `unknown_action`.
  `acp_session` list añade `queued` (cuántos esperan) a cada sesión.
- **Sesión parada en una pregunta.** Un `acp_send` del turno del usuario a una sesión que
  espera respuesta no se rechaza ni se encola: entra como la respuesta del usuario (`respond`
  con `by: "user"`) y devuelve `{"success": true, "answered": true, "session"}`. Un envío
  autónomo sigue recibiendo `waiting_answer`.
- **Puente.** Los turnos del usuario en puente se encolan igual, pero sin `replaces`: para
  corregir o retirar, el usuario habla a Eurus por su nombre y Eurus usa `acp_outbox`.

### Avisos: origen, fusión, mensaje en curso y formato

Los avisos de cada fuente van al buzón común (ver «Buzón común» en
[architecture.md](architecture.md)) con un `subject` y un `origin` según esta tabla, y la fuente
decide cómo se combinan y qué contradicen (reglas fijas, ningún modelo):

| Fuente | `subject` | `origin` | `kind` | Obsoleto o contradicho por |
|---|---|---|---|---|
| `acp` turno | sesión | (sesión, raíz de la cadena de turnos) | `task`, `task_cancelled` | `task_cancelled` sobre `task` |
| `acp` subagente | sesión | (sesión, `toolCallId`) | `subagent_started`, `subagent_completed` | `subagent_completed` sobre `subagent_started` |
| `acp` permiso | sesión | (sesión, `request_id`) | `permission` | (pregunta: no se combina) |
| `flow` | run | (run,) | `flow_paused`, `flow_finished`, `flow_cancelled` | fin o cancelación sobre pausa |
| `terminal` | terminal | (terminal, `command_id`) | `command_running`, `command_done` | `command_done` sobre `command_running` |
| `tool` (resultado tardío) | `tool` | (`call_id`,) | nombre de la tool | nunca |
| cliente (`notify`) | `subject` o `source` | (`source`, `origin` o `key`) | el del payload | `supersedes: true` |

La raíz de una cadena es el primer turno de una orden: los turnos que arranca la cola de
entradas al terminar el anterior heredan la raíz (`AcpVoice._rooted`), así que comparten
origen y se dicen como un solo aviso. Dos avisos del mismo `origin` que esperan se combinan
(contenido en orden de llegada); si la regla declara obsoleto al anterior, solo queda el nuevo
(`reason: "superseded"`), y si no, el anterior sale como `merged`. Un turno cancelado deja un
aviso `task_cancelled` solo si algo de su cadena sigue esperando o sonando.

**Retención y caducidad.** `mailbox.sources` de `config.yaml` (por fuente y por `kind`):
`acp` 2,0 s (`subagent_started` 3,0 s y caduca a los 20 s), `flow` 2,0 s, `terminal` 1,0 s,
resultados tardíos 1,0 s (cada entrada lo fija). El `hold` cuenta desde la primera llegada y
solapa con la gracia de 1,5 s. El `held` de 120 s de un turno que espera a su seguimiento es
otra cosa y no cambia.

**Comprobación previa** (`Source.check`, antes de hablar): turno de una sesión cerrada, inicio
de subagente que ya terminó (`finished_subagents`), pausa de un flujo que ya no está pausado,
resultado de terminal que Eurus ya leyó, aviso de tareas ya cerradas, y «el código no arrancó» si
después se abrió otra sesión de esa tarea. Descartan con `reason: "check"`.

**Mensaje en curso.** La cola fija `playing` antes de llamar a `deliver`. Un aviso nuevo solo
toca lo que suena si su `origin` coincide con el de algo que suena: si no lo contradice, lo
continúa (`continues`, sin gracia, con la nota de continuar sin repetir; si el usuario habla,
espera como cualquiera); si lo contradice y no hay un paso de tool en marcha (`cuttable`: con
auto-respuesta posible no se corta), Eurus corta su propio audio (`handle.interrupt()`), lo
obsoleto sale como `superseded`, el resto se combina en el nuevo y este sale de inmediato con la
nota de que el estado cambió. El corte propio no cuenta como `moved_on` ni gasta reintentos. Un
aviso de otro origen, o durante una respuesta a un turno del usuario, espera y solo se combina
con lo que espera.

**Foco y formato.** `ProactiveQueue.touch(subject)` lo llaman `acp_send`, `acp_outbox`,
`bridge` al entrar, las tools de flujos y `terminal`. En foco: puente activo hacia el sujeto,
último `touch` dentro de `mailbox.focus_window` (120 s; 0 lo apaga) o único sujeto abierto de su
fuente. `resetContext` olvida foco y presentados. La línea que recibe el modelo:

```
[notification] corregido, los tests pasan                                       ← en foco
[notification] sobre «arregla el login» (eurus-agent · claude): corregido…      ← primera vez
[notification] sobre «arregla el login»: corregido…                             ← ya presentada
```

El tema es lo último que el usuario envió a la sesión (60 caracteres), el título si no hay, el
nombre del flujo y su etapa, el comando de la terminal o el `kind` del cliente. Una sola
instrucción (`NOTICE_INSTRUCTIONS`, `adapters/livekit/proactive.py`) vale para todas las fuentes;
la de los agentes de código (`TURN_DONE_INSTRUCTIONS`) y la de auto-respuesta se construyen
sobre ella. Son cortas: las reglas de cómo contarlos están una sola vez en las instrucciones fijas
(`NOTICES_GUIDANCE`, `agent/guidance.py`). El aviso dicho queda en el historial como índice
([long-results.md](long-results.md)). La lectura literal del puente no cambia.

### Cancelar un turno

`acp.cancel` (RPC `cancelAcp`, `session` opcional) detiene el turno en curso; la sesión
conserva su contexto y se reanuda con `acp_send` («continúa»). Eurus envuelve la tool:
sin `session` usa la puenteada, si no la activa o la única abierta, y no sale del puente. Si
el panel no está `busy` responde `{"success": false, "error": "idle"}` sin llamar al cliente.
La cola se retiene a propósito y la respuesta trae `queued`, cuántos mensajes esperan. Para
detener y corregir, `acp_send` con `interrupt: true` (ver «Cola de entradas»).

En el cliente, toda cancelación (botón del panel, `cancelAcp`, `eurus_cancel_session`) pasa por
`handleSessionsCancel`: cierra en el acto las confirmaciones de permiso de ese panel, las
rechaza ante el agente, invoca `cancelPermissionByVoice` si la pregunta estaba abierta por voz
e ignora decisiones tardías. Hasta el siguiente prompt, los permisos de ese turno se rechazan
sin abrir ventana. El turno termina con `acpResponse` y `stopReason: "cancelled"`.

Cerrar el panel, reinicializarlo o que muera el proceso del agente hace la misma limpieza
(`releasePanelRequests`): los permisos pendientes de ese panel salen de la ventana de
confirmación con respuesta `cancelled` y las ediciones pendientes se rechazan.

## Host ACP → Eurus (eventos)

Eurus se conecta al host ACP como cliente `voice` (`hello {role: "voice"}`). Los eventos del
host ACP entran por los mismos manejadores que antes atendían RPC del escritorio:

| Evento del host ACP | Manejador | Antes (RPC del escritorio) |
|---|---|---|
| `notice` (y después `ack` de su `key`) | `acp_response` | `acpResponse` |
| `request` con `kind: permission` | `request_permission` en rondas; la respuesta va con `respond` | `requestPermissionByVoice` |
| `resolved` | `cancel_permission` | `cancelPermissionByVoice` |
| `tool_call` (subagentes) | `acp_tool_call` | `acpToolCall` |
| `sessions`, `closed` | relee la lista (etiquetas, contexto `code`, buzón de sesiones cerradas) | atributo `eurus.state.acp_sessions` |

Las escrituras de archivo (`request` con `kind: write`) no se preguntan por voz: las resuelven
las pantallas. Formas de cada manejador:

Registrados en `eurus/adapters/livekit/acp_rpc.py`. Los payloads toleran campos extra.

| RPC | Payload | Respuesta | Efecto |
|---|---|---|---|
| `acpResponse` | `{"session", "turnId", "response", "stopReason"}` (`response` puede ser `""`) | `{"ok": true}`, `{"ok": true, "duplicate": true}` o `{"ok": true, "cancelled": true}` | Con `stopReason: "cancelled"` solo emite `CODE_AGENT_TURN_DONE` (`stage: "received"`, `stopReason`): no se anuncia ni entrega el outbox, salvo que se cancelara para corregir (`interrupt: true` o puente). Si no, guarda el aviso en el buzón (texto acotado a 1200 caracteres) y emite `CODE_AGENT_TURN_DONE` con `stage: "received"`. Se habla después, en un momento seguro. Sin `session`/`turnId` se acepta con una clave derivada del texto. |
| `acpToolCall` | libre (`title`, `kind`, `status`, `path`, `locations`...). El panel envía además `kind: subagent_started` (`title` = nombre del subagente) y `kind: subagent_completed` con `report` | `{"ok": true}` | Se guarda como `CODE_AGENT_TOOL` en la actividad. `subagent_started` (una frase) y `subagent_completed` (resumen breve del `report`) entran al mismo buzón que los turnos terminados: se anuncian juntos, en un solo reporte, cuando Eurus vuelve a escuchar. |
| `requestPermissionByVoice` | `{"requestId", "session", "task", "question", "options": [{"id" \| "optionId", "label" \| "name", "kind", "intent"?}], "toolCall": {"title", "kind", "locations", "rawInput"}}`. `session` es el panel que pide; `task`, la última instrucción que recibió su agente, sin el recordatorio interno. `kind` de cada opción: `allow_once`, `allow_always`, `reject_once`…; sin `intent`, se deduce de `kind` | `{"decision": "answered", "optionId"}` / `{"decision": "cancelled"}` / `{"decision": "timeout"}` / `{"decision": "error", "reason"}` | Aprueba por contexto o pregunta por voz (ver «Flujo de un permiso») y espera hasta 19 s por ronda. |
| `cancelPermissionByVoice` | `{"requestId"}` | `{"ok": true}` | Cancela la pregunta pendiente. |
| `setBridge` | `{"active": bool, "session"?, "participant"?}` | `{"ok": bool, "code"}` con `code` en `bridge_on`, `bridge_off`, `unchanged`, `no_session` | Entra o sale del modo puente (ver «Modo puente»). Lo acepta cualquier participante de la sala; `participant` elige el anfitrión `acp` si hay varios. Registrado en `worker.py`. |

### Flujo de un permiso

1. Llega `requestPermissionByVoice`. Eurus guarda la solicitud con su `session`, `task` y el
   `cwd` del panel (de `listAcpSessions`) y no habla todavía.
2. En el siguiente momento seguro (el mismo de los avisos: escuchando, sin que el usuario
   hable, tras la gracia) se atiende la solicitud más antigua, antes que cualquier aviso. Eurus
   activa las tools temporales `permission_choose(option_id, request_id?)` y
   `permission_describe(request_id?)` y da al modelo el proyecto · agente, la `task` (acotada
   con `offload`), la acción y cuántas solicitudes quedan.
3. Sin un turno del usuario desde que se preguntó, el modelo aprueba *allow once* sin consultar
   cuando (a) el comando y todos sus tramos encadenados (`&&`, `;`, `|`, `||`) encajan en
   `code_agents.trusted_commands`; (b) el usuario dio esa orden explícita en la conversación o en
   la `task` de la sesión; o (c) la acción es parte de la tarea pedida y no es reservada. Lo dice
   en una frase (citando la orden en el caso b) sin leer el comando. Si no, o hay duda,
   pregunta en una frase llana con sí o no, sin leer etiquetas, rutas ni código. "Sí" es
   permitir una vez; "permitir siempre" solo si el usuario lo pide; "no" es la opción con
   `intent: "deny"`.
4. `permission_choose(option_id, request_id?, reason, note)`: `reason` es `trusted`, `ordered` o
   `task` (por defecto) y `note` una línea que explica el comando. Mínimo fijo en código, sin
   un turno del usuario desde que se preguntó: devuelve `needs_user` si la opción es
   `allow_always`, si `kind` es `edit`, `delete` o `move` con alguna ruta fuera del `cwd`, si la
   solicitud llegó sin `session`, si el comando es **reservado** (`git push`, `rm` recursivo,
   `git checkout|switch|branch -D|reset --hard|clean|stash drop|restore`) y `reason` no es
   `ordered`, o si `reason` es `trusted` y algún tramo no encaja en la lista (lista vacía:
   nunca). Los reservados nunca pasan por `trusted` ni por inferencia de la tarea; `ordered`
   solo los levanta con la orden del usuario, que el modelo cita en voz alta. El patrón del
   comando es heurístico (`sh -c`, alias o scripts lo esquivan; una sustitución `$(…)` o con
   acento grave nunca es de confianza). El modelo entonces pregunta.
5. Cuando el asistente vuelve a escuchar tras preguntar, Eurus invoca en el cliente
   `permissionQuestionReady {requestId}`; el panel arranca su cuenta atrás. Cada transcripción
   final del usuario mientras siga abierta invoca `permissionCountdownReset {requestId}`.
6. La decisión responde `answered` y emite `CODE_AGENT_PERMISSION` con `stage:
   "auto_approved"` (aprobada sin turno del usuario) o `"answered"`. Los eventos no llevan
   `rawInput`. Al resolverse, sale la siguiente solicitud; los avisos esperan a que no quede
   ninguna.
7. Si pasan 19 s sin decisión responde `timeout` y la pregunta sigue pendiente: la siguiente
   invocación con el mismo `requestId` espera de nuevo sin volver a leerla.
8. `cancelPermissionByVoice` (el usuario decidió con un botón, o se canceló el turno que la
   pidió) responde `cancelled`.

Un permiso pendiente no bloquea la conversación: si el usuario habla de otra cosa, el asistente
le responde y le recuerda el permiso en una frase. Las tools temporales desaparecen cuando no
queda ninguna pregunta pendiente.

### Avisos de fin de turno

El cliente invoca `acpResponse` al terminar cualquier turno enviado en modo evento (mensaje
externo o mensaje inicial de la sesión), también sin texto final. Ningún aviso se filtra por
sesión activa ni por puente. En el reporte cada sesión se nombra por proyecto y agente
(`cwd` y `profileName` del último `listAcpSessions`), no por id. Eurus no habla al recibirlo:
guarda un aviso por `(session, turnId)` en la cola de voz proactiva (origen `acp`, ver «Voz
proactiva» en `architecture.md`) y lo dice solo cuando se cumplen
todas estas condiciones:

1. El agente está en `listening`.
2. No hay speech en curso ni encolado (`current_speech` es `None` o ya terminó).
3. El usuario no está hablando.
4. No hay ninguna pregunta de permiso pendiente (`timeout` de ronda no desbloquea).
5. Pasó la gracia `GRACE` (1,5 s) sin que el usuario empezara a hablar. Si habla, la
   gracia se cancela y se reintenta en el siguiente `listening`.

Al drenar, todos los avisos pendientes se agrupan en una sola intervención con
`generate_reply`: sin tools (`tool_choice="none"`) salvo que aplique la respuesta autónoma
(ver abajo). Un `response` vacío se anuncia como "terminó sin mensaje
final". Si `generate_reply` falla se dice una frase fija con `say()`.

Etapas de `CODE_AGENT_TURN_DONE` (`stage`), siempre con `session`, `turnId` y `response`:

| `stage` | Cuándo |
|---|---|
| `received` | Llegó el aviso. El payload queda en la actividad: el asistente puede responder "¿qué pasó con la tarea?" antes de hablarlo. |
| `spoken` | El aviso se dijo completo. |
| `stale` | Llevaba más de `TTL` (300 s) en la cola; se anuncia con una frase genérica. |
| `dropped` | Descartado: buzón lleno (máximo 8, se descarta el más antiguo), `resetContext`, interrumpido más de dos veces, mensaje del usuario durante la lectura, respuesta puenteada reemplazada o interrumpida, o sesión cerrada. |

Límites: el buzón vive en memoria del proceso. Los avisos que aún no llegaron no se pierden:
el proceso principal del cliente lleva el turno (recargue o no el
panel) y guarda cada aviso (`src-tauri/src/app/confirm.rs`) hasta que `acpResponse` responde
`{"ok": true}`; lo reintenta cuando un agente entra en la sala o la ventana de entrada vuelve a
conectar, y Eurus descarta el repetido por `(session, turnId)`. Lo que sí se pierde si el worker
termina son los avisos ya confirmados y aún no hablados. Sobrevive a la reconexión del cliente
dentro del mismo job. `interrupt(force=True)`
sin mensaje del usuario no lo vacía: el aviso interrumpido vuelve a `received`. Un panel cerrado
antes de terminar no envía `acpResponse` y por tanto no avisa. En modo texto los avisos siguen
el mismo buzón y salen como texto.

Lo ya leído no se repite. Si llega un mensaje del usuario, por voz (transcripción final) o por
texto, mientras suena un aviso, todo el lote de esa lectura pasa a `dropped`, aunque el audio
no se haya cortado. Solo una parada sin mensaje devuelve el aviso al buzón.

Sesiones cerradas: antes de hablar un lote con algún aviso de tarea, Eurus consulta
`listAcpSessions` una vez. Los avisos de tarea y la cola de entradas de cada sesión ausente pasan
a `dropped` (`CODE_AGENT_OUTBOX` con `stage: "dropped"` y `reason: "check"` por mensaje) y, si era la puenteada, se
sale del puente. Se conservan los avisos `unknown` y los de subagentes. Si la consulta falla o
la respuesta no trae la lista `sessions`, no se descarta nada.

### Respuesta autónoma

Si un agente termina preguntando algo que el usuario ya decidió (un hecho dicho en la
conversación o en la memoria, como "¿uso pytest o unittest?" tras "aquí todo va con pytest", o
una confirmación ya dada, como "¿archivo el cambio?" tras "completa y archiva"), Eurus puede contestarle
en el mismo turno de aviso con `acp_send`, sin turno ni llamada extra al LLM, y dice en
una frase qué le respondió para que el usuario pueda corregirlo.

```yaml
code_agents:
  auto_reply: true      # false: el aviso nunca lleva tools (comportamiento anterior)
  auto_reply_limit: 4   # respuestas seguidas por sesión sin que hable el usuario
  card_model: ""        # modelo rápido de las tarjetas con campos, `proveedor/modelo` (acp.md)
  # Comandos aprobados sin preguntar (ver «Flujo de un permiso»): regex sobre el inicio de cada
  # tramo. `[]` desactiva la condición (a). Un patrón inválido rechaza la carga.
  trusted_commands:
    - '^(uv run )?(python -m )?pytest\b' # Pruebas de Python.
    - '^(uv run )?ruff (check|format)\b' # Lint y formato de Python.
    - '^cargo (test|build|check|clippy)\b' # Pruebas, compilación y lint de Rust.
    - '^pnpm (test|typecheck|build)\b' # Pruebas, tipos y compilación del frontend.
    - '^(npx )?tsc\b' # Comprobación de tipos de TypeScript.
    - '^npm test\b' # Pruebas con npm.
    - '^go test\b' # Pruebas de Go.
```

`trusted_commands` es de solo lectura en la pantalla de ajustes: se edita en `config.yaml`
(ejecutan órdenes, así que se revisan a mano). Revisa los patrones amplios: `pnpm build` ejecuta
lo que diga el `package.json`.

El turno de aviso abre las tools solo si `auto_reply` está activo y el lote trae al menos un
aviso de tarea terminada (no `stale`) de una sesión que no está en puente y que no alcanzó el
límite. En ese turno el envío solo vale para esas sesiones: a otra devuelve
`auto_reply_not_allowed` y por encima del límite `auto_reply_limit`; en ambos casos el modelo
pasa la pregunta al usuario. Cada envío aceptado suma uno a la cuenta de esa sesión y emite
`CODE_AGENT_AUTO_REPLY` con `session`, `turnId` y `text`. La cuenta de todas las sesiones
vuelve a cero con cada turno del usuario (transcripción final o texto) y con `resetContext`.

Exclusiones, fijadas en las instrucciones del aviso: nunca contesta lo que nada de lo dicho
decide, decisiones nuevas de alcance o diseño, ni lo que el agente dirige expresamente al
usuario. Los permisos siguen su propio flujo. En modo
puente no aplica: la respuesta del agente se lee tal cual y no hay turno del modelo.

El "dilo en una frase" depende del modelo. Si envía sin hablar, el evento queda en la actividad
y la consola lo muestra; no se fuerza otra locución para no hablar dos veces.

### Decisiones dentro del spec

Segundo caso del mismo turno de aviso: si el resultado trae pruebas fallidas, una compilación
rota o un "¿sigo?", el asistente identifica el change de OpenSpec (por la `task` de la sesión,
la conversación o el foco de la ventana Specs), lee su `tasks.md` con `client_specs_view` y
decide solo entre corregir las pruebas, repetir la compilación o seguir con la siguiente tarea
pendiente de ese archivo; lo anuncia en una frase y emite `CODE_AGENT_AUTO_REPLY`. La decisión
se envía con `acp_send` y cuenta en `auto_replies` y `auto_reply_limit` igual que una
respuesta. Sin change identificable solo aplica el caso de los hechos. Siguen siendo del
usuario: aprobar un diseño o cualquier artefacto, el alcance, elegir entre opciones y las
tareas que no estén en ese `tasks.md` (por ejemplo "¿también migro pagos?"). Sin cambio de
código fuera de las instrucciones y la pauta.

### Ventana de comandos aprobados

Cada comando aprobado por su cuenta (`auto_approved`) se muestra entero en una ventana de texto
«Comandos · <proyecto>», una por sesión: el código (no el modelo) la abre con `showContent` la
primera vez (`client_content_show`), que guarda el texto en un archivo temporal y devuelve su
`path`; después reescribe ese archivo y la ventana lo sigue (`updateContent` solo con `windowId`
comprueba que siga abierta; si el usuario la cerró, se abre otra). Cada línea es `hh:mm  <comando>  — <note>`; se recorta a las
últimas 50. Por voz solo se dice que se ejecutó, sin leer el comando. Si el cliente no declara
el namespace `content`, queda solo la frase hablada. Un permiso decidido por el usuario no abre
la ventana.

## Modo puente

El usuario habla directo con una sesión: lo que dice va al agente sin pasar por el modelo de
Eurus y lo que el agente responde se lee tal cual. Se entra con la tool `bridge` (`enter`, con
`session` opcional: por defecto el panel activo, o el único) o con el RPC `setBridge`, que usa el
botón «Hablar con este agente» de cada caja de la ventana Agentes y despierta a Eurus; se sale
con `bridge exit`, `setBridge {"active": false}`, `resetContext`, cuando el panel puenteado deja
de aparecer en `listAcpSessions` o cuando el participante anfitrión se desconecta. Entrada y
salida se confirman con una frase fija (`bridge.phrases` en `config.yaml`) y emiten
`BRIDGE_CHANGED {"active", "session"}`; el estado vive en `ConversationState.bridge`.

Enrutado de cada turno (voz o texto `lk.chat`), en este orden:

1. Permiso pendiente → al modelo, como siempre.
2. Entre sus tres primeras palabras está el nombre del asistente (`bridge.name`), un alias
   (`bridge.aliases`) o una palabra parecida por encima de `bridge.fuzzy_threshold` (`difflib`)
   → al modelo, sin el nombre ni lo que lo precede. "Ok, Eurus vuelve" sale del puente en ese
   mismo turno aunque el agente esté ocupado.
3. Resto → `sendToAcp` en modo evento, tal cual lo dijo el usuario. El turno queda solo en el panel del agente: ni en la
   conversación de Eurus, ni en su historial, ni en su ventana (`eurus.turn` lo marca `dropped`). Si el panel está ocupado entra al outbox sin aviso
   (ver «Interrumpir el turno»). Si el envío falla, el turno pasa al modelo para que lo explique.

**Aparte de Eurus.** Lo que el agente dice en puente, en vivo o al final, suena con la misma marca que
la voz de los agentes externos (`speech_stream.say_unwritten`): no se publica como transcripción de
Eurus ni entra en su historial. Si luego se le pregunta, lo lee de la sesión con sus herramientas.

**Respuesta en vivo** (`live_reply.py`). Al entrar, Eurus se suscribe a la sesión (`attach`, `sub`
`voice`) y dice cada mensaje mientras el agente lo escribe, sin bloques de código ni tablas. Un
mensaje acaba al empezar una herramienta o el turno, así una pregunta de permiso no espera. Pasado
`bridge.spoken_cap` termina la frase y dice «hay más detalle». Si el usuario lo interrumpe se calla
ese mensaje, no los siguientes. El aviso del final ya no se lee; si el turno falló, solo se dice el error. No
se leen en vivo los turnos `direct-` ni `flow-`, ni el mensaje que ya iba a medias al entrar, que se
lee entero al final. Necesita el `turnId` que el host pone en cada `update`: con un host anterior se
lee al terminar, como se explica abajo.

**Interrumpir el turno.** Lo que el usuario dice con el agente ocupado lo juzga el proveedor y el
modelo del cerebro, en una conversación aparte (`voice_judge.py`, `TURN`), en cualquier idioma: si pide
parar, se opone o corrige lo que está haciendo, se cancela el turno (`cancelAcp`) y el agente recibe
esas palabras al momento; si no, o sin veredicto en 8 s, esperan a que termine. Una frase nueva
cancela la evaluación en curso y se juzgan todas en orden, manda la última; el fin del turno también
la cancela.

Si no se dijo en vivo, la respuesta de la sesión puenteada llega por `acpResponse`, espera en el mismo buzón y en un
momento seguro se dice con `say()`: sin bloques de código, código en línea ni marcas markdown,
acotada a `bridge.spoken_cap` caracteres; si hubo recorte se añade la frase «hay más detalle» y
el texto completo queda en `recall`. Una respuesta vacía se dice con su frase fija. Solo se
lee la más reciente: una respuesta nueva de la sesión puenteada descarta las que aún esperaban,
y una respuesta puenteada interrumpida pasa a `dropped` sin reintento; el texto sigue en el
panel. Las
respuestas de otras sesiones y los eventos de subagentes se siguen resumiendo con el modelo.

En modo directo el modelo de Eurus no interviene: ni responde, ni resume, ni guarda la respuesta
en su historial, y LiveKit no adelanta respuesta (preemptive) para los turnos que van al agente.
Lo mismo vale para el texto que el usuario escribe en la caja desplegable de cada panel, la
única vía de texto directo al agente (la caja del orbe solo escribe a Eurus): la app le pone un
`turnId` que empieza por `direct-`, sin la etiqueta de voz, y al terminar
manda `acpResponse` con `"direct": true` y `message`; Eurus no lo dice y lo deja solo en el
panel. De ambos casos guarda las últimas líneas (`DIRECT_LINES`, acotadas) y las añade como nota
de formato fijo, una sola vez, al siguiente turno que sí llega al modelo. Los avisos normales
solo llegan para tareas que Eurus delegó.

El tool `bridge` solo existe cuando algún participante declara `acp`; en la consola local no
hay puente. La consola conectada muestra `[puente: <proyecto>]` en la línea de estado.

Al entrar o salir del puente, Eurus publica la sesión como atributo de su participante,
`eurus.bridge` (id de sesión, o vacío al salir), y su proyecto en `eurus.bridge.label`: la etiqueta
de la llamada de la ventana principal dice entonces «Agente <proyecto> te escucha», «habla» o
«piensa», en lugar del estado de Eurus. El cliente de escritorio lo usa para poner esa
sesión en el recuadro grande de su ventana multiagente. Es solo visual: si falla, el puente sigue.

Varios clientes: el participante que declara `acp` en su manifiesto es el anfitrión; los envíos
y señales van a él aunque haya entrado después que un cliente de solo voz (móvil, CLI). Cada
participante conserva sus tools hasta que se va.

## Eurus → Cliente

| RPC | Payload | Cuándo |
|---|---|---|
| `permissionQuestionReady` | `{"requestId"}` | El asistente terminó de leer la pregunta. |
| `permissionCountdownReset` | `{"requestId"}` | El usuario habló con la pregunta pendiente. |
| `sendToAcp` | `{"message", "session", "waitForResponse": false}` | Turno del usuario en puente, o entrega del outbox al terminar un turno. |
| `listAcpSessions` | `{}` | Resolver la sesión al entrar al puente o al encolar sin `session`. |

## Registros

Los eventos `CODE_AGENT_*` se escriben en el log sin `response`, `rawInput` ni `content`
(solo su longitud) y con las rutas reducidas al nombre de archivo, en todas las etapas de
`CODE_AGENT_TURN_DONE`. La actividad de la conversación conserva el payload completo para el
asistente.

## Prueba manual

Con `livekit-server --dev`, `uv run eurus dev` y la app conectada: pedir por voz que el agente
cree un archivo, aprobar el permiso hablando, oír el resumen y preguntar "¿por dónde va?"
durante un turno largo. Para los avisos: delegar una tarea larga, conversar de otra cosa y
comprobar que el aviso llega al cerrar el intercambio sin pisar nada; lanzar dos tareas en
sesiones distintas que terminen juntas y oír un solo aviso agrupado; pedir parada con un aviso
sonando y oírlo repetido después; preguntar "¿qué pasó con la tarea?" antes del aviso.
Para el puente: "conéctame con el agente", tres frases seguidas mientras trabaja (sin
aviso y entrega unida al terminar), «para» mientras trabaja (se corta y contesta), "Eurus, qué hora es" sin salir, "Eurus, vuelve" con el
agente ocupado, y un permiso durante el puente. Para retomar sesiones: pedir "qué conversaciones tengo aquí", elegir una por título, ver el
historial en el panel y pedir "sigue con lo pendiente"; repetir sin panel abierto (debe crear
uno) y con un perfil sin `loadSession` (debe decir `unsupported`).
Para las últimas respuestas: cerrar el panel de una sesión y preguntar "¿qué terminó el agente en
eurus?" (resumen con título y fecha), "¿y qué dijo antes?" (penúltima, sin nueva llamada), pedir un
detalle (usa `recall`), nombrar una sesión por título con un panel abierto y repetir con un perfil
sin lector (`unsupported`).
Para la respuesta autónoma: decir "aquí todo va con pytest", pedir al agente que pregunte qué
framework usar (Eurus le contesta y lo dice); que pregunte "¿borro la tabla antigua?" (pasa al
usuario); tres preguntas seguidas sin hablar (la tercera va al usuario); repetir con
`code_agents.auto_reply: false` (ninguna respuesta autónoma).
Para la autonomía ampliada, con una sesión sobre un change de OpenSpec: que el agente corra
`pytest` sin pregunta y aparezca en la ventana de comandos; un `git reset --hard` no pedido se
pregunta; tras "haz push" el push se aprueba; con pruebas fallidas Eurus pide corregirlas y lo
anuncia; "¿apruebas el diseño?" llega al usuario.

## Contexto `code`

Desde `add-tool-contexts`, `acp_send`, `acp_session` cancel, `acp_session` list,
`acp_list_history`, `acp_read_last_turns`, `acp_session` options,
`acp_set_option` y `bridge` solo se publican con el contexto `code` activo, que entra
al crear o cargar una sesión, al activar el puente o al llegar un aviso. `acp_create_session`
y `acp_load_session` son generales. `client_acp_close_panel_content` queda excluida
mientras `code` está activo. Un panel se cierra con `client_window` (`close`) y su id, con el
mismo efecto que cerrarlo a mano (la retirada `client_acp_close_panel` hacía lo mismo); ver
[windows.md](windows.md). Ver [tool-contexts](tool-contexts.md).

## Flujos

Una sesión puede ejecutar una etapa de un flujo (por ejemplo `goal`): sus fines de turno los
evalúa un juez y no se anuncian, y cancelar, escribir directo o entrar en puente pausan la
ejecución. Ver [flows.md](flows.md).
