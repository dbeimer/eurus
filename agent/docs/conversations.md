# Conversaciones

Ventana del cliente con el historial: las conversaciones guardadas de Eurus, el detalle de una
y el botón para retomarla. Es historia, no el contexto en vivo: lo que la conversación actual
tiene cargado (prompt, herramientas) es [context-view.md](context-view.md).

- Datos: un archivo por conversación, `storage/conversations/<id>.md`, escrito por
  `eurus/application/context_files.py` ([conversation-resume.md](conversation-resume.md)).
- RPC: `eurus/adapters/livekit/conversation_history.py` (`register`), enlazado en el worker.
  No hay eventos: el cliente pide la lista al abrir, al enfocar la ventana y tras retomar.

## RPC (cliente → Eurus)

| Método | Payload | Respuesta |
|---|---|---|
| `conversationList` | `{}` | `{"ok": true, "conversations": [{id, at, summary, events, current}]}`, de la más reciente a la más antigua; `at` en segundos epoch, `summary` recortado a 200 caracteres, `events` el número de líneas. |
| `conversationRead` | `{id}` | `{"ok": true, id, at, current, summary, events}` con el resumen completo y `events` como lista de líneas `HH:MM tipo: detalle`; `not_found` si no existe. |
| `conversationResume` | `{id}` | `{"ok", "code"}`: `resumed`, `unchanged` (ya es la actual), `not_found` o el código del reinicio que falló. |

## Retomar

`conversationResume` cierra la conversación actual como un reinicio (con su resumen), sigue
escribiendo en el archivo elegido, pone ese archivo en el contexto del modelo y Eurus lo
presenta. No reabre ventanas ni sesiones. La respuesta puede tardar más que el RPC; el cliente
vuelve a pedir la lista y mira `current`.
