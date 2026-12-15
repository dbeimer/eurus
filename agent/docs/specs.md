# Specs de OpenSpec

La ventana «Specs» del cliente de escritorio es la dueña de los specs: recibe la carpeta de un
proyecto, encuentra sus árboles `openspec/` y los lista con la CLI de OpenSpec (`openspec list`,
`list --archived`, `list --specs`, `instructions apply`). Eurus no lee los árboles ni ejecuta la
CLI: consulta a la ventana por las tools del cliente y sabe qué mira el usuario por el estado
compartido. Contratos en `openspec/changes/add-spec-window/` del workspace.

## Tools del cliente

Cuando el manifiesto del cliente declara el espacio `specs`, Eurus recibe estas tools (y la
guía `## Specs (OpenSpec)` en sus instrucciones):

| Tool del modelo | RPC en el cliente | Qué devuelve |
|---|---|---|
| `client_specs_list {root?, include_archived?}` | `listSpecs` | Texto compacto por árbol: `<proyecto>/<árbol>: N active, M archived, K specs`, una línea por cambio (`nombre estado hechas/total created fecha`), specs con su número de requisitos y, si se pide, los archivados. |
| `client_specs_view {change?, artifact?, spec?, tree?, root?}` | `viewSpecs` | `{ok, title, text}`; con `artifact: tasks` añade `tasks: [{id, text, done}]` con los ids de `tasks.md`. Errores `{ok: false, code, detail}` (`change-not-found`, `change-ambiguous`, `spec-not-found`, `artifact-invalid`, `artifact-not-found`, `ambiguous-target`, `missing-change`, `root-invalid`, `unreadable`). |
| `client_specs_show {root?}` | `showSpecs` | Abre o trae al frente la ventana. |

Sin `root`, el cliente usa la pestaña activa de la ventana. Una respuesta que no cabe en un
RPC de LiveKit (15 KiB) llega como vale `{ok, chunks, count}` que `client_tools.call_long`
canjea con `rpcChunk {id, index}`; lo que supera 4000 caracteres pasa por `offload` y el
modelo lo lee con `recall` (ver `docs/long-results.md`).

Marcar tareas no es cosa de Eurus: lo hace el agente de código en `tasks.md` cuando el usuario
lo pide.

## Estado compartido

La ventana publica en el atributo de participante `eurus.state.specs` un JSON
`{root, project, updatedAt}` en cuanto hay una pestaña activa y le añade
`{tree, change | spec, artifact, status, done, total}` con la selección. Lo actualiza al
cambiar de selección, de pestaña o de artefacto, y cuando el disco cambia; lo vuelve a publicar
al (re)conectarse a la sala y lo deja vacío al cerrarse. El token del cliente necesita el
permiso `canUpdateOwnMetadata`; sin él el servidor rechaza el atributo en silencio.

Eurus lo lee al conectarse el cliente y en cada cambio (`participant_attributes_changed`) y lo
guarda en memoria. No lo añade al prompt ni a los turnos: el modelo lo consulta con la tool
nativa `specs_focus` cuando lo necesita, que devuelve los campos del foco y una línea:

- con selección: `Foco en specs: <proyecto>/<árbol>/<cambio o spec> · <artefacto> ·
  <hechas>/<total> (<estado>)`;
- sin selección: `Foco en specs: proyecto <nombre> (sin selección)`.

Sin atributo o sin cliente, `specs_focus` responde que no hay foco. Cada cambio de foco se
registra en el log como `Specs focus | participant, root, target`.

## Frases de ejemplo

- «¿Qué cambios hay en curso?» → `client_specs_list`.
- «¿Cómo va el del cubo de contexto?» → `client_specs_list`, respuesta con estado y progreso.
- «¿Qué estoy mirando?» → `specs_focus`.
- «Enséñame la propuesta de add-spec-window» → `client_specs_view`, resumen por voz.
- «¿Qué tarea sigue?» → `client_specs_view` con `tasks`.
- «Que el agente haga la siguiente tarea» → nombra la tarea, espera confirmación y crea la
  sesión de código en la carpeta que contiene el árbol.

## Límites

Eurus no crea, edita, valida, archiva ni marca nada: eso lo hace el agente de código con
`opsx:*`. Sin ventana de specs abierta, `client_specs_list` sin `root` responde que no hay
proyecto. Solo esquema `spec-driven`. El cliente necesita `openspec` en el PATH.

## Contextos de herramientas

`client_specs_list`, `client_specs_view` y `client_specs_show` son generales: no pertenecen a
ningún contexto de [tool-contexts](tool-contexts.md).
