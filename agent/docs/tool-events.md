# Eventos de tools para el chat

Eurus envía cada llamada a una de sus tools a los clientes por el *text stream* de LiveKit con el
tema `eurus/tool` (`eurus/adapters/livekit/tool_events.py`). Es un stream y no una RPC para no
tener el límite de 15 KiB: el resultado viaja completo (hasta 4 M caracteres), así el chat puede
mostrar las imágenes, audios y vídeos que devuelve una tool.

Cada mensaje es un JSON:

```json
{"kind": "tool_call", "toolKind": "other", "toolCallId": "call_1", "title": "mcp_x_generate",
 "status": "in_progress | completed | failed", "rawInput": {}, "content": "<salida de la tool>"}
```

- Al empezar llega `in_progress` (sin `content`); al terminar, `completed` o `failed` con `content`.
  Los dos comparten `toolCallId`: el cliente reemplaza la tarjeta.
- No se envía nada mientras la conversación descarta eventos (reinicio).

Escritorio: `useLiveKit.ts` lo trata igual que la RPC `acpBrainEvent`; `MessageBubble` agrupa las
llamadas seguidas y `toolMedia.ts` busca en `content` el multimedia (URLs, `data:`, rutas locales).
Un cliente que no registra el tema lo ignora.

iOS: `EurusToolFeed` (`eurus/eurus/EurusChat.swift`) registra el tema y el chat de texto muestra
cada llamada con su multimedia (`Media.swift`, sin rutas locales: son del Mac).
