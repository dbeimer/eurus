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
| `sesion` | Sesión de tarea en el host ACP |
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
| `plan.md` | El agente; se revisa por partes (cada `##`) |
| `checklist.md` | El agente; las marcas «validado» las pone Eurus |
| `avance.md` | Solo Eurus: lo que dijo cada turno |
| `estado.json` | Solo Eurus: cola, propuesta, partes aceptadas, comandos aceptados |

Un punto de `checklist.md` es una casilla; con ``· comprobar: `orden` `` lo valida un comando,
con `· lo compruebas tú` solo el usuario y sin nada el juez:

```markdown
- [ ] Las pruebas del login pasan · comprobar: `pytest tests/test_login.py`
- [ ] Explica la causa del fallo
- [ ] Entra con tu cuenta · lo compruebas tú
```

Cuando la sesión de tarea acaba un turno con «Estado: listo» se comprueba el checklist. Lo que
falla vuelve al agente con el final de la salida y no se llama al juez; un comando que no existe
detiene la tarea y pide corregir el punto.

Solo se ejecutan los comandos que estaban en la tarjeta de plan que el usuario aceptó; durante
el análisis, sin poder escribir en el proyecto. El juez (`tasks.judge`) se llama al cierre, no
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

Una tarea nueva empieza en una sesión nueva: `acp_send` a una sesión con conversación que no es de
la tarea responde `new_session_preferred`, salvo `reuse: true` (cuando esa sesión ya tiene casi todo
el contexto).

Las sesiones ligadas se guardan en `estado.json` (`sessions`, con su conversación para retomarla).
Cada turno terminado añade a `avance.md` la fecha, la sesión y el principio de la respuesta, y a
`files` los archivos que git marca como cambiados desde que se ligó. Al terminar un trabajo de un
proyecto con tareas abiertas, Eurus las cruza y propone completar las cubiertas; nunca las completa
solo. `taskAction` `link` (`ref`, `session`) liga una sesión abierta a mano.

Cada tarea lleva su contexto en `contexto.md` (`detail`) y las rutas de los archivos que le dan
contexto (`files`). `task add` de Eurus exige `detail` (`detail_required`); el «+» de la app no, y se
completa en la vista de la tarea. La sesión que se liga a la tarea recibe esas rutas.

Completar o descartar termina sus sesiones: desaparecen de la lista. Un worktree con cambios se
conserva y la conversación queda en `estado.json` para retomarla.

## Tools de Eurus

- `task`: `list`, `show`, `add`, `update`, `complete`, `discard`, `reopen`, `start`, `check`,
  `link`, `check_point`, `review_part`, `approve_rest`, `program`.
- `code_start`: abre una sesión de código limpia, en su worktree, con solo el encargo
  (`order`, `objective`, `validation`; `files`, `decisions` y un `context_file` opcionales).
  Sin una orden del usuario en ese turno, pregunta con una tarjeta: Aceptar, Rechazar o Dejar
  para después. La sesión termina con un bloque `eurus-result`; sin él, el resultado llega
  marcado «sin validar».

Completar o descartar valen de palabra en el turno del usuario, aunque Eurus haya dicho algo antes
de usar la tool. Fuera de su turno sale una tarjeta Aceptar/Rechazar (`asked`): como globo en el
chat si está a la vista, y si no (vista compacta, ventana oculta o mapa) en la ventana emergente.

## RPC y atributo

| RPC | Entrada | Respuesta |
|---|---|---|
| `taskList` | `done`, `query` | `{tasks, projects}` (`projects`: dónde se puede agregar, `general` primero) |
| `taskGet` | `ref` | La tarea con etapa, checklist, documentos y partes |
| `taskAction` | `action`, `ref` y lo de cada acción | `{ok, task, …}` o `{ok: false, code}` |

El atributo `eurus.tasks` (`{"rev", "waiting"}`) cambia con cada modificación, también las
hechas a mano: el cliente vuelve a pedir la lista.

## Errores

| Código | Cuándo |
|---|---|
| `unknown_task` | Nada coincide |
| `ambiguous` | Varias coinciden; vienen en `matches` |
| `already_done` | Está en `hechas.md` |
| `busy` | Su sesión trabaja; `stop: true` la detiene |
| `unknown_part` / `stale_review` | La parte no existe, o el documento cambió |
| `invalid_value` | Acción, fecha o índice que no valen |
| `invalid_handoff` | Falta algo del encargo (`missing`) |
| `analysis_not_approved` | La tarea aún no tiene el análisis aprobado |
| `needs_confirmation` / `not_ordered` | Falta el sí del usuario: una orden de código, o completar o descartar |
| `task_confine_unavailable` | No hay `sandbox-exec`: la sesión de tarea no se abre |

## Ajustes

`tasks.max_active` (sesiones de tarea trabajando a la vez, 0 sin límite),
`tasks.models.light|medium|high` y `tasks.judge`. Se aplican sin reiniciar.

## Modelos por nivel y juez (comparación, 2026-12-23)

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

Propuesta, sin aplicar: `light` Haiku, `medium` Sonnet, `high` Opus y juez Sonnet. Estas tareas
son demasiado pequeñas para separar los modelos en calidad: `high` en Opus es por prudencia, no
porque la tabla lo demuestre.

Un comando del checklist que el usuario no ha aceptado (nuevo o cambiado por el agente) no se
ejecuta: la sesión queda en pausa con una tarjeta `plan` que lista los comandos, y al aceptarla se
comprueban. Sin `project`, una tarea que crea Eurus va a la ficha activa; `general` si no hay.
