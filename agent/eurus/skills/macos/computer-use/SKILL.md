---
name: computer-use
description: Operar apps del Mac por su interfaz (clics, escribir, teclas, cursor) con las tools MCP de cua-driver
category: macos
tools:
  - mcp_cua_driver_list_apps*
  - mcp_cua_driver_launch_app*
  - mcp_cua_driver_list_windows*
  - mcp_cua_driver_get_window_state*
  - mcp_cua_driver_run_steps*
  - mcp_cua_driver_verify_state*
  - mcp_cua_driver_move_cursor*
  - mcp_cua_driver_get_cursor_position*
  - mcp_cua_driver_get_guide*
---
# Computer use

## When to use
Cuando el usuario pida hacer algo en una app del Mac a través de su interfaz: abrirla, pulsar botones, llenar campos, usar menús, mover el cursor. Todo se hace con cua-driver, también abrir la app (`launch_app`); nada de terminal ni de otras tools.

## Tools
Al cargar esta skill quedan publicadas las tools de cua-driver que la tarea usa casi siempre (sus nombres empiezan por `mcp_cua_driver_`): `list_apps`, `launch_app`, `list_windows`, `get_window_state`, `run_steps`, `verify_state`, `move_cursor`, `get_cursor_position` y `get_guide`. El resto del servidor (navegador, portapapeles, grabación, menús, arrastrar) se encuentra con `tool_find` si hace falta, y solo se usan tools `mcp_cua_driver_*`. Las ventanas propias de Eurus (`client_window_*`, `client_content_*`, `client_canvas_*`), compartir pantalla y `look_at_screen` no tienen nada que ver con esta skill: no se usan para operar apps; para ver una ventana está `get_window_state`.

## Steps
1. Ubicar la ventana: `list_apps` o `list_windows` dan el `pid` y el `window_id`; si la app no está abierta, `launch_app`.
2. Leer solo lo necesario: `get_window_state({pid, window_id, query:"Guardar"})` devuelve unas pocas filas; sin `query` el árbol es enorme. Cada fila `[N]` se usa como `element_token` `"<snapshot_id>:N"` (por ejemplo `"s0000002a:11"`, nunca `"11"`).
3. Actuar con `run_steps`, aunque sea una sola acción, y con todas las que ya se conocen en la misma llamada. Cada paso es `{tool: args}` con las tools del servidor por su nombre corto, aunque no estén publicadas:
   - `{"click": {"element_token": "s…:N"}}` o `{"click": {"name": "Guardar"}}`
   - `{"set_value": {"name": "Ciudad", "value": "Lima"}}` para reemplazar un campo; `{"type_text": {"text": "hola"}}` escribe donde está el foco
   - `{"press_key": {"key": "return"}}`, `{"hotkey": {"keys": ["cmd", "s"]}}`
   - `{"scroll": {"direction": "down", "amount": 5}}`
   - `"expect": [{"text": "Guardado"}]` en un paso espera a que aparezca ese texto
   Añadir `"observe": {}` para recibir solo lo que cambió; no hace falta otra lectura después.
4. Verificar al final, o tras un cambio importante, con `verify_state({pid, window_id, expect})` o un `get_window_state` con `query`. Si un diálogo interrumpió una acción, comprobar si se hizo antes de repetirla.
5. Cursor: `move_cursor({x, y})` mueve el cursor del agente (no el del usuario); con `target: {kind: "window", pid, window_id}` las coordenadas son píxeles de la captura de esa ventana. `get_cursor_position` dice dónde está el puntero real.
6. Dudas de un caso concreto (arrastrar, menús, navegador, permisos, lotes): `get_guide({topic})`.

## Pitfalls
- Trabaja en segundo plano: no tomar el foco ni mover el puntero real salvo que el usuario lo pida (`delivery_mode: "foreground"`).
- No inventar tokens ni coordenadas: solo los de la última lectura de esa misma ventana.
- `effect: "unverifiable"` o `unknown` no es éxito: verificar.
- Si falta permiso de Accesibilidad o Grabación de pantalla, decírselo al usuario; no aprobar diálogos de permisos por él.
- Al usuario solo se le dice el resultado en una frase, nunca ids, tokens ni coordenadas.
