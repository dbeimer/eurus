# Eventos de tools para el chat

Eurus envía cada llamada a una de sus tools a los clientes por el *text stream* de LiveKit con el
tema `eurus/tool` (`eurus/adapters/livekit/tool_events.py`). Es un stream y no una RPC para no
tener el límite de 15 KiB: el resultado viaja completo (hasta 4 M caracteres), así el chat puede
mostrar las imágenes, audios y vídeos que devuelve una tool.

Cada mensaje es un JSON:

```json
{"kind": "tool_call", "toolKind": "other", "toolCallId": "call_1", "title": "mcp_x_generate",
 "status": "in_progress | completed | failed | needs_approval | rejected | cancelled", "rawInput": {}, "content": "<salida de la tool>"}
```

- Al empezar llega `in_progress` (sin `content`); al terminar, `completed` o `failed` con `content`.
  Los dos comparten `toolCallId`: el cliente reemplaza la tarjeta.
- Una llamada retenida hasta que el usuario la apruebe ([mcp.md](mcp.md)) llega como
  `needs_approval`, y su desenlace con el mismo `toolCallId`: `in_progress` y luego `completed` o
  `failed` si la aprueba, `rejected` si no, `cancelled` si caduca o se retira. El chat muestra
  «Esperando aprobación» en la misma tarjeta (`ToolStatus.tsx`, también en los paneles ACP).
- No se envía nada mientras la conversación descarta eventos (reinicio).
- Cada llamada terminada se guarda además en la conversación (`context_files.tool`, rol `tool` en
  `storage/conversations/<id>.jsonl`, salida recortada a 20 000 caracteres), así que al volver a
  una conversación sus tarjetas reaparecen (`docs/conversations.md`). Al modelo no vuelven.

**`sources`** no es una tool: son las notas en las que se apoya una respuesta ([notes.md](notes.md)).
Llega por el mismo tema y se guarda igual, con `title: "sources"`, `toolCallId` que empieza por
`sources_` y en `content` un JSON `[{"note", "heading", "text", "link"}]`. El escritorio no la
dibuja como tool, sino como la línea de fuentes al final del mensaje (`lib/sources.ts`), y de
Obsidian solo abre enlaces `obsidian://open?`.

**`routine`** tampoco: es la ejecución de la que viene un aviso de una [rutina](routines.md). Sale al
decirlo, también dentro del resumen, con `title: "routine"`, `toolCallId` `routine_<id>_<at>` y en
`content` `{"id", "name", "at"}` más `session` y `profile`, o `fix` (`mcp` o `routines`: qué sección
de Ajustes lo arregla) si falló antes de tener sesión. El escritorio lo dibuja como una línea al
final del mensaje (`lib/routines.ts`, `lib/openRun.ts`).

Escritorio: `useLiveKit.ts` lo trata igual que la RPC `acpBrainEvent`; `MessageBubble` agrupa las
llamadas seguidas, cada tarjeta se despliega con su entrada y su salida, y `toolMedia.ts` busca en `content` el multimedia (URLs, `data:`,
rutas locales). La transcripción local de la ventana principal guarda las tarjetas también (rol
`tool`), así que siguen ahí tras reiniciar la app.
Un cliente que no registra el tema lo ignora.

iOS: `EurusToolFeed` (`eurus/eurus/EurusChat.swift`) registra el tema y el chat de texto muestra
cada llamada con su multimedia (`Media.swift`, sin rutas locales: son del Mac).

## Qué está haciendo: `eurus.tool`

Atributo de participante del agente (`bootstrap/worker.py`, cada 0,5 s, solo al cambiar): una
frase corta en español para pintar tal cual («Leyendo EuWindow.tsx», «Usando terminal»). Vacío o
ausente: no hay trabajo.

- Herramientas propias del cerebro ACP: la frase sale de `application/doing.py` (`acp_llm.py`) y
  se mantiene entre una y otra; se vacía con el primer texto, al terminar, fallar o cancelar, y
  al volver a `listening`.
- Si no hay ninguna, «Usando …» de la última tool de Eurus en marcha.
- Del archivo solo va el nombre, nunca la ruta ni el comando.
