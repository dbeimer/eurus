# Estado vivo

Una sola consulta para lo que cambia seguido: la tool `state` (manifiesto de mejora, 4.7).

- **Qué devuelve:** `{"ok": true, "sessions": [...], "tasks": [...], "flows": [...], "windows": [...], "place": [...]}`,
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

## Avisos de cambio

Con un cerebro por ACP, el estado solo viaja al abrir una sesión limpia. Si después cambia una
parte (se cerró una sesión con un clic, se abrió una ventana, entró una tarea), el siguiente
turno del usuario lleva al final una sola línea: «[Estado] Desde tu última lectura cambió:
sessions, windows…». Nunca el contenido: el cerebro llama `state` si lo que le piden depende de
ello. Cada cambio se avisa una vez, y lo que el cerebro acaba de leer con `state` no se avisa;
tampoco que el foco pase de una ventana a otra.
No pasa por el historial de Eurus ni provoca una respuesta hablada (`live.changed`,
`Agent.live_changes`, `AcpLLM.live_changes`). Con un modelo directo no hace falta: el estado
ya va al final de cada petición.

## Dónde está el usuario

La primera capa de la conciencia de espacio (manifiesto, 4.6, «sentir»): el cliente publica el
atributo de participante `eurus.state.place`, un documento JSON `{"app": "Terminal"}` con el
programa que el usuario tiene delante. El core recibe siempre ese formato, venga del Mac o de
otro cliente.

- **En el Mac:** la app pregunta a `NSWorkspace` cada segundo (`watch_place`,
  `host::frontmost_name`): solo el nombre, sin permisos y sin modelo. Con Eurus delante dice
  «Eurus».
- **En el core:** `agent.place` (`bootstrap/worker.py`). Es la parte `place` de `state`, va en
  el estado de una sesión limpia y, cuando cambia, el turno lleva la línea entera en vez del
  nombre de la parte: «[Estado] Ahora: the user has Terminal in front.» Cuesta lo mismo
  decirlo que avisar de que cambió.

Falta: el título de la ventana y el archivo por accesibilidad («ubicarse»), mirar el contenido
solo cuando la pregunta lo pida, y el ajuste para excluir programas o apagarlo. El índice de lo
que el cerebro hace con sus tools propias está en [acp.md](acp.md).

## Lo que espera para el resumen

La parte `notices` son los avisos de nivel `digest` de la cola proactiva (ver «Niveles» en
[notify.md](notify.md)). Una lectura general solo dice cuántos esperan; leer `state` con
`part: "notices"` los entrega enteros y los saca de la cola. Cuando llegan, el siguiente turno
lleva una línea `[Estado]` con la cuenta (`live.NOTICES`).
