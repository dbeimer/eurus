# Ventanas de diseño (lienzo 2D)

Una ventana «Diseño» muestra un diagrama de arquitectura de Excalidraw con su aspecto nativo,
dentro del marco de Eurus. El usuario dibuja con el mouse; Eurus lee y edita la misma escena con
las tools `client_canvas_*`, y consulta qué señala, selecciona y cambió el usuario cuando lo necesita.
Change de origen: `openspec/changes/add-architecture-canvas`.

- Escritorio:
  - `src/windows/CanvasWindow.tsx`: ventana, guardado, recarga, enlaces y foco;
  - `src/components/canvas/`: `model.ts`, `syntax.ts`, `ops.ts` y `diff.ts`, con sus `*.check.ts`;
  - `src-tauri/src/app/canvas.rs`: carpeta, archivo, escritura atómica y apertura de referencias.
- Eurus: `CANVAS_GUIDANCE` en `agent/guidance.py`.

## Archivo

Un `.excalidraw` normal: se abre también en excalidraw.com. Cada elemento puede llevar en
`customData.eurus` lo que Eurus necesita:

```json
{"id": "api", "kind": "servicio", "ref": "file:src/api/main.py#L1-80"}
```

- `id`: legible y único; es el que usan la sintaxis corta y las tools.
- `kind`: abierto. De partida: servicio, base_de_datos, cola, cliente, externo, nota, grupo,
  cache y almacenamiento.
- `ref`: lo que el elemento representa. Puede ser:
  - `file:<ruta>#L<a>-<b>` o `dir:<ruta>`, relativas a la raíz del repo del diagrama;
  - `sim:<escena>#<objeto>`, una pieza del espacio 3D;
  - `canvas:<id>`, otro elemento;
  - una URL `http(s)`.

  Se refleja en el `link` nativo (`eurus:<ref>`, o la URL tal cual). Al abrir el enlace, un
  archivo se abre en una ventana de texto y una carpeta en Finder. Las referencias rotas se
  marcan en rojo.

**Ubicación.** `client_canvas_show` con `name` crea el archivo en la carpeta de diagramas:

- con repo (el `cwd` de la sesión de código activa o de la última), `<raíz git>/docs/diagramas/`,
  o `doc/diagramas/` si solo existe `doc/`;
- sin repo, `~/Documents/Eurus/lienzos/`, configurable con `canvasFolder` en los ajustes.

**Guardado.** La ventana guarda 300 ms después de cada cambio, solo si cambió la versión de la
escena, y de forma atómica. Si el archivo cambia en disco, la escena se recarga sin entrar en el
historial.

## Sintaxis corta

Parecida a Mermaid. La escribe `client_canvas_write` y la devuelve `client_canvas_get_context`:

```
flowchart LR
  api[API]:::servicio
  db[(Postgres)]:::base_de_datos
  api -->|SQL| db
  api -.->|evento| cola
%% ref api file:src/api/main.py
-viejo
```

- Formas: `[ ]`, `( )`, `(( ))`, `{ }` y `[( )]`.
- Un id existente se actualiza en su sitio, sin moverse. Las piezas nuevas las coloca
  mermaid-to-excalidraw como un bloque a la derecha.
- Una flecha que toca una pieza existente se crea con `connect`.
- `-id` borra.
- El resumen añade `%% dibujos: <n> trazos, <n> imágenes, <n> textos sueltos`.

## Tools

Todas salvo `show` pertenecen al contexto `canvas` (hay alguna ventana de diseño abierta) y
aceptan `windowId`; si se omite, actúan sobre la ventana de diseño activa. Cada edición es un
paso del deshacer nativo de Excalidraw.

| Tool | Qué hace |
|---|---|
| `client_canvas_show` | abre o crea un diseño (`name` o `path`) |
| `client_canvas_get_context` | resumen, selección, puntero, referencias, diff y `rev` |
| `client_canvas_write` | sintaxis corta |
| `client_canvas_edit` | texto, `kind`, `ref` y colores (sin `ids`: la selección) |
| `client_canvas_select` | `ids` y `mode` (`replace`, `add`, `remove`, `clear`) |
| `client_canvas_move` | `dx`/`dy`, `to` o `align` (`left`, `right`, `top`, `bottom`, `row`, `column`) |
| `client_canvas_connect` | `from[]` → `to[]`, `label` y `style`, sin duplicar; `reconnect` mueve un extremo |
| `client_canvas_disconnect` | por `ids`, por `pairs` o por `nodes` |
| `client_canvas_remove` | borra elementos con sus flechas |
| `client_canvas_history` | `action` (`undo` o `redo`) y `steps` sobre el historial nativo |

Las referencias aceptan el id de Eurus, el id de Excalidraw o el texto visible, sin mayúsculas
ni tildes. Los errores devuelven `{ok:false, code}`:

- `not_found`;
- `ambiguous`, con `candidates`;
- `bad_args`;
- `state_gone`, si no hay ninguna ventana de diseño.

## Foco: `eurus.state.viewer`

La ventana activa publica (≤150 ms, ≤4 KiB) y el cliente lo pone en el atributo:

```json
{"v":1,"window":"content-…","kind":"canvas","doc":"/repo/docs/diagramas/pagos.excalidraw","rev":31,
 "pointer":{"id":"api","label":"API","type":"node","ref":"file:src/api/main.py","at":1794592470123},
 "selection":[{"id":"api","label":"API","type":"node","ref":"file:src/api/main.py"}],
 "selection_count":1,"baseline_rev":27,
 "diff":{"count":2,"text":["añadió nodo CDN (borde_de_red)","desconectó Cola → Worker"]}}
```

- `pointer` es lo que está bajo el cursor. Se mantiene 2 s después de salir de ello.
- La base del `diff` es la escena tras la última edición de Eurus.
- Al cerrar la ventana, el atributo queda vacío.

Eurus no añade el foco a los turnos. Cuando lo necesita, por ejemplo ante «esto» o «¿qué te
parecen los cambios?», llama a `client_canvas_get_context`, que devuelve el puntero, la
selección, las referencias, el `diff` y el resumen del diagrama en ese momento. Eurus no comenta
los cambios por su cuenta.

## Frases de ejemplo

- "Abre un diseño de pagos."
- "Dibuja la arquitectura del servicio de pagos."
- "Enlaza el worker con la carpeta workers."
- "Selecciona la API y el worker" y "muévelos a la derecha".
- "Conecta los tres workers a la cola."
- "Desconecta la API de la base de datos."
- "Descarta los últimos dos cambios."
- Señalando una caja: "¿esto valida los tokens?".
- "¿Qué te parecen los cambios?"
