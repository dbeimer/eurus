# Host ACP de agentes de código (ACP): contrato

Las sesiones de agentes de código (Claude Code, OpenCode… por ACP) son del host ACP de Eurus, no de ningún cliente. El escritorio, Eurus (cada llamada) y, a través de Eurus, el iPhone son clientes. Propuesta y motivos: `docs/arquitectura-acp-core.md` en el workspace.

```mermaid
flowchart LR
  subgraph CORE["Host ACP · python -m eurus.code_agents.host"]
    S["sesiones ACP: proceso del agente, turnos,<br/>permisos, escrituras, worktrees, restauración"]
  end
  CA["Claude Code / OpenCode"] <-->|ACP stdio| S
  D["Escritorio (Rust, app/core_link.rs)"] -- socket Unix --> CORE
  E1["Eurus · cada llamada<br/>(eurus/code_agents)"] -- socket Unix --> CORE
  P["iPhone"] -- LiveKit --> E1
```

- **Host ACP** (`eurus/code_agents/host/`): el proceso `python -m eurus.code_agents.host`, sin ventanas: `server.py` (socket y ops), `sessions.py` (sesiones, turnos, permisos, worktrees, restauración), `acp.py` (JSON-RPC por stdio con el agente), `store.py` (ajustes, git, transcripciones). Un proceso para todos; socket `~/.eurus/acp.sock` (solo el usuario), log `~/.eurus/acp.log`, estado `~/.eurus/code-agents.json`. Al arrancar, restaura las sesiones guardadas con `session/load`. Vive hasta que se le mata: cerrar la app no mata los agentes.
- **Arranque:** lo arranca Eurus (`eurus/code_agents/client.py`, con el mismo Python) cuando no responde; antes de escuchar toma el `PATH` de la shell de login. La app de escritorio solo se conecta y reintenta hasta que exista. Tras cambiar su código hay que matar el host en marcha: si ya hay uno escuchando en el socket, el nuevo sale.
- **Ajustes:** perfiles de agente, servidores MCP del usuario (solo los activos con `codeAgents: true`) y registro de worktrees se leen del mismo `acp-settings.json` que el escritorio. El MCP `eurus` (tools de pantalla) lo anuncia el escritorio al conectarse (`hello.eurusMcp`) y el host lo recuerda en `~/.eurus/eurus-mcp.json`, así que también lo tienen las sesiones que restaura antes de que la app conecte. Ajustes → MCP lo apaga para todos los agentes (`eurusTools: false`). Sus tools buscan la app en marcha en `~/.eurus/bridge.json` en cada llamada: siguen valiendo tras reiniciarla.

## Protocolo del socket

Una línea JSON por mensaje. Petición `{"req": n, "op": "...", ...}` → respuesta `{"req": n, ...}` o `{"req": n, "error": "<texto>"}`. Eventos sin `req`: `{"ev": "...", ...}`.

### Operaciones

| `op` | Argumentos | Respuesta |
|---|---|---|
| `hello` | `role?` (`"voice"` = recibe avisos de fin de turno), `questions?` (`true` = sabe mostrar tarjetas de pregunta), `eurusMcp?` (entrada ACP `mcpServers` del MCP `eurus`) | `{ok, pid, host: "python"}` (si falta `host`, es un host antiguo, como el `eurus-acp` de Rust: Eurus lo detiene con SIGTERM y arranca el de Python, que restaura las sesiones) |
| `list` | — | `{sessions: [Resumen]}` |
| `requests` | — | `{requests: [Petición]}` pendientes |
| `active` | `id` | `{ok}`. La sesión que el usuario tiene enfocada (escritorio) |
| `open` | `id?`, `cwd?`, `profile?` (id o nombre), `model?`, `mode?`, `isolate?` (por defecto sí, salvo `default`), `worktree?`, `default?`, `hidden?`, `message?`, `turnId?`, `resume?` (sessionId a cargar), `llm?`, `mcpServers?` (con `llm`), `kind?` (`task` o `code`), `task?` (`<proyecto>/<id>`), `writable?` y `protected?` (rutas; sesión de tarea, abajo) | `{session, existed, init, cwd, isolated?, branch?, turnId?, modelError?}`. Si `id` ya existe, o se pide `default` sin `id` y ya hay una, la devuelve tal cual (`existed: true`) |
| `attach` | `id`, `sub` (nombre del visor dentro de la conexión) | `{session, init, busy, replay, replayTrimmed, commands, title, requests}` (`busy` también es `true` durante un turno de otro cliente) y empiezan los eventos de sesión para ese `(conexión, sub)` |
| `detach` | `id`, `sub` | `{ok}` |
| `prompt` (con pregunta abierta: `{session, error: "waiting_answer", question}`) | `id?`, `content` (texto o bloques ACP), `turnId?`, `sub?` (visor que lo envía: no recibe su propia burbuja), `wait?` (s) | `{session, turnId}`; con `wait`, al terminar el turno `{…, response}` o `{…, timeout: true}`; ocupada → `{session, error: "busy"}`; con un turno de otro cliente en curso → `{session, error: "busy", external: true}` |
| `cancel` | `id` | `{success}` |
| `respond` | `request`, permiso: `option` (optionId o nada = cancelar); escritura: `accepted`, `content?`; pregunta: `option?`, `text?`, `by?` (`user` por defecto, o `eurus`), `source?` | `{ok}` (`false` si ya estaba resuelta); pregunta: `{ok, session, turnId}` o `{ok: false, error: already_answered\|user_only\|empty_answer\|busy\|…}` |
| `dismiss` | `request`, `message` | `{ok}`: retira una pregunta que aún no puede ofrecerse y le manda ese texto al agente |
| `question` | `id`, `card`, `turnId?` | `{question}`: pausa esa sesión con una tarjeta (lo usa el motor de flujos) |
| `auth` | `profile`, `login?` | `{supported, kind?, installed?, signedIn?, pending?, models?}`: la cuenta de Claude o ChatGPT de ese agente y, con la sesión iniciada, los modelos que puede elegir (`[{id, name, efforts}]`; `efforts`, cuánto puede razonar cada uno; la primera consulta tarda unos segundos y se guarda hasta reiniciar el host). `login` abre la página del proveedor en el navegador con el programa oficial y vuelve enseguida; el cliente repregunta hasta `signedIn`. Eurus no lee ni guarda las credenciales |
| `options` | `id?` | `{session, profileName, cwd, options, profiles}` |
| `set_option` | `id?`, `configId` (`model`, `effort`, `agent`, `mode`…), `value` | `{session, options}` o `{session, error}` |
| `mcp` | `id` | `{servers: [{name, on}]}`: los servidores MCP que recibe la sesión (los del perfil y el `eurus`) |
| `set_mcp` | `id`, `name`, `on` | `{servers}`: apaga o enciende uno para esa sesión (`mcpOff` en `code-agents.json`). La sesión se vuelve a cargar con `session/load` y el mismo historial (o `reset` si está vacía); conserva modelo y modo. Mientras se recarga, la sesión está en `starting` y `prompt` responde `busy`. Errores: `busy`, agente sin `loadSession` con historial, `MCP server not found`, `Session not found` |
| `restart` | `force?` | `{ok, sessions}`: el host guarda las sesiones, para sus agentes y sale; el siguiente cliente que se reconecta (Eurus, la app) arranca uno nuevo, que las carga otra vez con `session/load`. Para aplicar código nuevo del host o cambios de MCP, skills o ajustes. Error `busy: <ids>` si alguna está a mitad de turno, salvo `force` (esos turnos se pierden). Eurus lo usa con `acp_restart_host` |
| `agent_sessions` | `id`, `cwd?` | `{sessions}` (`session/list` del agente de esa sesión) |
| `history` | `id?`, `cwd?` | `{success, sessions}` (con los worktrees del repo) o `{success: false, error: no_agent\|unsupported}` |
| `last_turns` | `id?` (una sesión viva: toma su sesión del agente, carpeta y perfil), `sessionId?`, `cwd?`, `count?` (1–5), `profile?` | igual que `acp.read_last_turns` |
| `load` | `sessionId`, `cwd?`, `profile?`, `model?`; o `id` + `sessionId` (cargar en esa sesión) | `{success, session, cwd, branch?, model?}` o `{success: false, error, detail?}` |
| `reset` | `id` | sesión nueva en el mismo agente: `{sessionId, models, …opciones}` |
| `hide` | `id`, `hidden?` (por defecto `true`) | `{ok}`: oculta o vuelve a mostrar la sesión; sigue viva, en `list` y en `code-agents.json` |
| `end` | `id` | `{ok}`: mata el agente (todo su grupo de procesos), rechaza lo pendiente, libera el worktree |
| `ack` | `notice` (su `key`) | `{ok}` |

`id?` omitido = la sesión activa, si no la `default`, si no la más reciente; nunca una sesión `llm`.

**Turnos:** `turnId` con prefijo `direct-` (escrito por el usuario en un cliente; es el valor por defecto), `flow-` (motor de flujos) o `llm-` (cerebro de voz; sin `notice` al terminar) van tal cual. Cualquier otro (`turn-…`) es un turno de voz: el host ACP antepone `[Eurus voice]` y, en cada uno, las reglas de cómo responder (dichas solo al abrir la sesión, los agentes volvían a los textos largos). Son dos: `VOICE_REPORT`, si Eurus contará el resultado, y `VOICE_LIVE`, si la voz está viendo la sesión (`attach` con `sub: "voice"`, el modo puente) y suena todo lo que escribe. Las instrucciones de Eurus van en el primer turno si el agente no acepta `systemPrompt`.

**Sesión LLM** (`open{id: "eurus-llm", llm: true, mcpServers}`): el cerebro de voz cuando `pipeline.llm_provider: acp` (`eurus/adapters/livekit/acp_llm.py`). Oculta, sin worktree (cwd `~/.eurus/llm`), solo con los `mcpServers` que trae el `open` (el MCP local del proveedor y los de Eurus, ver «MCP y skills del cerebro»), sin las instrucciones de Eurus y, de lo propio del agente, solo comandos, archivos y web: Eurus no le publica sus equivalentes (`NATIVE_TOOLS` en `eurus/agent/agent.py`: `terminal*`, `web_search`, `get_time`, `script_run`, las de skills, la búsqueda de tools y el MCP `filesystem`), y `NATIVE_TOOLS_GUIDANCE` sustituye a sus guías. En Claude Code, `LLM_NATIVE`, `ToolSearch`, `Skill` y las de leer recursos MCP, sin los ajustes, hooks ni conectores del usuario; en Codex, en modo `workspace-write` (lo que sale del sandbox lo aprueba el host) y detrás de `host/codex_brain.py`, que añade a cada hilo la configuración que apaga sus demás tools y los MCP del usuario (`codex-acp` pisa la de `codex -c` y mezcla la de `CODEX_CONFIG` sin orden fijo). `pipeline.llm_effort` fija cuánto razona, en cada sesión nueva del agente; sin elegirlo, nada donde el modelo lo admite y `low` donde no (`eurus/config/reasoning.py`). `open{tuning: {thinking?, maxTokens?, verbosity?}}` va en el entorno del agente al arrancarlo: en Claude Code `thinking` entra en cada petición (`CLAUDE_CODE_EXTRA_BODY`; sus interruptores no apagan los modelos nuevos) y `maxTokens` en `CLAUDE_CODE_MAX_OUTPUT_TOKENS`; en Codex, `codex_brain.py` pone el esfuerzo `none` en cada turno y la extensión (`model_verbosity`) en cada hilo. Un cambio de `tuning` abre otra sesión. Los avisos del agente llegan como `notice` y un fallo termina el turno con `error`: nunca como texto de la respuesta. Los perfiles «Claude Code» y «Codex» valen aunque el usuario no tenga uno con ese nombre. Los permisos los decide el host sin evento `request`: aprueba las tools de esos servidores y los comandos, archivos y web del agente, como `terminal` con los demás cerebros; rechaza cualquier otra, los commits sin firma y los force push. No sale en `list` ni la resuelve un `id?` omitido. Se guarda con su bandera y sus `mcpServers` en `code-agents.json`. Un `open` de la sesión existente con otros `mcpServers` (otro proceso de Eurus) la vuelve a cargar con ellos; si su agente murió, la abre de nuevo (con `resume`).

**MCP y skills del cerebro.** Solo para la sesión LLM; las demás reciben los MCP con «Agentes de código» activado, como siempre.

- **MCP directos:** los servidores de Eurus van en `mcpServers`, con su nombre y sus tools sin renombrar, y los conecta el agente (`MCPManager(direct=True)`; aquí solo tienen estado). Un cambio en plena llamada vuelve a cargar la sesión en el turno siguiente. El agente tiene que anunciar `mcpCapabilities.http`.
- **OAuth:** el agente recibe `/relay/<id>` del servidor local del proveedor, que reenvía tal cual y añade el token vigente de la app; el agente nunca lo ve.
- **Siguen por Eurus** los que ACP no puede expresar: `sse`, `cwd`, `disabled_tools` o `context`. En los directos se pierden `init_calls` y `default_arguments` (Cua Driver va sin el cursor de Eurus).
- **Skills:** `open{skills: <carpeta>}`. Eurus enlaza en `storage/acp_skills` las skills activas (`skills_tool.link_skills`): Claude Code la carga como plugin (`eurus:<skill>`) y Codex lee su `.agents/skills` como directorio adicional. Las del usuario en esos agentes no se cargan. Un cambio se ve en la conversación siguiente.
- **Imágenes:** lo que una tool de Eurus adjunta (`look_at_screen`) vuelve en su resultado MCP, en el mismo turno; lo que adjunta el usuario va como bloque `image` del prompt, en su sitio de la conversación. A un agente sin `promptCapabilities.image` se le dice que hay una imagen que no puede ver.

```mermaid
sequenceDiagram
  participant LK as LiveKit
  participant P as AcpLLM
  participant H as Host ACP
  participant M as MCP del proveedor
  LK->>P: chat(chat_ctx, tools)
  P->>H: open{llm, mcpServers} y attach
  P->>H: prompt{turnId: llm-…, contenido nuevo}
  H-->>P: update (texto) → ChatChunk
  H->>M: tools/call (queda pendiente)
  P-->>LK: function_call y fin del stream
  LK->>P: chat(+ function_call_output)
  P->>M: resultado → el agente sigue el mismo turno
  H-->>P: update, turn_ended
```

**Resumen** (`list`): `{session, title, cwd, profileName, profileId, connected, busy, external, state (starting|idle|working|needs_permission|waiting_answer|error), plan ({done,total}|null), stopReason, isActive, default, hidden, worktree, kind, task, question, repo?, branch?}`.

**Turnos de otro cliente**: el host sigue el historial de Claude Code de cada sesión. Si otro cliente (Warp, una terminal) trabaja en la misma sesión del agente, la sesión sale `working` con `external: true` y `busy: true`, su progreso llega a los visores como actualizaciones normales y `prompt` responde `{error: "busy", external: true}`. Al terminar ese turno (o tras 60 s sin escrituras) el host vuelve a cargar la sesión (`session/load`) para que el siguiente prompt parta de ese historial.

**Petición** (permiso o escritura pendiente): `{id, session, kind: "permission", task, toolCall, options}` o `{id, session, kind: "write", path, oldText, newText, isNew}`.

### Sesión de tarea (`kind: "task"`)

Lee el proyecto y no puede escribir en él: su agente se lanza con `sandbox-exec` de macOS (`code_agents/host/confine.py`), así que lo que lance hereda la protección, sea cual sea su modo de permisos.

- Exige `cwd` y `writable`. Sin `sandbox-exec`, `open` responde `task_confine_unavailable` y no arranca nada.
- Protegido: `cwd`, el repositorio git que la contiene, la carpeta cuyo `openspec/` la gobierna, todos los worktrees y lo que venga en `protected`.
- Escribible dentro de eso: las carpetas de `writable`, salvo su `estado.json` y la propia carpeta (tampoco se puede mover ella ni sus carpetas superiores).
- No usa worktree (`isolate` se ignora). `fs/write_text_file`, que escribe el host, sigue las mismas reglas sin tarjeta: dentro de `writable` se guarda, en lo protegido se rechaza.
- Su entrada MCP `eurus` lleva `EURUS_SESSION_KIND=task`: no publica `eurus_create_session`, `eurus_send_to_session` ni `eurus_cancel_session`.
- `kind`, `task`, `writable` y `protected` se guardan en `code-agents.json`; una sesión sin `kind` se comporta como siempre.
- `~/.eurus/task-conversations.json` recuerda las conversaciones de tareas: `load` y `open{resume}` las abren siempre protegidas, y una sesión de tarea no carga otra conversación (`load_failed`, `task_session`). Antes de volver a una versión anterior de Eurus hay que cerrar estas sesiones.
- No detiene a un agente hostil: evita errores y desobediencia.

**Qué escribe sin pasar por el host** (comprobado el 23-12-2026): Claude en `auto` y `acceptEdits` y OpenCode en `build` crean archivos sin ninguna petición; en `default`, las reglas `allow` del usuario tampoco llegan al host.

| Agente comprobado con la protección | Resultado |
|---|---|
| Claude (`auto`) | No escribe en el proyecto; sí en la carpeta de la tarea |
| OpenCode (`build`) | No escribe en el proyecto; sí en la carpeta de la tarea |
| Codex | **Sin comprobar**: su modelo configurado no está disponible con la cuenta actual |

Para repetirlo: `EURUS_REAL_AGENTS=claude,opencode uv run python -m pytest tests/code_agents/test_real_confine.py -s`.

### Preguntas que detienen

Una sesión pregunta terminando su turno con un bloque (la regla va en `EURUS_INSTRUCTIONS`, con un ejemplo por clase):

````
```eurus-card
{"kind": "choice", "title": "¿Cómo vinculamos las cuentas?", "detail": "…",
 "options": [{"id": "email", "label": "Por correo verificado", "effect": "…", "recommended": true}]}
```
````

- **Clases:** `plan`, `choice`, `input`, `review`, `analysis`, `code`. Las respuestas a `plan`, `review`, `analysis` y `code` son solo del usuario (`userOnly`, lo decide el host). Un JSON ilegible o una clase desconocida pausan igual, como `input` con el texto del bloque.
- **Pregunta** (en `request`, `requests` y `attach`, solo para clientes con `questions: true`): `{id, session, kind: "question", card, userOnly, task, turn}`. El bloque se quita del texto del aviso y de `wait`; el aviso lleva `question` con su id.
- **Pausa:** no caduca, se guarda en `code-agents.json` y sobrevive a los reinicios. `prompt` responde `waiting_answer`, salvo un turno `direct-` (lo escrito por el usuario es la respuesta). Permisos y escrituras se rechazan, y un `tool_call` sin turno (trabajo en segundo plano) se cancela. `cancel` la conserva; `end` y `reset` la borran.
- **Una sola respuesta:** la primera cierra la pregunta (`resolved` con `by` y `text`) y manda al agente un turno con la opción, las palabras y quién respondió. Si no se puede enviar, sigue abierta. La respuesta de un turno `flow-` es `flow-answer-…`, que el motor de flujos evalúa aunque la ejecución esté en pausa.
- **Voz:** en puente, si el agente ya la dijo en voz alta en ese turno, Eurus no la repite; si no, Eurus la pregunta una vez y la saca de su cola (los demás avisos siguen). La tool `question_answer` decide `by` por los turnos del usuario; como `eurus` exige `source` y respeta `code_agents.auto_reply_limit`.
- El relé del iPhone no reenvía preguntas todavía.

### Eventos globales (a todas las conexiones)

| `ev` | Contenido | Cuándo |
|---|---|---|
| `sessions` | — | La lista cambió: se vuelve a pedir `list` |
| `request` | `request` | Un agente espera un permiso o una escritura. Gana la primera `respond` |
| `resolved` | `request`, `session`, `option` | Ya se respondió (o se canceló): cerrar la tarjeta |
| `tool_call` | `session`, `toolCallId`, `kind` (`subagent_started`\|`subagent_completed`), `title`, `status?`, `report?` | Un subagente de Claude Code empezó o terminó |
| `closed` | `id` | La sesión terminó (`end`) |
| `notice` | `notice`: `{key, session, turnId, response, stopReason, direct?, message?}` | Solo a la conexión `voice` más reciente. Hasta su `ack`; si se desconecta antes, pasa a la siguiente |

### Eventos de sesión (a cada visor `attach`)

Llevan `id` y `sub`. `update` (`update`: el JSON de `session/update` sin tipar, más los sintéticos `fs_read`, `fs_write`, `session_loading`, `user_message_chunk` de los turnos que mandó otro; durante un turno lleva además su `turnId`), `turn_ended` (`turnId`, `stopReason`, `error?`), `error` (`message`; «Agent process exited (…)» si murió el agente), `closed`.

## Clientes

- **Escritorio:** un cliente del socket desde Rust. Cada panel o caja es un visor (`sub` = id del panel); la sesión abierta en la ventana principal es otro (`sub` = `view`). Muestra todas las sesiones del host ACP; cerrar un panel es `hide`: la sesión sigue trabajando y Eurus puede volver a mostrarla (`acp.show`); solo `acp_session` end de Eurus (o `acpEnd` del iPhone) hace `end`. Las tarjetas de permiso y de diff responden con `respond`. Una pregunta se contesta en el chat que esté a la vista (la ventana principal o el panel de su sesión); la ventana flotante solo sale si no hay ninguno.
- **Eurus** (`agent/eurus/code_agents`): conexión `voice`. Sus tools `acp_*` llaman al host ACP, el puente de voz escribe con `prompt`, los permisos por voz responden con `respond` y los avisos llegan por `notice`. Funciona igual desde cualquier llamada y en la consola.
- **iPhone:** a través del relé de su llamada (abajo).

## Relé por llamada (LiveKit, para el iPhone)

El agente de cada llamada atiende estas RPC de los clientes de su sala y les reenvía lo del host ACP. Payload y respuesta JSON; error `{"error": "<texto>"}`.

| RPC (cliente → agente) | Payload | Respuesta |
|---|---|---|
| `acpSessions` | `{}` | `{sessions: [Resumen]}` |
| `acpOpen` | `{id}` | `{session, init, busy, title, older}` y empieza el stream `acp/<id>`; el replay trae solo los últimos 40 mensajes y `older` cuenta los anteriores |
| `acpOlder` | `{id, before}` | `{start}`: manda por el stream `{"ev":"older","updates":[…],"start"}` con los hasta 40 mensajes anteriores a `before` (un mensaje = las updates que el iPhone pinta como una burbuja) |
| `acpClose` | `{id}` | `{ok}`: deja de verla (la sesión sigue) |
| `acpPrompt` | `{id, text}` | `{session, turnId}` o `{error}` |
| `acpCancel` | `{id}` | `{success}` |
| `acpCreate` | `{cwd?, profile?, model?, mode?, isolate?, message?}` | `{session, …}` como `open` |
| `acpEnd` | `{id}` | `{ok}` |
| `acpRespond` | `{request, option?}` o `{request, accepted, content?}` | `{ok}` |
| `acpRequests` | `{}` | `{requests: [Petición]}` (textos de escritura recortados a 4 KiB) |

| Agente → cliente | Contenido |
|---|---|
| Text stream `acp/<id>` (solo a quien abrió) | Una línea JSON por evento de sesión: primero el replay (`{"ev":"update","update":…,"replay":true}` por elemento), las peticiones pendientes de esa sesión (`{"ev":"request","request":…}`), `{"ev":"live"}`, y después cada evento de sesión en vivo (`update`, `turn_ended`, `error`, `closed`) |
| RPC `acpRequest` | `{request}` (textos recortados a 4 KiB): permiso o escritura pendiente de cualquier sesión |
| RPC `acpResolved` | `{request, session}` |
| RPC `acpSessionsChanged` | `{}` |
| RPC `showAcp` | `{session}`: tool `acp.show` del manifiesto del cliente (mostrar esa sesión en esta pantalla) |

Si el participante sale de la sala, el relé hace `detach` de todo lo suyo.

## Cola de entradas de Eurus

El host ACP no encola: `prompt` a una sesión ocupada responde `{session, error: "busy"}` (con `external: true` si el turno es de otro cliente). Eurus
guarda en su propia cola (en memoria, `AcpOutbox`) lo que no pudo entregar y lo envía como un
solo `prompt` cuando termina el turno de esa sesión. Contrato completo (`id`, `replaces`,
cabecera de entrega, tool `acp_outbox`, `queued` en `acp_session` list, errores `not_found`,
`already_sent` y `no_session`): [code-agents.md](code-agents.md), «Cola de entradas». El iPhone
no ve la cola: llega a las sesiones por el relé y le basta con `busy`.

## Confianza

La sala es la frontera, igual que con las terminales: quien está en ella controla agentes que escriben código. El socket solo lo abre el usuario.

Comprobado con agentes reales (2026-12-23): las preguntas como tarjeta, Claude 5/5 y OpenCode 5/5
(`tests/code_agents/test_real_questions.py`); Codex sin comprobar (su modelo no estaba
disponible). Una sesión de tarea real con Claude deja `resumen.md` y `plan.md` y no toca el código
(`tests/code_agents/test_real_task_session.py`, 35 s).

