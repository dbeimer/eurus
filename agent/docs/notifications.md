# Notificaciones de escritorio

Cuando la cola proactiva (`application/proactive.py`) termina de decir un lote sin
interrupción, Eurus avisa al cliente para que muestre una notificación del sistema si
ninguna ventana de Eurus (orbe, paneles de agentes…) tiene el foco. El habla que no pasa por la cola (respuestas normales,
permisos) no genera aviso. La decisión de foco es del cliente.

## `proactiveNotice` (Eurus → cliente)

Una vez por lote entregado. Timeout de 3 s; si falla se registra un `warning` y no se reintenta.

```json
{"source": "acp", "kind": "task", "key": ["s1", "t1"], "text": "Terminé los tests", "ref": "s1"}
```

`text` une los textos del lote con `\n`; `kind` y `key` son los del primero. `ref` lo da la
fuente (`Source.ref`): para `acp`, el id de la sesión; `null` si no hay. Un aviso de una rutina lleva
además `routine`, el `content` de su evento ([tool-events.md](tool-events.md)): el clic abre su sesión.

## `noticeOpened` (cliente → Eurus)

Tras el clic en la notificación. Eurus añade una línea al `chat_ctx` y no habla.

```json
{"source": "acp", "kind": "task", "key": ["s1", "t1"], "ref": "s1"}
```

Sin `source` o sin `key` responde `{"ok": false, "error": "..."}` y no cambia la conversación.
