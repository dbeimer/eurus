# Conversaciones

El historial de Eurus en la barra izquierda de la ventana principal: las conversaciones
guardadas, cada una completa. Un clic vuelve a una tal como estaba, y Eurus la tiene entera en
su contexto. Es historia, no el contexto en vivo: lo que la conversación actual tiene cargado
(prompt, herramientas) es [context-view.md](context-view.md) y la barra derecha.

- Datos: por conversación, `storage/conversations/<id>.md` (título, resumen y eventos) y
  `<id>.jsonl` (los mensajes, `{role, text, at}`), escritos por
  `eurus/application/context_files.py` ([conversation-resume.md](conversation-resume.md)).
- RPC: `eurus/adapters/livekit/conversation_history.py` (`register`), enlazado en el worker.
  No hay eventos: el cliente pide la lista al abrir, al enfocar la ventana y tras volver a una.

## RPC (cliente → Eurus)

| Método | Payload | Respuesta |
|---|---|---|
| `conversationList` | `{}` | `{"ok": true, "conversations": [{id, at, title, summary, events, current}]}`, de la más reciente a la más antigua; `at` en segundos epoch, la hora del último mensaje del usuario (abrir una no la mueve), `title` las primeras palabras del usuario (vacío en las antiguas sin título), `summary` recortado a 200 caracteres, `events` el número de líneas. |
| `conversationRead` | `{id, offset?}` | Por partes, porque una respuesta RPC no pasa de 15 KiB: `{"ok": true, part, next}`. Se concatenan las `part` hasta `next: null` y el texto es un JSON `{id, at, title, summary, events[], current, messages[{role, text, at}]}`. `role` es `user`, `assistant`, `summary` (ahí se compactó) o `tool` (una llamada a una tool, con `tool: {id, name, args, status, output, parent?}`; [tool-events.md](tool-events.md)). `not_found` si no existe. |
| `conversationResume` | `{id}` | `{"ok", "code"}`: `resumed`, `unchanged` (ya es la actual), `not_found` o el código del reinicio que falló. Puede tardar: el cliente espera hasta 60 s. |
| `conversationDelete` | `{id}` | `{"ok", "code"}`: `deleted` (borra su `.md`, su `.jsonl` y lo que el índice de [memory.md](memory.md) tenga de ella), `not_found` o `current` (la actual no se borra). |
| `conversationCompact` | `{}` | `{"ok", "code"}`: `compacted`, `empty` (nada que resumir), `busy` (Eurus está hablando o en un turno), `unsupported` (modelo realtime: no hay con qué resumir) o `failed`. |

## Volver a una conversación

`conversationResume` cierra la actual (sin resumirla: ya está entera en disco), carga en el
contexto del modelo los mensajes de la elegida desde su último resumen de compactación
(máximo `conversation.resume_limit`) y sigue escribiendo en ese mismo archivo. Si son más de 20
(`LONG`), los compacta en cuanto Eurus queda en silencio. Eurus no dice
nada; el cliente lee los mensajes con `conversationRead` y los muestra. Las conversaciones
antiguas sin `.jsonl` entran como antes: su resumen, que el modelo presenta. No reabre
ventanas ni sesiones.

## Compactar

`/compact` en la ventana principal (o `conversationCompact`): el modelo escribe un resumen de la
conversación, que sustituye a los mensajes en su contexto, y se guarda como mensaje `summary`.
La conversación sigue entera en disco y en la ventana.

Por voz («compacta la conversación») es la tool `compact_conversation`: compacta al terminar esa
respuesta, con el mismo resumen, y Eurus dice si pudo. Si está ocupado, se reintenta en el
siguiente silencio.
