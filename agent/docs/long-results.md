# Resultados largos: `offload` y `recall`

El historial del LLM viaja completo en cada turno. Un resultado grande que entra una vez se
paga en todos los turnos siguientes. Por eso ningún texto largo entra al historial: entra un
preview con un `ref`, y el texto completo espera en `eurus/tools/recall_tool.py` hasta que el
modelo llama `recall`.

## Regla

Todo texto que un tool, RPC o adaptador devuelve al LLM y que pueda superar ~1 000 caracteres
pasa por `offload(text, limit=...)`. Nunca `text[:N]` ni `json.dumps(result)` a secas: el corte
pierde información y el volcado la mete entera en el historial.

```python
from eurus.tools.recall_tool import offload

return offload(
    output, limit=800
)  # corto: tal cual; largo: el corte + "[ref r3: …; the full text is recall('r3') …]"
```

## Momentos clave (hoy cubiertos)

| Origen | Dónde | `limit` |
|---|---|---|
| Comandos de terminal | `eurus/tools/terminal_tool.py` | 800 |
| Contenido de un skill | `eurus/tools/skills_tool.py` `skill_view` | 4000 (su cuerpo son las instrucciones) |
| Resultados MCP (`read_file`, búsquedas, APIs, el árbol de una ventana de cua-driver) | `eurus/adapters/mcp/manager.py` `_wrapper` | `TOOL_LIMIT` (4000), preview de 1500: son datos con los que el modelo actúa; con 1200 el árbol de `get_window_state` quedaba en 300 caracteres y el modelo releía la ventana sin llegar a ver los elementos |
| Mensaje final y reportes de subagentes ACP | `eurus/adapters/livekit/acp_rpc.py` | 1200, con `tail=True` (el preview es el final: ahí está la conclusión) |
| Últimas respuestas de una sesión guardada | `eurus/adapters/livekit/acp_rpc.py` `_wrap_last_turns` | 1200, por respuesta |
| Comentarios de un PDF (`pdf_comments list`) | `eurus/tools/pdf_comments_tool.py` | 1200 |
| Respuestas de tools del cliente (`client_*`, p. ej. `client_specs_view`) | `eurus/adapters/livekit/client_tools.py` `_wrap` | `TOOL_LIMIT` (4000) |
| Salida de un script (`script_run`, y `skill_run`) | `eurus/tools/skills_tool.py` `run_script` | por defecto (`LIMIT`), con `tail=True`; la API de tools devuelve al script la salida completa (`restore`) |
| Memoria encontrada, una conversación pasada o la lista de entradas (`memory_search`, `memory`) | `eurus/tools/memory_search_tool.py`, `memory_tool.py` | `TOOL_LIMIT` (4000), preview de 1500: lo mejor va primero |
| Lista de flujos con su guía (`flow` con `list`) | `eurus/adapters/livekit/flow_rpc.py` `_tool_list` | por defecto (`LIMIT`) |
| Cierre del día o de la semana (`goals_review`) | `eurus/adapters/livekit/reviews.py` `_reply` | 8000, preview de 4000: con las metas y las preguntas se lleva el repaso |
| Texto de un aviso del RPC `notify` | `eurus/adapters/livekit/notify_rpc.py` | 1000 |
| Resultado de una tool descubierta (`tool_call`, docs/tool-search.md) | `eurus/agent/tool_search.py` `ToolSearch.call` | `TOOL_LIMIT` (4000), salvo que la tool ya haya aplicado el suyo; `skill_view` nunca (su cuerpo son las instrucciones) |
| Respuesta de la sesión puenteada (se lee tal cual) | `eurus/adapters/livekit/acp_rpc.py` | `bridge.spoken_cap` (600), con `preview` igual al límite |

## Lo ya dicho queda como índice

`offload` recorta al entrar; `index_told` (`eurus/agent/tool_search.py`) limpia después. Un
resultado, un argumento largo o un aviso que Eurus ya contó se queda en una línea con su hora, de
qué era y un ref `hN`; `recall('hN')` devuelve el texto completo (`refer` en `recall_tool.py`).

- **Cuándo:** un resultado, pasados 2 turnos del usuario desde que se dijo sin interrupción
  (`TOLD_TURNS`); un aviso, en cuanto se oye entero; una lista (`task`, `acp_session`), en cuanto
  hay otra más nueva: esa queda sin ref, con la nota de volver a consultarla. Solo desde 300
  caracteres (`INDEX_MIN`). Lo que aún no se ha dicho sigue entero.
- **Por tandas** de unos 20 000 caracteres (`STALE_LIMIT`): cada una rompe la caché del prompt.
  Una línea ya puesta no cambia.
- **Nunca** el cuerpo de una skill (`skill_view`): son instrucciones.
- El historial real no se toca: solo cambia lo que viaja al modelo. Los `hN` viven en memoria,
  como los `rN`, y se pierden al reiniciar Eurus.
- Con un cerebro ACP, la tanda se aplica en un silencio y abre una sesión limpia ([acp.md](acp.md)).

## Momentos que deben usarlo cuando se implementen

- Lectura de adjuntos y PDFs (`openspec/changes/add-chat-attachments`): el contenido extraído
  va por `offload`; la imagen para visión no, es otro canal.
- Cualquier tool nuevo que lea archivos, logs, trazas o respuestas HTTP.
- Cualquier RPC del cliente que traiga texto generado por otro agente o proceso.
- Resúmenes de contexto si algún día se compacta el historial: el historial viejo se guarda
  con `offload`, el resumen se queda.

## Cuándo no usarlo

- Mensajes de estado y errores cortos: ya son cortos, `offload` los devuelve tal cual.
- Texto sobre el que el modelo debe actuar entero en ese turno: opciones de un permiso,
  argumentos que debe reenviar, instrucciones de un `generate_reply`.
- Salida de `recall`: hasta `TOOL_LIMIT` (4000) caracteres; si se corta, la nota dice el `offset` que sigue (un JSON de MCP es una sola línea y no hay rango de líneas que lo parta). No se vuelve a almacenar.
- Bloque `<tools_for_this_request>` y salida de `tool_find`: unas pocas firmas (`top_k`,
  ~300 tokens) que el modelo necesita enteras para elegir; ver [tool-search.md](tool-search.md).
- Texto del modo lectura (`reading`): nunca llega al modelo ni a la transcripción; va del
  archivo o del visor al sintetizador. La herramienta solo devuelve nombre, tamaño, progreso
  y estado. Ver [reading.md](reading.md).
- Las preguntas abiertas (`acp_question_answer` sin argumentos, con las partes y los valores de cada tarjeta, hasta 12 KB) y las listas vivas de `tool_search`: el modelo necesita el estado actual entero para actuar sobre él, y solo vale la última respuesta.

## Cómo elegir `limit` y `preview`

- `limit` es el tamaño hasta el que compensa dejarlo entero. En voz, lo que el modelo resume en
  dos frases cabe en 800-1500 caracteres.
- `preview` (300 por defecto) debe llevar el significado: las primeras líneas de un comando o
  de un mensaje final suelen bastar. Si un origen pone lo importante al final, pásale un
  texto reordenado, no subas el preview.
- La guía `RECALL_GUIDANCE` en `eurus/agent/guidance.py` le dice al modelo que responda desde el
  preview y llame `recall` solo ante una pregunta de detalle. Si añades un origen con forma
  distinta, amplía esa guía, no el preview.

## Límites conocidos

- El store es un `dict` por proceso (`ponytail:` en el módulo). LiveKit corre un job por
  proceso y la consola es una sesión, así que equivale a por sesión. Si un proceso aloja varias
  conversaciones, muévelo a `SessionRuntime`.
- Los refs no se limpian en `resetContext`; llama `recall_tool.clear()` ahí si se acumulan.
- `recall` filtra por substring y rango de líneas. Embeddings solo si los refs se cuentan por
  miles, cosa que una sesión de voz no produce.
