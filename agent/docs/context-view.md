# Contexto en vivo

Ventana del cliente que muestra el contexto real de la conversación: las herramientas de la
sesión (con su interruptor), el prompt publicado por capas y bloques, los adjuntos e imágenes y
un registro con hora por evento. Es la conversación actual; las guardadas son otra ventana
([conversations.md](conversations.md)).
Eurus empuja cada cambio por RPC; no hay sondeo.

- Código: `eurus/adapters/livekit/context_view.py` (`ContextView`), enlazado a un cliente en
  `worker._attach_client_tools` y creado en `bootstrap/local.open_runtime`.
- Se activa solo si el manifiesto declara el tipo de ventana `context` (la abre `client_window`
  con `show` y `context`; un cliente antiguo, con `client_context_show`). Sin él no se envía
  ningún RPC.

## Eventos (Eurus → cliente)

RPC `contextEvent`, payload `{"event", "at", "payload"}` (`at` en ISO 8601 UTC), en el orden en
que ocurren:

| `event` | `payload` |
|---|---|
| `PROMPT_BUILT` | `{text, cause, notes, blocks}`; cada bloque `{name, layer, source, used, cap, start, end}`: `layer` es `stable` o `volatile`, `used`/`cap` (caracteres) solo en `USER` y `MEMORY`, `text[start:end]` es el texto del bloque. Solo se emite si el texto cambió. |
| `CONTEXT_ATTACHED` | `{kind: "image" \| "file", source, bytes?}`, sin contenido. |
| `TOOL_CONTEXT` | `{active, search, tools, added, removed, tools_added, tools_removed, cause}`; `search`: la búsqueda de tools está encendida. `tools` son todas las herramientas de la sesión, `[{name, on, off, direct, server, contexts}]`: `on` publicada ahora, `off` apagada por el usuario, `direct` publicada siempre con la búsqueda (`tool_search.core`; si no, la encuentra la búsqueda), `server` el servidor MCP del que viene (null si no es de MCP; la app agrupa por él), `contexts` los contextos que la publican (vacío: general). Se emite cuando cambian los contextos activos, las herramientas publicadas, las apagadas o las directas. `toolSet` con `{names, direct}` (en vez de `enabled`) pone o quita herramientas de `tool_search.core` y lo guarda en los overrides, como Ajustes. |
| `SKILLS` | `{skills, change, skill}`; `skills` son todas, `[{name, category, description, loaded, off}]`: `loaded` leída con `skill_view` en esta conversación, `off` apagada por el usuario. `change` dice qué pasó con `skill` (`SKILL_LOADED`, `SKILL_CREATED`, `SKILL_EDITED`, `SKILL_DELETED`, `SKILL_ON`, `SKILL_OFF`; vacío al reiniciar la conversación y en el snapshot). |
| `MEMORY_UPDATED` | `{target, action, content?}`; `target`: `user`, `memory`, `archive`, `vocabulary` o `note` ([memory.md](memory.md)). |
| `CONVERSATION_RESET` | `{}`; el cliente vacía los adjuntos y conserva el registro. |

## Partes

Un mensaje de más de 12000 bytes se envía como partes numeradas, nunca recortado:
`{"id", "index", "count", "part"}`. El cliente junta las `count` partes del mismo `id` por
`index` y el resultado es el JSON `{event, at, payload}` (escapado a ASCII).

## Snapshot

Al abrirse, el cliente llama al RPC `contextSnapshot` (sin payload). Eurus responde
`{"ok": true}` y reenvía por `contextEvent`, con `"replay": true`, el último `PROMPT_BUILT`, el
último `TOOL_CONTEXT` (las herramientas activas), un `SKILLS`, un `TOOL_GROUPS` y un `CONTEXT_ATTACHED` por cada
adjunto de la conversación. Los mensajes `replay` no añaden línea al registro, que empieza
vacío.

## Encender y apagar herramientas

RPC `toolSet` `{name, enabled}` → `{"ok", "code"}` (`set` o `not_found`). Una herramienta apagada
no se publica aunque su contexto esté activo; la lista se guarda en `storage/tools_off.json` y
vale para las sesiones siguientes. Eurus responde además con un `TOOL_CONTEXT` nuevo. Con
`{names, enabled}` en vez de `name` cambia varias a la vez (un grupo entero), con una sola
reconstrucción; la respuesta lleva `names`, las que eran herramientas de la sesión.

## Grupos de herramientas

Los grupos son del usuario y solo ordenan la lista; no cambian lo que se publica. Una herramienta
está en un grupo como mucho. RPC `toolGroups`: sin `op` → `{"ok", "groups", "history"}`; con un
cambio → `{"ok", "groups"}`. Cambios: `{op: "create", group}`, `{op: "rename", group, to}`,
`{op: "delete", group}` (sus herramientas quedan sin grupo) y `{op: "move", tool, group?, index?}`
(sin `group`, sin grupo; `index`, su puesto en el grupo). `groups` es `[{name, tools}]` en orden.
Se guardan en `storage/tool_groups.json` y cada cambio se añade, con `at`, a
`storage/tool_groups.jsonl` (el registro). Tras un cambio Eurus envía `TOOL_GROUPS`
`{groups, history}` (los últimos 50 cambios) a la ventana. Encender o apagar un grupo es un
`toolSet` con `names`.

## Encender y apagar skills

RPC `skillSet` `{name, enabled}` → `{"ok", "code"}` (`set` o `not_found`); `name` es la carpeta
de la skill. Una skill apagada sale del índice del prompt y de `skills_list`, y `skill_view` no
la carga; la lista se guarda en `storage/skills_off.json` y vale para las sesiones siguientes.
Eurus reconstruye el prompt y responde con un `SKILLS` nuevo.
