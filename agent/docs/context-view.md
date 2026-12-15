# Contexto en vivo

Ventana de solo lectura del cliente que muestra el contexto real de la conversación: el prompt
publicado por capas y bloques, los adjuntos e imágenes y un registro con hora por evento.
Eurus empuja cada cambio por RPC; no hay sondeo.

- Código: `eurus/adapters/livekit/context_view.py` (`ContextView`), enlazado a un cliente en
  `worker._attach_client_tools` y creado en `bootstrap/local.open_runtime`.
- Se activa solo si el manifiesto declara la tool `context.show` (`client_context_show`, RPC
  `showContext`, abre la ventana). Sin ella no se envía ningún RPC.

## Eventos (Eurus → cliente)

RPC `contextEvent`, payload `{"event", "at", "payload"}` (`at` en ISO 8601 UTC), en el orden en
que ocurren:

| `event` | `payload` |
|---|---|
| `PROMPT_BUILT` | `{text, cause, notes, blocks}`; cada bloque `{name, layer, source, used, cap, start, end}`: `layer` es `stable` o `volatile`, `used`/`cap` (caracteres) solo en `USER` y `MEMORY`, `text[start:end]` es el texto del bloque. Solo se emite si el texto cambió. |
| `CONTEXT_ATTACHED` | `{kind: "image" \| "file", source, bytes?}`, sin contenido. |
| `TOOL_CONTEXT` | `{active, added, removed, tools_added, tools_removed, cause}`. |
| `MEMORY_UPDATED` | `{target, action, content?}`. |
| `CONVERSATION_RESET` | `{}`; el cliente vacía los adjuntos y conserva el registro. |

## Partes

Un mensaje de más de 12000 bytes se envía como partes numeradas, nunca recortado:
`{"id", "index", "count", "part"}`. El cliente junta las `count` partes del mismo `id` por
`index` y el resultado es el JSON `{event, at, payload}` (escapado a ASCII).

## Snapshot

Al abrirse, el cliente llama al RPC `contextSnapshot` (sin payload). Eurus responde
`{"ok": true}` y reenvía por `contextEvent`, con `"replay": true`, el último `PROMPT_BUILT` y un
`CONTEXT_ATTACHED` por cada adjunto de la conversación. Los mensajes `replay` no añaden línea al
registro, que empieza vacío.
