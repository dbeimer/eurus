# Estado vivo

Una sola consulta para lo que cambia seguido: la tool `state` (manifiesto de mejora, 4.7).

- **Qué devuelve:** `{"ok": true, "sessions": [...], "tasks": [...], "flows": [...], "windows": [...]}`,
  con una línea corta por cosa y solo las partes que tienen algo. `part` pide una sola.
- **De dónde sale:** de lo que ya está en memoria, sin copia propia: las sesiones y lo que
  espera respuesta (`AcpVoice.live_state`), las tareas abiertas (`TaskEngine.live`), los flujos
  en curso o en pausa (`FlowEngine.live`) y las ventanas (`WindowState`). Leerlo no llama al core.
- **Cómo se añade una parte:** `agent.live["nombre"] = lector`, donde el lector devuelve
  `list[str]`. La pieza es `eurus/agent/live.py`.
- **En el historial:** la respuesta es una lista viva (`tool_search.LISTS`): al consultar de
  nuevo, la anterior queda en una línea, «Estado consultado a las HH:MM, ya no vale».
- **Siempre publicada:** con `tool_search.enabled` no depende de `tool_search.core`.

Las tools de cada tipo (`acp_session`, `task`, `flow`, `client_window_list`) siguen para actuar
y para el detalle o los ids; `state` es para saber cómo están las cosas antes de afirmarlo.

Las tareas van solo con su referencia (`proyecto/id`, que ya se lee como el título), la etapa y
el vencimiento: con el título al lado, 22 tareas reales ocupaban más que la lista de antes.

Medido el 30 de diciembre de 2026 en las sesiones reales del cerebro: la lista de tareas ocupa
2 561 caracteres de mediana y la de sesiones 1 501, y se piden unas 44 veces cada 40 charlas.

Falta (pasos siguientes): el índice de lo que el cerebro hace con sus tools propias, los avisos
de pocas palabras cuando algo cambia y el programa en primer plano.
