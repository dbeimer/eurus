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

- **Host ACP** (`eurus/code_agents/host/`): el proceso `python -m eurus.code_agents.host`, sin ventanas: `server.py` (socket y ops), `sessions.py` (sesiones, turnos, permisos, worktrees, restauración), `acp.py` (JSON-RPC por stdio con el agente), `store.py` (ajustes, git, transcripciones). Un proceso para todos; socket `~/.eurus/acp.sock` (solo el usuario), log `~/.eurus/acp.log`, estado `~/.eurus/code-agents.json`. Al arrancar, restaura las sesiones guardadas con `session/load`, una a una y con 60 s de plazo cada una. Mientras restaura, `code-agents.json` conserva también las que aún no cargaron. La que falla (cuenta sin sesión, agente fuera del `PATH`, agente colgado) sigue guardada y conserva su worktree: se reintenta una vez al acabar las demás y, si no, en el siguiente arranque; solo se descarta la que el agente ya no tiene (`Resource not found`) y no tenía título. El log termina con `restored N/M`. Si la shell de login no da el `PATH`, se registra y se usan las carpetas habituales más `~/.nvm/versions/node/*/bin`. Vive hasta que se le mata: cerrar la app no mata los agentes.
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
| `open` | `id?`, `cwd?`, `profile?` (id o nombre), `model?`, `mode?`, `isolate?` (por defecto sí, salvo `default`), `worktree?`, `default?`, `hidden?`, `message?`, `turnId?`, `resume?` (sessionId a cargar), `llm?`, `mcpServers?` (con `llm`), `title?`, `kind?` (`task`, `code` o `routine`), `task?` (`<proyecto>/<id>`), `writable?` y `protected?` (rutas; sesión de tarea, abajo) | `{session, existed, init, cwd, isolated?, branch?, turnId?, modelError?}`. Si `id` ya existe, o se pide `default` sin `id` y ya hay una, la devuelve tal cual (`existed: true`) |
| `attach` | `id`, `sub` (nombre del visor dentro de la conexión) | `{session, init, busy, replay, replayTrimmed, commands, title, requests}` (`busy` también es `true` durante un turno de otro cliente) y empiezan los eventos de sesión para ese `(conexión, sub)` |
| `detach` | `id`, `sub` | `{ok}` |
| `prompt` (con pregunta abierta: `{session, error: "waiting_answer", question}`) | `id?`, `content` (texto o bloques ACP), `turnId?`, `sub?` (visor que lo envía: no recibe su propia burbuja), `wait?` (s) | `{session, turnId}`; con `wait`, al terminar el turno `{…, response}` o `{…, timeout: true}`; ocupada → `{session, error: "busy"}`; con un turno de otro cliente en curso → `{session, error: "busy", external: true}` |
| `cancel` | `id` | `{success}` |
| `respond` | `request`, permiso: `option` (optionId o nada = cancelar); escritura: `accepted`, `content?`; pregunta: `option?`, `text?`, `by?` (`user` por defecto, o `eurus`), `source?`, `model?` (uno de los `models` de la tarjeta; si no está, `model_unavailable` y sigue abierta) | `{ok}` (`false` si ya estaba resuelta); pregunta: `{ok, session, turnId}`, `{ok, session, queued: true}` si la sesión está ocupada (ver «Una sola respuesta») o `{ok: false, error: already_answered\|user_only\|empty_answer\|…}` |
| `dismiss` | `request`, `message` | `{ok}`: retira una pregunta que aún no puede ofrecerse y le manda ese texto al agente |
| `to_code` | `id`, `message` (el encargo), `turnId?`, `model?`, `cwd?`, `request?` (la pregunta abierta que esto responde) | `{session, turnId, cwd, isolated, model, spent}`: una sesión de tarea pasa del análisis al código (abajo). Errores: `busy`, `waiting_answer`, `not_a_task_session`, `worktree_failed: …` o el del agente; en todos sigue protegida |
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
| `reset` | `id` | sesión nueva en el mismo agente: `{sessionId, models, …opciones}`. Con la nueva lista, la anterior se cierra con `session/close` si el agente lo anuncia: termina su proceso y conserva el historial. `load` en una sesión ya abierta hace lo mismo |
| `hide` | `id`, `hidden?` (por defecto `true`) | `{ok}`: oculta o vuelve a mostrar la sesión; sigue viva, en `list` y en `code-agents.json` |
| `end` | `id` | `{ok}`: mata el agente (todo su grupo de procesos), rechaza lo pendiente, libera el worktree |
| `ack` | `notice` (su `key`) | `{ok}` |

`id?` omitido = la sesión activa, si no la `default`, si no la más reciente; nunca una sesión `llm`.

**Turnos:** `turnId` con prefijo `direct-` (escrito por el usuario en un cliente; es el valor por defecto), `flow-` (motor de flujos) o `llm-` (cerebro de voz; sin `notice` al terminar) van tal cual. Cualquier otro (`turn-…`) es un turno de voz: el host ACP antepone `[Eurus voice]` y, en cada uno, las reglas de cómo responder (dichas solo al abrir la sesión, los agentes volvían a los textos largos). Son dos: `VOICE_REPORT`, si Eurus contará el resultado, y `VOICE_LIVE`, si la voz está viendo la sesión (`attach` con `sub: "voice"`, el modo puente) y suena todo lo que escribe. Las instrucciones de Eurus van en el primer turno si el agente no acepta `systemPrompt`.

**Sesión LLM** (`open{id: "eurus-llm", llm: true, mcpServers}`): el cerebro de voz cuando `pipeline.llm_provider: acp` (`eurus/adapters/livekit/acp_llm.py`). Oculta, sin worktree (cwd `~/.eurus/llm`), solo con los `mcpServers` que trae el `open` (el MCP local del proveedor y los de Eurus, ver «MCP y skills del cerebro»), sin las instrucciones de Eurus y, de lo propio del agente, solo comandos, archivos y web: Eurus no le publica sus equivalentes (`NATIVE_TOOLS` en `eurus/agent/agent.py`: `terminal*`, `web_search`, `get_time`, `script_run`, las de skills, la búsqueda de tools y el MCP `filesystem`), y `NATIVE_TOOLS_GUIDANCE` sustituye a sus guías. En Claude Code, `LLM_NATIVE`, `ToolSearch`, `Skill` y las de leer recursos MCP, sin los ajustes, hooks ni conectores del usuario; en Codex, en modo `workspace-write` (lo que sale del sandbox lo aprueba el host) y detrás de `host/codex_brain.py`, que añade a cada hilo la configuración que apaga sus demás tools y los MCP del usuario (`codex-acp` pisa la de `codex -c` y mezcla la de `CODEX_CONFIG` sin orden fijo). `pipeline.llm_effort` fija cuánto razona, en cada sesión nueva del agente; sin elegirlo, nada donde el modelo lo admite y `low` donde no (`eurus/config/reasoning.py`). `open{tuning: {thinking?, maxTokens?, verbosity?}}` va en el entorno del agente al arrancarlo: en Claude Code `thinking` entra en cada petición (`CLAUDE_CODE_EXTRA_BODY`; sus interruptores no apagan los modelos nuevos) y `maxTokens` en `CLAUDE_CODE_MAX_OUTPUT_TOKENS`; en Codex, `codex_brain.py` pone el esfuerzo `none` en cada turno y la extensión (`model_verbosity`) en cada hilo. Un cambio de `tuning` abre otra sesión. Los avisos del agente llegan como `notice` y un fallo termina el turno con `error`: nunca como texto de la respuesta. Los perfiles «Claude Code» y «Codex» valen aunque el usuario no tenga uno con ese nombre. Los permisos los decide el host sin evento `request`: aprueba las tools de esos servidores y los comandos, archivos y web del agente, como `terminal` con los demás cerebros; rechaza cualquier otra, los commits sin firma y los force push. No sale en `list` ni la resuelve un `id?` omitido. Se guarda con su bandera y sus `mcpServers` en `code-agents.json`. Un `open` de la sesión existente con otros `mcpServers` (otro proceso de Eurus) la vuelve a cargar con ellos; si su agente murió, la abre de nuevo (con `resume`).

**Sesión de rutina** (`open{kind: "routine", routine, title, mcpServers, cwd?}`): una sesión para una [rutina](routines.md), que corre sin nadie delante. Con `level: "read"` (por defecto) es una sesión LLM que no tiene nada propio del agente: en Claude Code, solo `ToolSearch` y sus `mcpServers`, sin skills; con `cwd` (su proyecto), además `Read`, `Glob` y `Grep`, que Claude permite dentro de esa carpeta y el host rechaza fuera. En Codex, sin terminal, archivos ni web y en modo de solo lectura. El host rechaza cualquier otro permiso, toda escritura y el cambio de modo, y otro agente da `routine_agent`. Con `resume`, una conversación que no conoce como de rutina da `not_a_routine`; si ya está abierta, devuelve esa. Queda abierta al terminar, se guarda y vuelve con sus límites y sin MCP. `routine` es el id de la rutina: abrir una cierra las otras suyas que nadie mira ni ha continuado.

Con `level: "ask"` o `"auto"` (exigen `cwd`) es una sesión normal desde el inicio: worktree si es de git, los MCP compartidos y los suyos, y sus permisos llegan al usuario. Corre en el modo de su nivel: `default` o `auto` en Claude Code, `read-only` o `agent` en Codex; sin ese modo da `routine_mode`. Sus propios MCP no piden permiso al host: los limita Eurus en cada llamada, y `mcpOff` quita los compartidos del mismo nombre mientras corre. En `auto`, Claude Code no consulta un commit sin firmar ni un `push` forzado: el host le pasa reglas (`ALWAYS_ASKED`) para que los consulte, y ahí rechaza el primero y pide el sí del usuario para el segundo.

Mientras corre (`busy`, o su motor conectado como visor `llm`) responde `busy`. Al terminar, el primer mensaje de cualquiera, o cambiar su modelo, modo o MCP, la deja como sesión normal con la misma conversación. Una `read` se carga en un proceso nuevo, en su carpeta o en la personal, en el modo que pide permiso; las otras siguen en el suyo. Si falla un paso, vuelve a ser de rutina. En una `read`, el cambio y la vuelta atrás son los de `to_code`.

**Conversación nueva del cerebro.** El agente guarda su propia copia del historial, así que vaciar el de Eurus no basta. Al reiniciar (voz, botón o RPC) y al compactar, `AcpLLM.forget` hace que el turno siguiente pida `reset` y envíe las instrucciones y el historial tal como quedaron. Lo mismo pasa cuando una tanda de lo ya dicho pasa a índice ([long-results.md](long-results.md)): dentro de la sesión no se puede borrar nada, y se abre otra con el historial limpio. Eso se hace en un silencio (`EurusVoiceAgent.tidy` → `AcpLLM.renew`, tras 3 s escuchando), nunca en mitad de un turno ni con llamadas pendientes; el turno siguiente la encuentra abierta y le envía la conversación. Un turno cancelado o adelantado no reinicia la sesión. El host cierra la conversación anterior (`session/close`), así que no se acumulan procesos.

**Estado vivo.** Al abrir una sesión, el primer turno lleva un solo `<estado_actual>` con las sesiones de código abiertas y las preguntas pendientes; los turnos siguientes no lo repiten, y lo que cambia llega por los avisos. Con un modelo directo va al final de cada petición y no se guarda en el historial.

**Lo ya hecho con sus tools propias.** Lo que el cerebro hace con sus comandos y ediciones no pasa por el historial de Eurus, así que una sesión limpia lo olvidaba y podía repetirlo (crear dos veces la misma sesión con un script). Cada llamada propia que cambia algo (`kind` `execute`, `edit`, `delete` o `move`; no las lecturas ni las consultas simples de terminal como `ls` o `date`) deja una línea «HH:MM título», y las últimas 20 van en `<ya_hecho>` cuando el turno abre una sesión limpia. Dentro de la misma sesión no se reenvían, y no cambian el historial ni la caché. Se pierden al reiniciar el proceso de Eurus. Las tools de Eurus ya quedan en el historial; las de un servidor MCP conectado directo al agente (`kind` `other`) no dejan línea.

**MCP y skills del cerebro.** Solo para la sesión LLM; las demás reciben los MCP con «Agentes de código» activado, como siempre.

- **MCP directos:** los servidores de Eurus que no actúan por el usuario van en `mcpServers`, con su nombre y sus tools sin renombrar, y los conecta el agente (`MCPManager(direct=True)`; aquí solo tienen estado). Un cambio en plena llamada vuelve a cargar la sesión en el turno siguiente. El agente tiene que anunciar `mcpCapabilities.http`.
- **OAuth:** el agente recibe `/relay/<id>` del servidor local del proveedor, que reenvía tal cual y añade el token vigente de la app; el agente nunca lo ve.
- **Siguen por Eurus** los que ACP no puede expresar (`sse`, `cwd`, `disabled_tools` o `context`) y
  los que pueden actuar por el usuario, para que esperen su aprobación ([mcp.md](mcp.md)): Eurus
  conecta cada servidor, mira sus tools y solo le pasa al agente los demás. En los directos se pierden `init_calls` y `default_arguments` (Cua Driver va sin el cursor de Eurus).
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

Mientras un permiso espera, el host marca su llamada en los eventos de la sesión con un `tool_call_update` de `status: "needs_approval"`; al responderse, `in_progress`, `rejected` o `cancelled` (turno cancelado). El `failed` que el agente envía tras un no sigue siendo `rejected`.

### Sesión de tarea (`kind: "task"`)

Lee el proyecto y no puede escribir en él: su agente se lanza con `sandbox-exec` de macOS (`code_agents/host/confine.py`), así que lo que lance hereda la protección, sea cual sea su modo de permisos.

- Exige `cwd` y `writable`. Sin `sandbox-exec`, `open` responde `task_confine_unavailable` y no arranca nada.
- Protegido: `cwd`, el repositorio git que la contiene, la carpeta cuyo `openspec/` la gobierna, todos los worktrees y lo que venga en `protected`.
- Escribible dentro de eso: las carpetas de `writable`, salvo su `estado.json` y la propia carpeta (tampoco se puede mover ella ni sus carpetas superiores).
- No usa worktree (`isolate` se ignora). `fs/write_text_file`, que escribe el host, sigue las mismas reglas sin tarjeta: dentro de `writable` se guarda, en lo protegido se rechaza.
- Su entrada MCP `eurus` lleva `EURUS_SESSION_KIND=task`: no publica `eurus_create_session`, `eurus_send_to_session` ni `eurus_cancel_session`.
- `kind`, `task`, `writable` y `protected` se guardan en `code-agents.json`; una sesión sin `kind` se comporta como siempre.
- `~/.eurus/task-conversations.json` recuerda las conversaciones de tareas: `load` y `open{resume}` las abren siempre protegidas, y una sesión de tarea no carga otra conversación (`load_failed`, `task_session`). Antes de volver a una versión anterior de Eurus hay que cerrar estas sesiones.
- **Al código en la misma sesión** (`to_code`): 1) manda `/compact` si el agente lo tiene en sus `commands`, con el modelo que tenía; 2) prepara el worktree si la carpeta es de un repositorio git; 3) pasa a `kind: "code"`, sale de `task-conversations.json` y relanza el agente sin protección con `session/load` (una sesión en la que no se habló empieza vacía); 4) pone `model`; 5) envía el encargo, junto con las respuestas en espera (`held`). Mientras dura está en `starting`. Si un paso falla vuelve a ser de tarea, protegida, con su modelo y su conversación. Quién puede pedirlo lo decide Eurus: solo con el plan aprobado. Comprobado con Claude; compactar y recargar con Codex y OpenCode, **sin comprobar**.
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

- **Clases:** `plan`, `choice`, `input`, `review`, `analysis`, `code`, `form`. Las respuestas a `plan`, `review`, `analysis`, `code` y `form` son solo del usuario (`userOnly`, lo decide el host). `plan`, `review` y `analysis` admiten `criteria`; `review`, `analysis` y `code`, `handoff` y `cwd` ([tasks.md](tasks.md)). Una `review` o `analysis` con `handoff` lleva siempre las mismas opciones (`approve`, `later`, `change`), ponga lo que ponga el agente. En una sesión de tarea, una tarjeta con `handoff` recibe del host `models` (los que ofrece el agente en ese momento) y `model`: el propuesto, con `model_reason`, o el que está en uso. Un JSON ilegible o una clase desconocida pausan igual, como `input` con el texto del bloque.
- **Pregunta** (en `request`, `requests` y `attach`, solo para clientes con `questions: true`): `{id, session, kind: "question", card, userOnly, task, turn}`. El bloque se quita del texto del aviso y de `wait`; el aviso lleva `question` con su id y `asked: true` si la hizo ese mismo turno: ese aviso no se anuncia, aunque la pregunta ya esté respondida.
- **Pausa:** no caduca, se guarda en `code-agents.json` y sobrevive a los reinicios. `prompt` responde `waiting_answer`, salvo un turno `direct-` (lo escrito por el usuario es la respuesta). Permisos y escrituras se rechazan, y un `tool_call` sin turno (trabajo en segundo plano) se cancela. `cancel` la conserva; `end` y `reset` la borran.
- **Una sola respuesta:** la primera cierra la pregunta (`resolved` con `by` y `text`) y manda al agente un turno con la opción, las palabras y quién respondió. Con la sesión ocupada, arrancando o en un turno de otro cliente, la pregunta se cierra igual y el host guarda la respuesta (`held` en `code-agents.json`, sobrevive a un reinicio): la entrega una vez al quedar libre, y si el agente acabó ese turno con otra tarjeta, junto con la respuesta de esa. Con cualquier otro error sigue abierta. Si se cierra sin que la haya respondido Eurus (en pantalla, escribiendo o porque desaparece), Eurus lo anota sin hablar en su historial para no volver a pedirla; lo mismo con los permisos. La respuesta de un turno `flow-` es `flow-answer-…`, que el motor de flujos evalúa aunque la ejecución esté en pausa.
- **Confirmaciones:** la respuesta que ejecuta Eurus en una sesión de tarea (aplazar un encargo, lanzarlo con un flujo, aceptar los comandos de comprobación) viaja en un turno `turn-ack-…`. Lo que diga el agente en él queda en su chat y en la actividad, sin anunciarse, salvo que acabe en error o con otra pregunta. Aprobar un encargo que sigue en la misma sesión no gasta un turno: la respuesta espera en `held` y viaja con él en `to_code`, cuyo turno es el que trabaja y sí se anuncia (sin Eurus conectado, la respuesta se envía al agente). En una sesión suelta la respuesta pone a trabajar al agente y su resultado se anuncia. Si la respuesta se dio en pantalla (`via: "screen"`), el turno es `turn-seen-…`: su resultado queda en el chat y en la actividad sin anunciarse ni leerse en vivo, salvo que acabe en error o con otra pregunta.
- **Voz:** si se responde en pantalla mientras Eurus la está diciendo, se calla; solo corta esa pregunta (o permiso), nunca otra cosa que esté diciendo. En puente, si el agente ya la dijo en voz alta en ese turno, Eurus no la repite; si no, Eurus la pregunta una vez y la saca de su cola (los demás avisos siguen). La tool `question_answer` decide `by` por los turnos del usuario; como `eurus` exige `source` y respeta `code_agents.auto_reply_limit`.
- El relé del iPhone no reenvía preguntas todavía.

### Tarjetas informativas (`info`)

`{"kind": "info", "title", "detail"?, "parts": [...]}` en cualquier punto del mensaje. Solo se muestra: no crea pregunta ni pausa la sesión, y no lleva envío ni «Deshacer». El escritorio la dibuja donde está el bloque; en el aviso y en `wait` va su contenido en palabras (`questions.told`). Partes: las que solo se muestran, `list` y `table` (de lectura). Un `checklist` necesita `task`. Una parte que no se puede leer deja en su sitio el aviso «No se pudo leer esta parte.» (mientras llega, solo se miran las completas). El formato que leen Eurus y los agentes es uno solo: `PARTS_FORMAT`, en `application/cards.py`.

Eurus la escribe igual, como bloque en su respuesta. No se guarda con la conversación al recargarla.

### La malla

En `form` e `info`, cada parte puede llevar `span` (`half` o `third`: cuánto de la fila quiere; sin él, entera) y `column` (un nombre: las partes seguidas con el mismo se apilan en una columna, al lado de la siguiente columna o parte; dentro, `span` vuelve a repartir filas). Sin sitio, todo se apila. El orden, los números y la voz no cambian.

### Tarjetas con campos (`form`)

Una pregunta con varios datos que se deciden juntos. El usuario la rellena por voz o con clic, y el
agente solo recibe el resultado:

```json
{"kind": "form", "title": "Preparar la publicación", "send": "Publicar",
 "parts": [
  {"id": "que", "type": "multi", "label": "¿Qué incluimos?", "options": ["Escritorio", "iPhone"]},
  {"id": "canal", "type": "one", "label": "Canal", "options": ["Estable", "Beta"], "value": "Estable"},
  {"id": "usuarios", "type": "slider", "label": "Usuarios", "min": 0, "max": 100, "step": 10},
  {"id": "correo", "type": "yesno", "label": "¿Avisamos por correo?"},
  {"id": "nota", "type": "text", "label": "Nota", "optional": true}]}
```

| Tipo | Lleva | Valor |
|---|---|---|
| `one` | `options` | El texto de una opción |
| `multi` | `options` | Lista de opciones |
| `compare` | `options`: `{label, image?, facts: {dato: texto}}` | El texto de una opción. Se ven en columnas, con sus datos alineados |
| `order` | `options` | Todas las opciones, en su orden. Lo que se ve al abrirla ya es una respuesta |
| `list` | `rows`: textos (también se acepta `items`) | Filas `{id, text}` |
| `table` | `columns` (hasta 6: texto, o `{id?, label, options?}` si la celda se elige), `rows`: listas de celdas | Filas `{id, <columna>: texto}` |
| `slider` | `min`, `max`, `step` | Número |
| `yesno` | | Verdadero o falso |
| `text` | | Texto, hasta 4000 caracteres |

**Completar una frase.** Una parte `text` cuyo `label` lleva `___` se escribe en el propio hueco (uno por parte).

**Unir parejas.** `match` lleva `items` y `options` (desordenadas); el valor es una lista con la opción de cada elemento, en su orden (`""` sin unir, y así está sin responder). `answer` va igual, y cada pareja cuenta por separado.

**Mientras llega.** El escritorio dibuja la tarjeta en cuanto se abre el bloque: título, cada parte al completarse y la silueta de la siguiente según su tipo (`partialCard`). Los ejercicios de Eurus llegan enteros por su herramienta.

**Por voz.** La tarjeta se dibuja en el chat y no se lee: se dice una frase que la acompaña. Solo una decisión en la conversación directa con la sesión se pregunta en alto con sus opciones.

**Un solo formato.** Lo que va dentro de un bloque `eurus-card` está descrito una vez en [`card.schema.json`](card.schema.json): es lo que lee cualquier cliente (escritorio, iPhone, terminal) para dibujarla con sus piezas. `tests/agent/test_card_schema.py` comprueba que cada tarjeta que se le enseña a escribir a Eurus cabe en él.

**Tarjetas de Eurus.** Eurus las escribe en su respuesta como un bloque `eurus-card`, igual que una sesión (se dibuja mientras llega y la voz lo omite: `without_cards`). Al terminar la respuesta, una con campos se abre en el host sin sesión (`question` sin `id`, `session: "eurus"`): se ve, se rellena por clic o por voz (`question_answer`), se deshace y se envía como la de un agente. Al responderla, el `resolved` lleva `values` y `message`; la que está en su chat queda como se dejó, corregida (`cardSent`), y si se envió con el botón recibe el mensaje como turno. Hay una a la vez y no sobrevive al reinicio del host.

**Corrección.** Un campo puede llevar `answer`, `accept` (otras formas válidas) y `why`. La tarjeta abierta no los enseña; enviada, se queda en el historial como se dejó, con lo incorrecto tachado, la respuesta buena al lado, el porqué y el recuento, y el mensaje de respuesta no se dibuja. No distingue mayúsculas ni el punto final. El que escribe la tarjeta no repite la corrección.

**Partes que solo se muestran.** No llevan número, no cuentan como campos, no bloquean el envío ni llegan en la respuesta; su `label` es opcional.

| Tipo | Lleva |
|---|---|
| `note` | `text` |
| `image`, `audio` | `path` (también se acepta `src`), un archivo local. Varias `image` seguidas, sin `span` ni `column`, se ven como un carrusel. El audio suena en la propia tarjeta, de uno en uno |
| `progress` | `value` y `max` (100 si falta) |
| `checklist` | `task` (`proyecto/id`); sin él, la tarea de la sesión que pregunta |
| `flashcards` | `cards`: `{front, back}` (hasta 50). Una a la vez: clic para voltear, flechas y «Repasar» / «La sabía», que se cuentan solo mientras se dibuja. Se usa en `info`; no se voltea por voz |

- **Límites:** 12 partes, 12 opciones por parte, 50 filas, 500 caracteres por celda, 12 KiB. Todo es obligatorio salvo `optional`; una lista o tabla vacía está sin responder. `value` es el valor inicial (en `list` y `table`, también `rows`).
- **Filas:** cada una tiene un `id` que no cambia al moverla ni se vuelve a usar. El agente puede darlo: `{"id", …}`, o una celda de más al principio. Si no, Eurus pone `r1`, `r2`…
- **Checklist de una tarea:** la tarjeta guarda solo la referencia; los puntos se leen de la tarea (`taskGet`) y se marcan en ella (`check_point`), con el mismo componente que la vista de la tarea. Solo se marcan los que comprueba el usuario. Por voz es `set` en `parte.número`, sin mezclarlo con otros cambios: `QuestionVoice` lo lleva a la tarea y no pasa por el host. «Deshaz eso» justo después lo desmarca; el botón «Deshacer» solo deshace cambios de la tarjeta.
- **Opciones con imagen:** una opción de `one` o `multi` puede ser `{"label", "image"}`, con la ruta absoluta de un archivo local (png, jpg, gif o webp, 20 MB). Con una basta para que la parte se vea como carrusel. El host guarda `options` como textos y las rutas aparte, en `images` (`{opción: ruta}`); el valor sigue siendo el texto. Las direcciones de internet se descartan y la opción queda sin imagen: mostrarla haría la petición. Ni el modelo de la vía rápida ni el cerebro reciben las rutas de imágenes y audios: por voz se elige por número o por nombre, no por lo que se ve.
- **Mal escrita** (`application/cards.py`): se arregla lo que no admite duda; una parte ilegible o de tipo desconocido se pide como `text`, y sin partes utilizables la tarjeta pasa a `input`. `show`, `options_by`, `page`, `next` y `fill` están reservados: la parte que los lleve también pasa a `text`.
- **Estado:** el host añade a la pregunta `rev`, `values`, `selected`, `history` (los últimos 20 grupos de cambios) y `revs` (quién cambió cada parte y en qué versión). Se guarda con ella. Es la única copia: los clientes envían operaciones, nunca la tarjeta.

| Op | Argumentos | Respuesta |
|---|---|---|
| `card` | `request`, `ops`, `rev?` (la versión vista), `by?` (`user`, `eurus`), `via?` (`screen`, `voice`) | `{ok, rev, changed}`: lo cambiado desde `rev`, como `{at, value, by}` |

- **Operaciones,** todas o ninguna, hasta 50 juntas:

| `op` | Qué hace |
|---|---|
| `set` (`at`, `value`) | Cambia una parte; con `parte.opción` y `true` o `false`, una sola opción de un `multi`; con `parte.fila` o `parte.fila.columna`, una fila o una celda. `null` deja la parte sin responder y `[]` vacía una lista |
| `add` (`at`, `value`, `before?`, `after?`) | Añade una fila: su texto, sus celdas en orden o `{columna: texto}`. Sin `before` ni `after`, al final |
| `move` (`at`, `before?`, `after?`) | Mueve una fila, o una opción de un `order`. Siempre respecto a otra, nunca a una posición |
| `remove` (`at`) | Quita una fila. Varias van juntas, sin preguntar, y un solo `undo` las devuelve a su sitio |
| `select` (`at`) | Señala una parte o una fila |
| `undo` | Deshace el último grupo |

- **`at`** es el id o el texto visible de una parte. Una fila se señala por su id o su primera celda, y sin la parte si no hay duda.
- **Errores:** `not_found`, `ambiguous` (con `candidates`), `invalid` (con `need`), `stale` (esa misma parte cambió después de `rev` desde otro sitio), `nothing_to_undo`, `unsupported` (también añadir, mover o quitar donde no hay filas), `already_answered`.
- **Deshacer** quita el último grupo de quien lo pide (`by`) y no pisa lo que otro cambió después.
- **Evento `card`** a los clientes con `questions: true`: `{request, session, rev, values, selected, history, changed, by, via}`.
- **Cancelar:** `respond` con `option: "cancel"`, solo del usuario: cierra la tarjeta sin responderla y el agente recibe que se canceló. En el escritorio, el botón «Cancelar» o Esc; enviar es ⌘↵.
- **Enviar:** `respond` con `option: "send"`, solo del usuario, y con `ops` finales si quedaba algo por aplicar. Con obligatorios vacíos responde `missing`. `text` sin opción la cierra sin enviarla. El agente recibe `Tarjeta enviada: [{id, label, value}]`.
- **Límite conocido:** escribir en el chat de la sesión sigue contando como respuesta y la cierra.

**Por voz.** Un cambio se ve, así que Eurus calla; habla solo si necesita una respuesta.

- **Vía rápida** (`adapters/card_voice.py`, `adapters/livekit/card_orders.py`): con esa única pregunta abierta y ningún permiso esperando, cada frase va también a un modelo rápido, que la interpreta por su significado y devuelve operaciones. Si es un cambio claro se aplica y el turno acaba sin el cerebro; ante una duda, un error o más de 2 segundos, sigue el cerebro, que ya estaba en marcha. Nunca envía la tarjeta.
- **Modelo:** `code_agents.card_model` (`proveedor/modelo`); vacío, el de `pipeline`. Con `acp` como cerebro y sin ese ajuste no hay vía rápida.
- **Cerebro:** `question_answer` con `ops` y `rev`. En modo puente, lo que se dice con una tarjeta de esa sesión abierta va a Eurus, no al agente.

### Eventos globales (a todas las conexiones)

| `ev` | Contenido | Cuándo |
|---|---|---|
| `sessions` | — | La lista cambió: se vuelve a pedir `list` |
| `request` | `request` | Un agente espera un permiso o una escritura. Gana la primera `respond` |
| `resolved` | `request`, `session`, `option`, y en una pregunta `by`, `text` y `model` | Ya se respondió (o se canceló): cerrar la tarjeta |
| `tool_call` | `session`, `toolCallId`, `kind` (`subagent_started`\|`subagent_completed`), `title`, `status?`, `report?` | Un subagente de Claude Code empezó o terminó; el historial que reenvía `session/load` no emite subagentes |
| `closed` | `id` | La sesión terminó (`end`) |
| `criterion` | `session`, `task`, `number`, `turnId`, `key` | Una sesión de código escribió `Criterio N: hecho` en su propia línea ([tasks.md](tasks.md)). Sale al cerrarse la línea |
| `notice` | `notice`: `{key, session, turnId, response, stopReason, direct?, message?, marks?, question?, asked?, spent}` (`marks`: los criterios marcados en el turno; sus líneas no van en `response`; `spent`: `{seconds, model?, tokens?}` desde el aviso anterior, sin `tokens` si el agente no los informa) | Solo a la conexión `voice` más reciente. Hasta su `ack`; si se desconecta antes, pasa a la siguiente |

### Eventos de sesión (a cada visor `attach`)

Llevan `id` y `sub`. `update` (`update`: el JSON de `session/update` sin tipar, más los sintéticos `fs_read`, `fs_write`, `session_loading`, `user_message_chunk` de los turnos que mandó otro; durante un turno lleva además su `turnId`), `turn_ended` (`turnId`, `stopReason`, `error?`, `tokens?`: `{input, output, cacheRead, cacheWrite}` de ese turno, si el agente los informa), `error` (`message`; «Agent process exited (…)» si murió el agente), `closed`.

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

