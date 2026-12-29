# Tareas

El seguimiento de tareas del usuario: líneas en sus fichas ([projects.md](projects.md)), una
carpeta por tarea y, cuando hay que analizar o programar, sesiones de agentes de código en el
host ACP ([acp.md](acp.md)). Código: `eurus/application/tasks.py` (formato),
`eurus/adapters/task_file.py` (archivos), `eurus/adapters/livekit/task_rpc.py` (motor).

## La línea

En la sección `## Tareas` de `<projects.dir>/<proyecto>/PROJECT.md`, o de `general.md` si no
tiene proyecto:

```markdown
## Tareas
- [ ] Arreglar el login con Google · tipo: analizar · id: login-google · sesion: acp-1
- Llamar al contador
1. Guion del vídeo 3 · para: 2026-12-24 09:00
```

| Clave | Qué guarda |
|---|---|
| `tipo` | Texto libre: `investigar`, `analizar`, `planear`, `hacer`… |
| `id` | Único en la ficha, no cambia al renombrar |
| `sesion` | Su única sesión en el host ACP, del análisis al código |
| `para` | `AAAA-MM-DD` o `AAAA-MM-DD HH:MM`, hora local; solo día avisa a las 09:00 |
| `avisada` | La fecha que ya se anunció |
| `descartada` | Fecha en que se cerró sin hacerla |

Valen casillas, viñetas y listas numeradas con continuación. Cambiar una tarea modifica solo su
línea. Completarla la pasa a `hechas.md` con su fecha; reabrirla la devuelve.
Descartarla la mueve igual, sin marcar la casilla y con `descartada:` en vez de `hecha:`: no cuenta
como hecha (en las listas `done` llega con `discarded`) y se reabre igual. Fuera de la ficha
se nombra `<proyecto>/<id>`. La tool `project` rechaza (`use_task_tool`) un `patch` de `Tareas`
que pierda una tarea con id.

## La carpeta

`<projects.dir>/<proyecto>/tareas/<id>/` (`general/tareas/<id>/` sin proyecto):

| Archivo | Quién lo escribe |
|---|---|
| `resumen.md` | El agente; es lo único que recibe una sesión que sustituye a otra perdida |
| `plan.md` | El agente; se revisa por partes (cada `##`, y en «Inicio» lo que queda fuera de ellos) |
| `checklist.md` | Solo Eurus: los criterios que el usuario aceptó y su estado |
| `avance.md` | Solo Eurus: lo que dijo cada turno |
| `estado.json` | Solo Eurus: cola, propuesta, partes aceptadas, comandos aceptados, resultados a medio entregar y datos por etapa (`stages`) |

Un punto de `checklist.md` es una casilla; con ``· comprobar: `orden` `` lo valida un comando,
con `· lo compruebas tú` solo el usuario y sin nada el juez:

```markdown
- [ ] Las pruebas del login pasan · comprobar: `pytest tests/test_login.py`
- [ ] Explica la causa del fallo
- [ ] Entra con tu cuenta · lo compruebas tú
```

### Criterios acordados con el usuario

La tarjeta que aprueba el análisis (`review`; también `plan`) lleva `criteria`:
`[{text, command?, by_user?}]` (`command` en una sola línea). Al aceptarla, Eurus escribe
`checklist.md` y acepta los comandos; un criterio que no cambió conserva su estado. Si no empieza
código, ejecuta los comandos nuevos o cambiados. Sin `criteria` vale el texto
``comprobar: `orden` `` de una tarjeta `plan`, y entonces el checklist lo escribe el agente. Una
tarjeta de pasos, sin criterios, no quita los que había. Se guardan se abriera como se abriera la
sesión, siempre que esté ligada a la tarea.

Sin criterios aceptados no se propone código: la tarjeta vuelve al agente con el motivo y
`code_start` responde `criteria_not_agreed`. Quedan fuera las tareas de tipo `hacer` y el código que
el usuario ordena en ese turno (`user_ordered`). La tarjeta lleva `cwd`, la carpeta donde se
trabaja: se muestra en ella y manda sobre la `ruta` de la ficha, que puede faltar.

## Una sesión por tarea

`task start`, `acp_create_session` con `task` y el botón «Crear sesión» llegan al mismo sitio: la
sesión de la tarea, que se abre la primera vez y después se devuelve (`existed`). Una sesión ligada
a mano a una tarea que no tenía pasa a ser la suya. `acp_send` con esa tarea a otra sesión responde
`use_task_session`. Solo un flujo que pidió el usuario abre las de sus etapas, que se ven dentro de
la tarea. Toda apertura pasa por `open_session` (`eurus/code_agents/ops.py`).

### El modelo se elige con el usuario

No hay modelos por tipo de tarea ni en el código ni en los ajustes. La sesión se abre sin mensaje,
se lee la lista que ofrece su agente en ese momento y, si hay más de uno, espera (`needs_model`,
con `models` y `current`). Eurus propone uno con su motivo; se confirma hablando o en el selector, y
`task start` con `model` lo aplica y envía el primer mensaje. En pantalla la propuesta la hace el
modelo de la voz con la tarea y la lista. Con un modelo ya nombrado no se pregunta. Uno que el
agente no ofrece se dice siempre (`model_unavailable`), y la sesión sigue esperando.

### Una sola aprobación

1. El análisis termina con una tarjeta `review` que lleva los criterios, el encargo (`handoff`),
   el modelo propuesto para el código (`model`, `model_reason`) y la dificultad (`level`). Antes
   tienen que estar escritos `resumen.md` y `plan.md` (o el cambio de OpenSpec); si no, vuelve al
   agente, y aprobar por partes responde `documents_missing`.
2. Eurus guarda la huella de los documentos enteros **al mostrarla**. Ofrece «Aprobar y empezar»,
   «Aprobar y dejar para después» y «Cambiar algo», con un selector de modelo.
3. Aprobar guarda plan y criterios y empieza el código, sin otra tarjeta. Si los documentos
   cambiaron desde que se mostró, no empieza y se vuelve a pedir.
4. Con el plan aprobado y sin cambios, una tarjeta `code` del agente o un `code_start` empiezan sin
   preguntar. Si el encargo señala un documento que no es de la tarea, sí se pregunta.
5. Aceptar la última parte en la revisión por partes no empieza nada: aparece «Empezar el código»
   (`program`). Por voz, `approve_rest` con `start: true` si el usuario ya dijo que siguiera.

Solo responde el usuario: Eurus no aprueba nada por su cuenta.

### Del análisis al código

Lo hace el host (`to_code`, [acp.md](acp.md)) en la misma sesión: compacta la conversación con el
`/compact` del agente, lo relanza sin la protección, pone el modelo elegido y envía el encargo con
las rutas del plan y del contexto. Exige el plan aprobado y ninguna pregunta abierta. `code_start` y
«Empezar el código» responden enseguida (`starting`); si algo falla, la sesión sigue en análisis y
protegida, llega un aviso y el encargo se conserva. Trabaja en una copia aparte si la carpeta es de
un repositorio git, y si no en la propia carpeta.

### Datos por etapa

`stages.analysis` y `stages.code` de `estado.json`: `level`, `proposed` y `reason`, `model`,
`chosen_by`, `tokens` (`input`, `output`, `cacheRead`, `cacheWrite`), `seconds`, `corrections` y
`result`. Sin `tokens`, el agente no los informa: se muestra «sin dato», nunca cero. `seconds`
incluye lo que el turno esperó un permiso. Solo se guardan y se ven en la tarea; nada decide con
ellos.

### Avance en vivo

| Estado (`state`) | En el archivo | Qué significa |
|---|---|---|
| `open` | `- [ ]` | Pendiente |
| `claimed` | `· por validar` | El agente dice que está; nadie lo ha comprobado |
| `validated` | `- [x] … · validado: comando`, `juez` o `usuario` | Comprobado; es el único que lleva tic |

1. El encargo lleva los criterios numerados por su lugar en el checklist, sin los del usuario, y
   pide escribir `Criterio N: hecho` en su propia línea al terminar cada uno.
2. El host ve la marca mientras el agente escribe (evento `criterion`, [acp.md](acp.md)): el
   criterio pasa a `claimed` y se ejecuta su comando. Si pasa, queda validado; si falla, sigue por
   validar, porque el agente aún trabaja. La marca no se lee en voz alta.
3. Al acabar cada turno de código se ejecutan todos los comandos aceptados, también los ya
   validados por comando, de uno en uno por tarea y sin juez. Lo que falla se reabre.
4. Si quedan criterios sin marcar ni validar, vuelven una vez a la sesión de código; si aun así
   faltan, se avisa al usuario. Un flujo en marcha no los devuelve: decide su juez.
5. Lo que no pasa vuelve a esa sesión para que lo corrija; tras tres intentos seguidos se avisa al
   usuario. El resultado de una sesión de código aparte (de antes, o de un flujo) llega a la de la
   tarea en un solo mensaje. Si el proceso muere durante las comprobaciones, la siguiente llamada
   las repite.

Los comandos corren en la carpeta de la sesión de código (su copia aislada, si la tiene). Los
criterios del usuario nunca se marcan solos, ni al completar la tarea.

### Cierre desde el chat

Cuando no hay código ni flujo en marcha y no queda ningún criterio automático, se ejecutan otra vez
todos los comandos (el repaso del último turno vale si los incluyó todos). Si todos pasan, sale una
tarjeta con cuántos van y los que faltan, todos del usuario: «Completar la tarea» o «Todavía no». Si
algo falla, se reabre y la tarjeta no sale. Sale una vez por estado del checklist; si nadie la
responde, puede volver. No sale si aún no hubo trabajo, y aceptarla no corta código en marcha.

### Comprobar al terminar una etapa

Cuando la sesión de tarea acaba un turno con «Estado: listo» se comprueba el checklist. Lo que
falla vuelve al agente con el final de la salida y no se llama al juez; un comando que no existe
detiene la tarea y pide corregir el punto.

Solo se ejecutan los comandos que estaban en la tarjeta que el usuario aceptó; mientras no
haya análisis aprobado ni código, sin poder escribir en el proyecto. El juez (`tasks.judge`) se llama al cierre, no
aprueba nada si falla y al tercer rechazo pregunta al usuario.

## El trabajo queda en una tarea

Lo que tiene algo de complejidad o es de un proyecto se hace dentro de una tarea, salvo que se elija una sesión suelta. `acp_create_session`
con mensaje y `acp_send` piden `task`; sin ella, y si la sesión no está ligada, responden
`task_required` con las tareas abiertas. `task: "none"` vale siempre (una sesión suelta es legítima); no la piden
las preguntas cortas (`waitForResponse`) ni las respuestas (`purpose: answer`). `code_start` la pide
igual cuando `cwd` es de un proyecto. La ruta del proyecto es la `ruta` de su ficha.

Un flujo (`flow_run`) siempre va en una tarea, con o sin proyecto: pide `task` (`task_required` con las
abiertas) y guarda su ejecución en `runs` de `estado.json`; sus sesiones cuentan como de la tarea y
completarla cancela la ejecución si sigue activa.

Una tarea sin sesión empieza en una nueva: `acp_send` a una sesión con conversación que no es de
la tarea responde `new_session_preferred`, salvo `reuse: true` (cuando esa sesión ya tiene casi todo
el contexto).

Las sesiones ligadas se guardan en `estado.json` (`sessions`, con su conversación para retomarla).
Cada turno terminado añade a `avance.md` la fecha, la sesión y el principio de la respuesta, y a
`files` los archivos que git marca como cambiados desde que se ligó. Al terminar un trabajo de un
proyecto con tareas abiertas, el aviso de la sesión las lleva y Eurus propone completar las cubiertas
(un solo aviso; ninguno si se pidió en el panel o en pantalla); nunca las completa solo. `taskAction` `link` (`ref`, `session`) liga una sesión abierta a mano.

Cada tarea lleva su contexto en `contexto.md` (`detail`) y las rutas de los archivos que le dan
contexto (`files`). `task add` de Eurus exige `detail` (`detail_required`), salvo en el turno del
usuario: ahí, sin `detail`, se guarda lo que dijo. La app no lo pide, y se completa en la vista de
la tarea. La sesión que se liga a la tarea recibe esas rutas.

Completar o descartar termina sus sesiones: desaparecen de la lista. Un worktree con cambios se
conserva y la conversación queda en `estado.json` para retomarla.

## Anotar sin parar

- **Por voz** («anota…», «que no se me olvide…»): un solo `task add`, sin `list` antes ni preguntas.
  La propia tool busca en esa ficha: si una abierta tiene un título parecido, no la agrega y responde
  `similar_task` con ellas (`matches`); `new: true` la agrega igual. Parecido es `alike` de
  `application/capability_index.py`, el mismo criterio de los scripts con el mismo propósito: al
  menos la mitad de las palabras en común.
- **Por escrito**, en el escritorio: ⌥⌘T desde cualquier app, «Archivo › Nueva tarea» o `/tarea`.
  Va directo por `taskAction` `add`, sin pasar por el modelo ni cortar la llamada, a la ficha activa
  (`active` de `taskList`) o a la que se elija. Por aquí no se busca ninguna parecida.

## Tools de Eurus

- `task`: `list`, `show`, `add`, `update`, `complete`, `discard`, `reopen`, `start`, `check`,
  `link`, `check_point`, `review_part`, `approve_rest`, `program`. `list` acepta `query`,
  `project` y `done`. Llega siempre entera, con `total`; `list`, `show` y `check` solo omiten los
  campos vacíos (`null`, `false`, listas vacías). En el historial, una consulta ya dicha
  o sustituida por otra más nueva queda como una línea de índice (`index_told` en
  `eurus/agent/tool_search.py`; igual con `acp_session` `list`; ver
  [long-results.md](long-results.md)). El RPC `taskList` no cambia: las ventanas reciben todos los campos.
- `code_start`: empieza el código con un encargo (`order`, `objective`, `validation`; `files`,
  `decisions` y un `context_file` opcionales) y, si se eligió, `model`. Con tarea, en su sesión;
  sin ella, un cambio pequeño abre una propia. Si no hay plan aprobado ni una orden del usuario en
  ese turno, pregunta con una tarjeta: Aceptar, Rechazar o Dejar para después. La sesión termina con un bloque `eurus-result`; sin él, el resultado llega
  marcado «sin validar».

Completar o descartar valen de palabra en el turno del usuario, aunque Eurus haya dicho algo antes
de usar la tool. Fuera de su turno sale una tarjeta Aceptar/Rechazar (`asked`): como globo en el
chat si está a la vista, y si no (vista compacta, ventana oculta o mapa) en la ventana emergente.

## RPC y atributo

| RPC | Entrada | Respuesta |
|---|---|---|
| `taskList` | `done`, `query` | `{tasks, projects, active}` (`active`: la ficha en uso o `null`; cada tarea con `criteria: {validated, total}` si los tiene; `projects`: dónde se puede agregar, `general` primero) |
| `taskGet` | `ref` | La tarea con etapa, checklist, documentos, partes y `stages`; con código aplazado, `codeModels`, `codeModel` y `codeModelReason`; mientras espera el modelo, `needsModel`, `models`, `current`, `proposed` y `reason` (también en `taskList`) |
| `taskAction` | `action`, `ref` y lo de cada acción (`start` y `program` admiten `model`) | `{ok, task, …}` o `{ok: false, code}` |

El atributo `eurus.tasks` (`{"rev", "waiting"}`) cambia con cada modificación, también las
hechas a mano: el cliente vuelve a pedir la lista.

## Errores

| Código | Cuándo |
|---|---|
| `unknown_task` | Nada coincide |
| `ambiguous` | Varias coinciden; vienen en `matches` |
| `similar_task` | `add` de Eurus: ya hay abiertas que se parecen; vienen en `matches` |
| `already_done` | Está en `hechas.md` |
| `busy` | Su sesión trabaja; `stop: true` la detiene |
| `unknown_part` / `stale_review` | La parte no existe, o el documento cambió |
| `invalid_value` | Acción, fecha o índice que no valen |
| `invalid_handoff` | Falta algo del encargo (`missing`) |
| `analysis_not_approved` | La tarea aún no tiene el análisis aprobado |
| `criteria_not_agreed` | El usuario aún no aceptó los criterios de la tarea |
| `needs_model` / `model_unavailable` | Falta elegir el modelo, o el elegido no está: vienen los que hay (`models`) |
| `documents_missing` | Falta escribir el plan o el resumen |
| `waiting_answer` | Su sesión tiene una pregunta abierta |
| `other_agent` | Su sesión es de otro perfil |
| `needs_confirmation` / `not_ordered` | Falta el sí del usuario: una orden de código, o completar o descartar |
| `task_confine_unavailable` | No hay `sandbox-exec`: la sesión de tarea no se abre |

## Ajustes

`tasks.max_active` (sesiones de tarea trabajando a la vez, 0 sin límite) y `tasks.judge`. Se
aplican sin reiniciar. Un `tasks.models` de antes se ignora.

## Modelos y juez (comparación, 2026-12-23)

Tareas de código reales y pequeñas, 3 repeticiones cada una, con una comprobación que el modelo no
ve (errata en un menú; fallo de login; caché LRU con caducidad). Claude Code con la suscripción;
el coste es el equivalente que informa la CLI.

| Nivel  | Modelo     | Cumple | Tiempo | Salida (tokens) | Coste  |
|--------|------------|--------|--------|-----------------|--------|
| light  | Haiku 5.5  | 3/3    | 7 s    | 412             | $0,001 |
| light  | Sonnet 5.6 | 3/3    | 9 s    | 383             | $0,020 |
| light  | Opus 5.6   | 3/3    | 10 s   | 410             | $0,040 |
| medium | Haiku 5.5  | 3/3    | 9 s    | 901             | $0,002 |
| medium | Sonnet 5.6 | 3/3    | 11 s   | 662             | $0,022 |
| medium | Opus 5.6   | 3/3    | 11 s   | 744             | $0,046 |
| high   | Haiku 5.5  | 3/3    | 16 s   | 2414            | $0,003 |
| high   | Sonnet 5.6 | 3/3    | 13 s   | 1204            | $0,030 |
| high   | Opus 5.6   | 3/3    | 16 s   | 1511            | $0,066 |

Juez (seis puntos con respuesta conocida, una pasada):

| Modelo     | Aciertos | Aprobó de más | Tiempo | Coste (6 puntos) |
|------------|----------|---------------|--------|------------------|
| Haiku 5.5  | 5/6      | 0             | 2 s    | $0,002           |
| Sonnet 5.6 | 6/6      | 0             | 3 s    | $0,007 – $0,023  |
| Opus 5.6   | 6/6      | 0             | 3 s    | $0,046           |

Son datos, no una asignación: estas tareas son demasiado pequeñas para separar los modelos en
calidad, y el modelo se elige en cada una.

Un comando del checklist que el usuario no ha aceptado (nuevo o cambiado por el agente) no se
ejecuta: la sesión queda en pausa con una tarjeta `plan` que lista los comandos, y al aceptarla se
comprueban. Sin `project`, una tarea que crea Eurus va a la ficha activa; `general` si no hay.
