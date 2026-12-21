# Flujos

Un flujo hace avanzar un trabajo por etapas, sin que el usuario dirija cada turno. Nada decide
fuera del lienzo: cada etapa de trabajo avanza por la línea «Estado:» de su agente, y solo una
etapa `judge` dibujada llama a un juez. `goal` es el primero: una sesión de agente de código que
trabaja hacia un objetivo con criterios. Change: `add-agent-flows`.

Piezas:

- `eurus/application/flows.py`: modelo puro (lectura y validación, `render`, veredicto, `step`,
  nota y resumen). Sin LiveKit.
- `eurus/adapters/livekit/flow_rpc.py`: `FlowEngine`, que ejecuta etapas, lee su estado (o consulta
  al juez en una etapa `judge`) y aplica `step`. Lo crea `bootstrap/worker.py` junto a `AcpVoice`.
- `eurus/flows/<nombre>/FLOW.md`: un flujo por carpeta (`paths.FLOWS_DIR`); el nombre solo admite
  minúsculas, números, `-` y `_`. Vienen incluidos `goal` y `software-factory` (ejemplo de
  varias etapas, ver al final). `eurus/adapters/flow_file.py` lee y escribe su YAML; la capa de
  aplicación solo valida el mapa ya leído.

## Formato de `FLOW.md`

Es el mismo patrón que `SKILL.md`: el frontmatter YAML es la máquina y el cuerpo markdown es la
guía para planear el flujo con el usuario.

```yaml
name: goal
description: Trabaja en una sesión hasta cumplir una meta con criterios
inputs:
  objective: {required: true}
  criteria: {required: true, list: true}
max_turns: 40          # turnos de toda la ejecución, por defecto 20
judge: {provider: anthropic, model: claude-haiku-5-5}   # opcional; sin él, el modelo de voz
cwd: ~/Documents/projects/mi-repo   # opcional: carpeta de sus ejecuciones; sin ella, la del panel activo
start: work
stages:
  - id: work
    run: acp           # acp | llm | shell | judge
    session: current   # current | new | shared (por defecto)
    input: |           # qué recibe
      La meta: {inputs.objective}
      Los criterios que debe cumplir: {inputs.criteria}
    prompt: |          # qué debe hacer
      [Meta] Avanza hacia la meta con el siguiente paso concreto.
      Si necesitas al usuario, dilo y detente.
    output: |          # qué debe entregar; la recibe la etapa siguiente
      Si crees que la meta está cumplida: la ruta de cada archivo entregado (el flujo lo lee
      del disco; no pegues su contenido) y lo que no está en archivos: salida de los comandos
      y fuentes con su URL. Si no, qué hiciste en este turno y qué falta.
    next: judge
  - id: judge
    run: judge
    input: "Lo que entregó work: {stages.work.output}"
    prompt: "{inputs.objective}"
    criteria: "{inputs.criteria}"
    output: El veredicto de cada criterio y de la salida de work, con su motivo
    on_fail: work
```

Campos de etapa:

| Campo | Uso |
|---|---|
| `id` | Único; letras, números, `-` y `_`. |
| `run` | Ejecutor: `acp`, `llm`, `shell` o `judge`. |
| `input` | Bloque de trabajo (`acp`, `llm`): qué recibe. Obligatorio. |
| `prompt` | Bloque de trabajo: qué debe hacer. Obligatorio. En `judge`, la meta que lee el juez. |
| `output` | Bloque de trabajo: qué debe entregar. Obligatorio; la recibe la etapa siguiente (y el `judge` que la evalúe). |
| `command` | Obligatorio en `shell`. |
| `agent`, `session` | Perfil ACP y qué sesión usa (ver «Ejecutor `acp`»). |
| `provider`, `model` | Obligatorios en `llm`. |
| `tools`, `max_steps` | Tools de una etapa `llm` (todavía no soportadas al lanzar) y pasos por turno (12). |
| `criteria` | Lista, o una variable de lista que se expande a un criterio por elemento. |
| `checks` | Comandos que corren en `{run.cwd}` tras cada turno, antes de leer su estado. |
| `max_turns` | Turnos de la etapa (20 por defecto). |
| `next`, `on_fail` | Aristas: etapa tras `done` y etapa tras `blocked` o presupuesto agotado. |
| `ui` | `{x, y}` del nodo en el editor. |

Las aristas son explícitas (`start`, `next` y `on_fail`); el orden de `stages` no significa
nada. Un flujo inválido no se lista como ejecutable: `flow` con `list` lo devuelve en `invalid`, con
el archivo y los errores `campo: problema` (por ejemplo `stages.review.on_fail: etapa
inexistente 'deploy'`).

## Variables

Solo estas llaves son variables; cualquier otra (`${HOME}`, JSON) queda literal.

| Variable | Valor |
|---|---|
| `{inputs.<nombre>}` | Una entrada; las listas se escriben como líneas `- elemento`. |
| `{stages.<id>.output}` | Última salida de esa etapa, sus últimos 4000 caracteres. |
| `{run.cwd}` | Carpeta de la ejecución: la de la sesión o la indicada al lanzar. |
| `{feedback}` | Motivo del juez o salida de la comprobación fallida, en continuaciones y al volver por `on_fail`. |

Una variable de esos prefijos que no exista (`{inputs.nada}`, `{stages.deploy.output}` sin
etapa `deploy`, `{run.otra}`) es un error de validación.

## Ejecutor `acp`

La etapa se envía en modo evento a una sesión del cliente, por `AcpVoice.send` (arrastra el
outbox y encola si el panel está ocupado). `session` elige cuál:

- `current`: la sesión elegida al lanzar (la nombrada, si no la activa, si no la única).
- `new`: una sesión nueva con `createAcpSession` (`profile` = `agent`, `cwd` = `{run.cwd}`,
  `isolate: false`), creada vacía; el mensaje sale después como turno de flujo. Es nueva una
  vez por etapa: sus continuaciones y reentradas van a la misma sesión.
- `shared`: la sesión que la ejecución ya abrió con ese perfil, o una nueva.

`model` (opcional) es el modelo del agente, con los mismos ids que el selector del panel
(`fable[1m]`, `sonnet`, …). Se pasa a `createAcpSession` solo cuando la etapa crea la sesión;
una sesión `current` conserva el modelo que eligió el usuario.

Cada aviso de fin de turno de esa sesión (evento `notice` del host ACP) es un turno de la etapa. `AcpVoice.acp_response` lo entrega a
`FlowEngine.on_turn` en segundo plano en lugar de publicarlo: emite `CODE_AGENT_TURN_DONE` (queda
en la actividad) pero no hay aviso ni `_flush`; la continuación lleva el outbox. Si el mensaje
de la etapa quedó encolado, el fin de turno siguiente es del usuario y sigue el camino normal;
cuando el outbox sale, el motor vuelve a tomar los turnos (`delivered`).

Los turnos del motor llevan un `turnId` `flow-<run>-…`, también cuando esperan en el outbox
(`AcpVoice.outbox_turn`) y tras un `resetContext`. El cliente no les pone `[Eurus voice]`: el
mensaje final del agente es la salida de la etapa, no un resumen hablado. La devolución del juez
solo lleva lo nuevo (su motivo y lo que falta por criterio); una etapa a la que se vuelve sin
haber corrido recibe además su propio mensaje.

El juez recibe el contenido de los archivos que cita la salida (`file_evidence`), pero solo los
que están bajo el `cwd` de la ejecución o se escribieron durante ella, nunca ocultos (`.env`,
`~/.ssh`): el juez puede ser un proveedor remoto.

Pausar o cancelar detiene lo que esté en curso (el bucle de tools de una etapa `llm`, el
comando de una `shell` con sus hijos) y retira del outbox el mensaje del flujo que esperaba.
Un error al manejar un turno (comprobaciones, evidencia, juez) pausa la ejecución con su causa.
Al terminar o cancelarse, el motor suelta el estado de la ejecución y entrega lo que el usuario
dejó en cola para sus sesiones.

Pausas sin juez y sin aviso: cancelar un turno de la sesión, escribir directo en su panel o
entrar en puente con ella. Si el panel se cierra (`_listing`), la ejecución se pausa con motivo
«sesión cerrada». Solo cuenta la sesión de la etapa `acp` en curso: el panel de una etapa
anterior ya no la pausa. Una ejecución en pausa no evalúa turnos: los de su sesión se anuncian como
siempre.

Reanudar sin mensaje tras hablar directo con el agente: si el agente sigue en su turno, su fin se
evalúa; si ya terminó, su última respuesta (`heard`, guardada por sesión) cuenta como el turno de
la etapa, con su línea de estado: «listo» pasa a la siguiente, sin otra ronda de «Continúa».
`goto` (tool `flow`, `flowAction`) lleva la ejecución directo a una etapa: para lo que esté en
curso, esa última respuesta queda como salida de la etapa actual (para `{stages.<id>.output}`) y
la etapa destino recibe su mensaje completo si nunca corrió, o solo la nota si ya corrió. Si la
etapa que deja es `acp`, sigue en su turno y la destino usa otra sesión, ese turno se cancela
(`cancelAcp`): en 6fd428 spec siguió trabajando tras el salto y su respuesta le llegó a Eurus.
Para empezar en una etapa posterior (el spec ya existe), `flow_run` con `stage` y `note`: no se
lanza y luego `goto`.

Sesión de la etapa cerrada, nueva o adoptada:

- Una sesión cerrada se olvida (también en el historial, línea `session_forgotten`): la
  ejecución se pausa con «sesión cerrada» si era la de la etapa en curso, y el siguiente
  `resume` o `goto` abre otra. Si un envío falla porque la sesión ya no existe y el listado aún
  no lo sabía, el motor la olvida y abre otra en el acto, sin pausar.
- `resume` y `goto` aceptan `fresh: true` (por defecto `false`): la etapa deja su sesión y
  estrena otra; un turno que siguiera en la vieja se cancela. Sirve cuando la sesión no ve algo
  que se autorizó después de abrirla (un MCP). `resume` con `fresh` en una ejecución en marcha
  es un `goto` a la misma etapa.
- `adopt` (tool `flow`, `flowAction`) ata una etapa `acp` (`stage`, por defecto la actual) a una
  sesión abierta fuera del flujo (`session`, por defecto la activa). No envía nada: el siguiente
  `resume` sigue allí. Errores: `unknown_session`, `unknown_stage`, `not_acp_stage`,
  `session_in_use` (la usa otra ejecución activa).
- Una etapa que ya corrió y estrena sesión (cerrada, `fresh` o adoptada) recibe en su primer
  envío su mensaje completo antes de la nota o la continuación: la sesión nueva no sabía nada.

Sin cliente con capacidad `acp`, lanzar un flujo con etapas `acp` falla con `no_acp_client`.

## Ejecutor `llm`

El motor llama al modelo de la etapa (`build_llm(provider, model)`) con el historial de la
etapa, que se conserva entre turnos de la misma ejecución. La salida es el texto final. Antes
de lanzar se comprueban las credenciales (`provider_available`); si faltan, `provider_unavailable`
con el proveedor.

Con `tools`, un turno es un bucle: el modelo recibe solo las tools listadas, el motor ejecuta las
que pide y le devuelve los resultados, hasta que responde sin pedir tools o se llega a
`max_steps` (12 por defecto; al agotarse, la salida lo dice). Las tools son los mismos objetos
que publica la voz (`agent.candidates()`: propias, MCP y skills como `skill_run`), con sus
guardas: `terminal` sigue limitado a lectura. Se invocan con un `RunContext` sobre la sesión de
voz y un `speech_handle` sustituto (`_call_tool`). Una tool que no está en la lista vuelve al
modelo como error y la etapa sigue. Cada llamada queda en el log (`flow llm tool`).

## Ejecutor `shell`

Corre `command` en `{run.cwd}` con `terminal_tool._shell`, sin el filtro `_is_safe` (el usuario
confirmó los comandos al guardar el flujo), con 300 s de límite (`SHELL_TIMEOUT`). Código 0:
la etapa termina como `done` y su salida queda en `{stages.<id>.output}`. Otro código o el
tiempo agotado: `blocked` con la cola de la salida como motivo, que va a `on_fail` o pausa. No
usa juez; un flujo solo de etapas `shell` no lo necesita para lanzarse. Reanudar una etapa
`shell` la vuelve a correr.

## Bloques de trabajo: entrada, instrucciones y salida

Cada bloque de trabajo (`acp` y `llm`) se escribe en tres textos descriptivos, como un encargo
a una persona. Los tres son obligatorios; el validador rechaza el flujo sin ellos
(`stages.<id>.input: obligatorio en etapas acp`).

| Parte | Campo | Qué escribir |
|---|---|---|
| Entrada | `input` | Qué recibe el bloque y de dónde sale: las entradas del flujo (`{inputs.x}`) y las salidas de etapas anteriores (`{stages.y.output}`). |
| Instrucciones | `prompt` | Qué debe hacer, en imperativo. Sin repetir la entrada ni la salida. |
| Salida | `output` | Qué debe entregar al terminar, de forma que se pueda comprobar leyendo su respuesta: rutas con contenido, salida de comandos, URLs, un formato concreto. |

Al empezar, el bloque recibe un solo mensaje con las tres partes, con las variables
sustituidas:

```text
Entrada (lo que recibes):
La meta: …

[Meta] Avanza hacia la meta con el siguiente paso concreto.

Salida (lo que debes entregar):
Si crees que la meta está cumplida: la ruta de cada archivo entregado …
```

## Carpeta de trabajo

La carpeta de una ejecución (`run.cwd`) no pasa por la conversación. Se decide al lanzar, en
este orden: la que indique `flow_run`; la `cwd` del FLOW.md (campo «Carpeta de trabajo» en la
ventana); la de la sesión de una etapa `session: current`; la del panel de código activo. Un
flujo con etapas `acp` o `shell`, o con `checks`, sin ninguna de ellas no arranca (`no_cwd`):
nunca cae en silencio en `~`. Las sesiones nuevas se crean en esa carpeta y las comprobaciones
corren en ella.

## Estado del agente (sin juez invisible)

Al mensaje de cada bloque el motor añade sus `criteria` («Antes de dar la etapa por lista,
cumple: …») y la regla de cerrar cada turno con una línea de estado. Tras las `checks`, el motor
lee la última línea `Estado:` (`status_verdict`), sin otro modelo:

| Línea | Qué pasa |
|---|---|
| `Estado: listo` / `aprobada` | La etapa termina, sus criterios quedan cumplidos, sigue por `next`. |
| `Estado: necesito al usuario` | Pausa con la pregunta como motivo (aunque haya `on_fail`). |
| `Estado: no aprobada` | Entra en `on_fail` con su salida como motivo; sin `on_fail`, pausa. |
| `Estado: sigo` | Recibe «Continúa con lo que falta.». |
| sin línea | Recibe un recordatorio de la regla. |

La línea no pasa a la etapa siguiente (`without_status`). Una etapa que vuelve por `on_fail`
y ya corrió recibe solo el motivo: su sesión ya tiene sus instrucciones.

Bucles (`_loop`): antes de enviar una continuación, el flujo se pausa si el agente repite su
respuesta anterior (similitud ≥ 0,85) o si recibe el mismo mensaje 3 veces seguidas (el
«Continúa» de `sigo` no cuenta). Reanudar empieza la cuenta de cero. Una comprobación que el
shell no puede ejecutar (código 127 o error de sintaxis) pausa de inmediato.

Una etapa `judge` evalúa la salida del bloque que juzga contra sus instrucciones de salida,
además de los criterios: recibe el texto de `output` («Output instructions») y la respuesta, y
devuelve un veredicto propio para la salida (`"output": {"met": …, "reason": …}`) junto al de
cada criterio.

Consejos para escribir `output`:

- Pide algo que se vea en la respuesta. «Que funcione» no se puede comprobar; «la salida de
  `uv run pytest -q` con 0 fallos» sí.
- Una sola cosa por frase, y el formato si importa (««Aprobada» con un resumen de una línea, o
  «No aprobada» con cada problema»).
- Lo que deba cumplirse siempre, independiente de la tarea, va en `output`. Lo propio de cada
  ejecución (los criterios que da el usuario) va en `criteria`.

Una etapa `judge` también tiene `input`, `prompt` y `output` (opcionales): `input` dice qué
evalúa (con `{stages.<id>.output}` elige la etapa; sin ella, la anterior), `prompt` es la meta
que lee y `output` describe su veredicto. Su salida real, disponible como
`{stages.<id>.output}`, es una línea por criterio y otra para la salida (`✓ texto: motivo` o
`✗ texto: motivo`).

## Ejecutor `eurus` (dudas)

Un bloque `acp` o `llm` declara a quién van sus dudas con `on_question`: `user` (por defecto,
pausa) o una etapa `run: eurus`. Con «Estado: tengo una duda» y la pregunta, el flujo entra en
esa etapa: una flecha rosa por bloque que pregunta («duda ⇄ respuesta»); la respuesta vuelve por ella a quien preguntó. Eurus responde con su modelo de voz, las instrucciones
del bloque (`prompt`), su conversación reciente con el usuario (`_eurus_context`), la salida
de cada etapa y las decisiones ya tomadas (`ask_message`); sus `tools` le permiten, por
ejemplo, leer sesiones (`acp_read_last_turns`). Las tools `client_*` se aceptan al
validar aunque el cliente aún no esté conectado.

- «Estado: listo»: su respuesta vuelve solo a la etapa que preguntó, en su misma sesión, sin
  reiniciar sus turnos, y queda en `decisions` como «Eurus decidió (etapa): …».
- «Estado: escalo al usuario»: pausa con la duda.
- Duda repetida (similitud ≥ 0,85) o más de `MAX_QUESTIONS` (3) dudas en la etapa: pausa.
- Sin modelo de voz (Eurus no conectado): pausa.

En software-factory, `spec` pregunta al usuario y `build` y `review` a Eurus: definido el spec,
el flujo sigue solo, y lo que el spec no cubrió lo decide Eurus o vuelve al usuario.

## Ejecutor `judge`

Una etapa propia para el juez, que se ve como bloque en el lienzo. No envía nada a ningún agente:
evalúa la salida de la etapa que juzga contra sus instrucciones de salida y sus `criteria`
(obligatorios), con los archivos citados leídos del disco. `prompt` (opcional) es la meta que lee el juez; sin él, la
descripción del flujo. Sus `checks` corren antes y, si fallan, cuentan como criterios sin
cumplir.

- Todo cumplido (criterios y salida): sigue por `next` (✓) o termina el flujo.
- Falta algo: entra en `on_fail` (✗) y envía solo la continuación, con cada criterio pendiente,
  lo que le falta a la salida y sus motivos. La sesión del agente ya tiene el objetivo.
- `blocked` (el agente necesita al usuario), sin `on_fail` o agotadas sus `max_turns`
  (evaluaciones): pausa. Reanudar envía lo que el usuario resolvió a la etapa de `on_fail`.
- Un criterio cumplido sigue cumplido en las evaluaciones siguientes.

Un bloque seguido por una etapa `judge` pasa a ella al decir «Estado: listo», tras sus
`checks`. Así `goal` es `work` (`acp`, sin criterios) → `judge` (✗ vuelve a
`work`). La nota
de voz, `flow status` y la ventana muestran los criterios del juez mientras `work` trabaja, y
`flow add` añade el criterio al juez.

## Comprobaciones (`checks`)

Tras cada turno de una etapa `acp` o `llm`, sus `checks` corren en orden en `{run.cwd}` (300 s
cada una, mismo `_shell`). La primera que falla corta: no se consulta al juez y la continuación
lleva el comando, el código y la cola de la salida (ver «Juez y transiciones»).

## Juez y transiciones

Tras cada turno corren los `checks` en orden. Si uno falla, no se consulta al juez: la
continuación lleva el comando, el código y los últimos 3000 caracteres de su salida, y el turno
cuenta. Con todo en verde, el juez recibe la meta (el prompt de la etapa), los criterios
numerados y los últimos 4000 caracteres de la salida, y responde en una línea JSON (formato
adaptado de `JUDGE_SYSTEM_PROMPT` de Hermes, sin `wait`):

```json
{"verdict": "done|continue|blocked", "reason": "...", "criteria": [{"met": true, "reason": "..."}], "output": {"met": true, "reason": "..."}}
```

`parse_verdict` acepta bloques de código, JSON dentro de texto y la forma antigua
`{"done": bool}`. Lo ilegible o una llamada fallida cuentan como `continue` sin tocar los
criterios; con 3 fallos seguidos la ejecución se pausa («el juez no responde»).

`step` decide:

- `done` con todos los criterios cumplidos: pasa a `next`, o termina si no hay `next`.
  Un `done` con pendientes cuenta como `continue`.
- `continue`: continuación a la misma etapa, con el motivo y los criterios pendientes.
- `blocked`, o la etapa agotó su `max_turns`: va a `on_fail` con el motivo como `{feedback}`
  (la etapa destino empieza con turnos a 0 y criterios pendientes), o se pausa si no hay.
- Al llegar al `max_turns` del flujo, la ejecución se pausa y no se envía nada más.

Reanudar pone a 0 los turnos de la etapa y envía la continuación, con lo que el usuario
resolvió como `{feedback}`, salvo que la sesión tenga un turno en curso: entonces se evalúa su
final.

Cada cambio emite `FLOW_RUN` (`run`, `flow`, `stage`, `status`, `turn`, `met`, `total`), que la
actividad de la conversación guarda como una línea. Las ejecuciones viven en memoria del worker:
sobreviven a `resetContext` y no se reanudan al reiniciarlo. Su historial queda en
`eurus/storage/flow_runs/<id>.jsonl`, una línea JSON por suceso: `launched`, `action` (lo
enviado a cada etapa), `output`, `check`, `judge` (con la respuesta cruda completa) y `state`
(el detalle tras cada cambio). Una ejecución que seguía viva cuando el worker se detuvo
aparece como `lost`.

## Tools

Generales (siempre publicadas en el worker):

| Tool | Uso |
|---|---|
| `flow_run(flow, inputs, session?, cwd?, stage?, note?)` | Lanza tras planear y confirmar. `inputs` es un objeto JSON; `stage` arranca en esa etapa y `note` va con su mensaje. Errores: `unknown_flow`, `unknown_stage`, `invalid_flow`, `invalid_inputs`, `missing_input`, `no_acp_client`, `no_session`, `session_busy`, `provider_unavailable`, `no_judge`. |
| `flow(action, run?, criterion?, stage?)` | `status`, `add`, `pause`, `resume` (con `criterion` como lo resuelto), `goto` (a `stage`, con `criterion` como nota) y `cancel`. Sin `run`: la única no terminada o la de la sesión activa. |
| `flow(action="list")` | Flujos válidos con entradas, etapas y guía, más los inválidos con sus errores (por `offload`). |

En el contexto `admin`, junto a `skill_manage`:

| Tool | Uso |
|---|---|
| `flow_manage(action, name, content?, confirmed?)` | `create`, `update` (reescribe el `FLOW.md` entero), `delete` y `view`. Valida antes de escribir: un flujo inválido devuelve `invalid_flow` con sus errores y el archivo no cambia. `name` debe coincidir con el del frontmatter. `goal` no se puede borrar (`protected`). |

Si el flujo añade comandos (etapas `shell`, `checks` o la tool `terminal`) que el archivo no
tenía, la primera escritura responde `needs_confirmation` con la lista: el asistente la lee al
usuario y, tras su «sí», repite con `confirmed: true`. La confirmación solo vale si hubo un turno
del usuario después de la pregunta (mismo contador que `skill_run`). Los comandos que no cambian
no se vuelven a preguntar.

`FLOWS_GUIDANCE` (en `agent/guidance.py`) añade un párrafo al prompt cuando están publicadas:
planear con la guía, confirmar antes de lanzar y contestar «¿cómo va?» con `flow` `status`.

Los turnos del usuario no llevan el estado de las ejecuciones: el modelo lo consulta con
`flow` `status` cuando lo necesita.

## RPC de la ventana «Flujos»

La ventana de la app los llama con `window.eurus.agentRpc(method, payload)`. Todos reciben y
devuelven JSON; un fallo vuelve como `{"error": ...}`.

| RPC | Payload | Respuesta |
|---|---|---|
| `flowList` | `{}` | `{rev, flows: [{name, description, stages, errors}]}` |
| `flowGet` | `{name}` | `{name, path, content, data, guide, errors, rev}`. `data` es el frontmatter en bruto, también si el flujo es inválido. |
| `flowSave` | `{name, data, guide, create?}` | Valida y escribe `FLOW.md` desde `data` y `guide`. Responde `{success, name, rev}`, o `{error, errors}` sin escribir nada. `create` falla con `exists` si el flujo ya existe. |
| `flowDelete` | `{name}` | Igual que `flow_manage delete`; `goal` está protegido. |
| `flowOptions` | `{}` | `{runners, sessions, profiles, providers, tools}`. Los perfiles salen de `getAcpOptions` del cliente y los proveedores son los que tienen credenciales. |
| `flowRuns` | `{}` | `{rev, runs: [resumen]}`: las 50 más recientes guardadas por workers anteriores y después las de este. El resumen tiene la forma de `FLOW_RUN`. |
| `flowRun` | `{run}` | El resumen más `reason`, `feedback`, `max_turns`, `inputs`, `cwd`, `session`, `trail` (etapas recorridas, en orden), `stages` (turnos, salida y criterios con motivo por etapa) `checks` (última pasada: `command`, `code`, `output`) y `history` (las líneas del `.jsonl` salvo `state`). |
| `flowAction` | `{run?, action, criterion?, stage?}` | El mismo efecto y la misma respuesta que la tool `flow`. |

`errors` es un mapa `campo → problema` (`stages.x.model`, `start`, …) para marcar el nodo y el
campo. Guardar desde la ventana no pide confirmación de comandos, porque el inspector los
muestra. Un guardado reescribe el YAML y pierde sus comentarios.

En cada cambio de una ejecución o de un archivo, Eurus sube `rev` y publica el atributo de
participante `eurus.flows` = `{"rev": n, "runs": [resumen]}`. La ventana vuelve a pedir el
detalle cuando cambia `rev`.

## Qué no se anuncia

Los turnos intermedios y los pasos entre etapas no se dicen: quedan en la actividad
(`CODE_AGENT_TURN_DONE`, `FLOW_RUN`). Solo el final y cada pausa o bloqueo se publican como
`Notice` de la cola proactiva (origen `acp`) con la línea `[flujo <nombre> · <id>]` al
principio; después sale el outbox de la sesión. Una ejecución sin sesión ACP publica con la
sesión `unknown`. Las pausas por intervención del usuario no se anuncian.

## Prueba sin app

`uv run --no-sync python scripts/flow_demo.py` recorre `goal` con su etapa cambiada a `llm` y
Anthropic directo como agente y juez (necesita `EURUS_ANTHROPIC_API_KEY`): bloqueo, reanudación con un
dato y continuaciones hasta el final.

## Ejemplo de varias etapas: `software-factory`

`eurus/flows/software-factory/FLOW.md` encadena tres etapas:

- `spec` (`acp`, Claude Code, sesión `shared`): escribe una spec breve en el repo. `next: build`.
- `build` (`acp`, la misma sesión): implementa y corre `{inputs.test}` como `check`.
  `next: review`.
- `review` (`llm`, Anthropic): revisa `{stages.build.output}` en un turno. Si no aprueba,
  `on_fail: build` vuelve a implementar con el motivo como `{feedback}`.

Entradas: `objective` y `test` (el comando de pruebas, que se lee al usuario antes de lanzar).

