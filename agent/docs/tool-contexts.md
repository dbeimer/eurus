# Contextos de herramientas

Eurus no publica todas sus herramientas a la vez. Hay un conjunto **general**, siempre
publicado, y grupos **específicos** que solo se publican mientras su contexto está activo.
La declaración vive en `eurus/agent/contexts.py` (solo biblioteca estándar) y la publicación
pasa siempre por `EurusVoiceAgent.rebuild()`. Un cliente declara sus propios contextos y la
pertenencia de sus herramientas en su manifiesto: ver [client-contexts.md](client-contexts.md).

## Generales

Todo lo que no figura en un contexto es general: las herramientas propias (`get_time`,
`web_search`, `terminal`, `memory`, `recall`, `skills_list`, `skill_view`, `look_at_screen`,
`new_conversation`, `tool_context`), las del cliente que no están en la tabla
(`client_content_show`, `client_content_close_by_source`, `client_window`,
`client_window_list`, `client_window_resize`, `client_window_move`,
`client_specs_list`, `client_specs_view`, `client_specs_show`, `client_presentation_set`,
`client_screen_share`, `client_editor_get_context`, `acp_create_session`,
`acp_load_session`, `acp_list_history`, `acp_read_last_turns`,
`client_acp_close_panel_content`) y las de servidores MCP sin
`context`. `client_content_update` es propia de las ventanas de contenido y PDF (contextos
`content` y `pdf`, ver [windows.md](windows.md)). `client_content_close`,
`client_content_list_windows` y `client_acp_close_panel` están retiradas desde
`add-window-layer`: las sustituyen `client_window` (`close`) y `client_window_list`.

`acp_create_session` y `acp_load_session` son generales porque son los
disparadores de `code`; `create_session` acepta el primer mensaje en `message`, así que
«crea una sesión y dile que…» cabe en una sola llamada. `acp_list_history` y
`acp_read_last_turns` también son generales: sirven para encontrar la sesión que se va
a cargar, así que no pueden esperar a que haya una abierta. `no_agent` (ningún panel abierto)
no es `state_gone` y no libera nada. `terminal` es general porque
localizar un archivo descrito sin ruta la necesita. Con un agente ACP como cerebro de voz no se
publican las que él ya trae (`NATIVE_TOOLS`: terminal, web, hora, scripts, skills) y los
servidores MCP van directos a él (ver [acp.md](acp.md)).

## Contextos

| Contexto | Herramientas | Entra por | Sale por |
|---|---|---|---|
| `code` | `acp_send`, `acp_session`, `acp_outbox`, `acp_set_option`, `bridge` | `acp_create_session` o `acp_load_session` con éxito; RPC `setBridge` activo; aviso ACP entrante; `tool_context enable code` | señal `acp_sessions` en 0 (el host ACP no tiene sesiones); error `state_gone` de sus herramientas; reinicio |
| `permission` | `permission_choose`, `permission_describe` | evento `request` del host ACP (permiso) | sin permisos pendientes; reinicio |
| `approval` | `action_approve` | una llamada MCP que espera la aprobación del usuario ([mcp.md](mcp.md)) | ninguna pendiente; reinicio |
| `reading` | `reading` | `tool_context enable reading` | reinicio |
| `pdf` | `pdf_comments`, `reading` | `client_content_show` con `type: "pdf"` y éxito; `tool_context enable pdf` | señal `windows.pdf` en 0 (retenido mientras se lee en voz alta); salida del cliente con visor; reinicio |
| `admin` | `skill_manage`, `client_app_restart` | `tool_context enable admin` | reinicio |

Un contexto cuyas herramientas no existen en la sesión (por ejemplo `code` en la consola
sin cliente) se activa sin error y no publica nada. `reading` pertenece a `pdf` y a
`reading`: se publica con cualquiera de los dos.

Las herramientas de voz `specs` y `spec_task_*` de `add-spec-browser` ya no existen: la
ventana de specs del cliente las sustituyó por `client_specs_*`, que son generales.

## Disparadores

Cualquier herramienta, general o específica, propia, del cliente o MCP, puede activar o
liberar contextos según sus argumentos o su resultado. Las reglas son datos (`Rule` en
`eurus/agent/contexts.py`): igualdad sobre `args.<clave>`, `ok` y `code`. `ok` es falso si la
llamada terminó con error o si la salida es JSON con `"ok": false` o `"success": false`
(forma de los RPC ACP del escritorio); `code` es el campo `code` de esa salida. Una regla de
activación nunca se evalúa con `ok` falso; las de liberación siempre. Una regla que lanza se
registra y cuenta como «no coincide». El evaluador corre en `SessionRuntime.on_tools`
(`function_tools_executed`), el único punto que ve todas las llamadas.

| Herramienta | Condición | Efecto |
|---|---|---|
| `acp_create_session` | `ok` | activa `code` |
| `acp_load_session` | `ok` | activa `code` |
| `client_content_show` | `args.type = "pdf"` y `ok` | activa `pdf` |
| cualquier herramienta de `code` | `code = "state_gone"` | libera `code` |
| `pdf_comments` | `code = "state_gone"` | libera `pdf` |

Señales que no son llamadas del modelo y pasan por la misma vía: el RPC `setBridge` y la
llegada de un aviso ACP activan `code`; un permiso del host ACP (evento `request`) activa
`permission`; la resolución del último permiso pendiente la libera. Las respuestas de las tools
`acp_*` llevan `code` (`code_agents/ops.py`).

## `tool_context`

Herramienta general con dos acciones:

- `list`: una línea por contexto con su estado, sus herramientas presentes en la sesión y,
  si las tiene, sus exclusiones (`pdf [inactive]: pdf_comments, reading | excluded while
  active: client_content_close_by_source`).
- `enable` con `name`: activa el contexto. Responde `enabled <nombre>: <herramientas>…`,
  `unchanged <nombre>` si ya estaba activo o `error unknown-context: valid: code, pdf,
  reading, admin, approval, permission` si no existe.

No hay acción para desactivar ni para reactivar una herramienta excluida.

## Vigencia de una activación

El SDK fija la lista de herramientas al empezar cada turno del modelo: una herramienta
publicada a mitad de turno no es invocable hasta el turno siguiente
(`tests/adapters/livekit/test_tool_visibility.py` lo fija). Por eso:

- Los disparadores (`client_content_show`, `acp_create_session`…) valen para la
  siguiente petición del usuario, que es cuando se usan.
- `tool_context enable` marca `continue_requested`; al terminar la respuesta,
  `SessionRuntime` encadena un turno más (`generate_reply` con `CONTINUE_INSTRUCTIONS`) que ya
  ve las herramientas nuevas y completa la petición pendiente. Como mucho un turno encadenado
  por turno de usuario, aunque se activen varios contextos.

Cada cambio efectivo de contextos emite `TOOL_CONTEXT` con `active`, `added`, `removed` y
`cause` (nombre de la herramienta, de la señal o `reset`). Instrucciones y herramientas
cambian en el mismo `rebuild()`, y nada se envía si ni la lista ni el texto cambiaron.

## Liberación

Un contexto se libera por cinco fuentes, además del reinicio:

1. **Resultado de una herramienta**: una regla de liberación declarada junto al contexto.
2. **Error reconocido**: `code: "state_gone"` en una herramienta del contexto. Un tiempo de
   espera o un error sin código no liberan nada.
3. **Estado local de Eurus**: sin permisos pendientes se libera `permission`.
4. **Señal de estado externa**: `ContextRegistry.set_state(participante, clave, valor)` con
   las claves reservadas `acp_sessions` (`code`) y `windows.pdf` (`pdf`). Un valor mayor que 0
   activa; todos en 0 liberan; `None` no decide. Un 0 anterior a una activación por disparador
   no la deshace. Un valor que no es entero no negativo se trata como `None` y avisa una vez.
   El cliente las publica como atributos `eurus.state.<clave>`; el contrato está en
   [client-contexts.md](client-contexts.md). `windows.pdf` la deriva `add-window-layer`;
   hasta entonces `pdf` sale por error reconocido, salida del cliente o reinicio.
5. **Salida del cliente**: `worker.detach` libera `code` si se fue el anfitrión ACP y `pdf`
   si se fue el último cliente con visor, y borra el estado de ese participante. Al
   reconectar, el contexto sigue inactivo hasta un nuevo disparador o señal.

**Momento.** `release()` no publica: deja el contexto «pendiente de salir». La salida se
aplica (`apply_pending()`: `on_release` y un `rebuild()`) con el asistente en reposo y, como
tarde, antes de la respuesta al siguiente turno del usuario: al pasar a `listening`, al
inicio de `on_user_turn_completed` (voz) y al inicio de `worker._on_text` (texto tecleado).
Una herramienta en ejecución termina y entrega su resultado antes de retirarse. Activar y
liberar antes de aplicar se anulan.

**Retención (`hold`).** `pdf` no sale mientras el lector está en `reading`, `paused` o
`interrupted`; sale al terminar o detener la lectura.

**`on_release` de `code`** es `AcpVoice.release`: descarta los avisos y permisos de origen `acp`
de la cola de voz, el outbox, y sale del puente. Los avisos de otros orígenes siguen esperando;
el reinicio (`AcpVoice.clear`) sí vacía la cola entera.

**Historial.** Con LLM de pipeline, retirar herramientas reescribe el contexto sin las
llamadas y resultados de las retiradas. Se acepta: el `AgentConfigUpdate` deja constancia y
lo relevante ya se dijo en voz alta.

## Exclusiones: acciones directas del usuario

Cada contexto puede excluir herramientas de acciones simples que el usuario hace en la
ventana. Mientras el contexto está activo esas herramientas no se publican, aunque sean
generales; al liberarlo vuelven en la misma actualización que retira las del contexto.

| Contexto | Excluye por defecto | Siguen dentro |
|---|---|---|
| `pdf` | `client_content_close_by_source` | pausar, continuar y detener la lectura (`reading`); borrar un comentario (`pdf_comments`) |
| `code` | `client_acp_close_panel_content` | enviar, cancelar, listar, leer turnos, opciones, `bridge` |

`client_window` no se excluye por defecto: cerrar una ventana por id es una acción que
el usuario pide, y la guarda de ventanas evita cerrar lo que no existe. Las herramientas
retiradas `client_content_close` y `client_acp_close_panel` solo dejan un aviso si siguen en
la configuración.

Con una exclusión vigente las instrucciones llevan una línea fija: esa acción la hace el
usuario en la ventana y Eurus lo dice en una frase. `tool_context list` muestra las
excluidas aparte; ninguna acción permite reactivarlas.

Configuración en `eurus/config/config.yaml`:

```yaml
tool_contexts:
  exclude:
    pdf: ["client_content_close_by_source"]
    code: [] # una lista vacía reactiva todas las herramientas del contexto
```

Una lista presente sustituye la de por defecto. Un contexto desconocido impide el arranque
con `tool_contexts.exclude: contexto desconocido <nombre>`. Un nombre de herramienta que
ningún origen publica solo deja un aviso al primer `rebuild()` con cliente.

## Reinicio

Los tres caminos de reinicio (voz, RPC del cliente, tecla de la consola) pasan por
`before_reset`: `registry.reset()` y un solo `rebuild()` dejan publicadas las generales. Una
conversación reanudada empieza sin contextos activos (`transcript.restore` no repone llamadas
a herramientas).

## Servidores MCP

`mcp.servers.<id>.context` asigna las herramientas de un servidor a un contexto; sin la clave
son generales. Ver [MCP](mcp.md).

## Búsqueda de tools

Con `tool_search.enabled` los contextos siguen decidiendo qué se publica: las tools de un
contexto activo se publican directamente, y el resto pasa a descubrirse por turno. El estado
de los contextos también ordena los resultados de la búsqueda. Ver [tool-search](tool-search.md).
