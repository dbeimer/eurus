# Capa de ventanas

Eurus trata todo lo que el usuario abre y cierra en el cliente como una **ventana** con un id:

- visores de contenido y de PDF;
- ventanas de diseño con Excalidraw (tipo `canvas`, ver [canvas.md](canvas.md));
- paneles de agente de código;
- Specs, Ajustes y el mapa de configuración;
- «Contexto en vivo», de solo lectura, que Eurus alimenta por eventos ([context-view.md](context-view.md));
- cualquier tipo futuro.

La barra de entrada, el halo, la confirmación de permisos y el menú `/` no son ventanas. Un
panel creado oculto no existe para Eurus hasta que se muestra.

El cliente publica en todo momento qué ventanas hay abiertas y cuál está activa. Eurus solo
actúa sobre ventanas de esa lista. Este documento es el contrato para cualquier cliente
(escritorio, móvil, terminal, web). Los contextos y el manifiesto general están en
[client-contexts.md](client-contexts.md).

- Esquema de la instantánea: [window-snapshot.schema.json](window-snapshot.schema.json).
- Esquema del manifiesto: [client-manifest.schema.json](client-manifest.schema.json).
- Código en Eurus:
  - `eurus/agent/windows.py`: instantánea, recuentos, guarda y nota;
  - `worker._attach_client_tools`: atributo y estado;
  - `client_tools._wrap`: guarda previa al RPC.
- Escritorio: `eurus-tauri/src-tauri/src/app/windows.rs`.

## Instantánea

El cliente publica un documento JSON en el atributo de participante `eurus.state.windows`.

```json
{
  "v": 1,
  "epoch": "1794592464557",
  "rev": 12,
  "active": "content-3",
  "windows": [
    {"id": "content-3", "type": "pdf", "title": "Informe anual.pdf",
     "actions": ["close", "focus", "resize", "move", "pin", "maximize"],
     "pinned": false, "maximized": false},
    {"id": "8f1c-panel", "type": "acp", "title": "assistant · claude",
     "actions": ["close", "focus", "resize", "move", "pin", "maximize"],
     "pinned": true, "maximized": false}
  ]
}
```

**Campos:**

- `epoch`: cadena nueva en cada arranque del cliente. En el escritorio es el instante de
  arranque en milisegundos.
- `rev`: empieza en 1 y crece en 1 por publicación.
- `windows`: en orden de apertura. `title` va recortado a 80 caracteres.
- `actions`: las acciones generales que admite esa ventana.

**Cuándo publica el cliente.** Una instantánea nueva, al momento y sin agrupar, cuando una
ventana:

- se abre;
- se cierra, sea por el usuario, por Eurus, en cascada o por un fallo del proceso que la
  dibuja;
- pasa a ser la activa;
- cambia de título, de fijado o de maximizado.

Mover o redimensionar no publica nada. Al reconectar, el cliente vuelve a publicar la última
instantánea.

**Cómo la aplica Eurus.**

- Momento: la lee al conectar el cliente y con cada cambio del atributo.
- Revisión: descarta una de la misma época con `rev` menor o igual que la guardada; una época
  distinta sustituye a la guardada.
- Errores: una instantánea mal formada se descarta con un aviso por época, y una ventana de
  tipo no declarado se ignora con un aviso.
- Desconexión: todas las ventanas del cliente pasan a cerradas.

**Ventana activa.** Es la última que tuvo el foco, puesto por el usuario o por Eurus.
Escribir en la barra de entrada no la cambia. Al cerrarse, la activa pasa a la que tuvo el
foco más recientemente.

El peor caso del escritorio (10 de contenido, 10 paneles y 3 de app, con títulos de 80
caracteres) ocupa menos de 8 KiB; lo comprueba `tests/agent/test_windows.py`.

## Tipos de ventana

El manifiesto declara sus tipos en `window_types`. Cada uno lleva:

- `type`: minúsculas, dígitos, `-` y `_`.
- `label`: hasta 40 caracteres; se usa en la nota de cada turno.
- `context`: opcional; el contexto al que pertenecen las herramientas propias del tipo.

```json
{
  "window_types": [
    {"type": "content", "label": "contenido", "context": "content"},
    {"type": "pdf", "label": "PDF", "context": "pdf"},
    {"type": "acp", "label": "panel de agente de código"}
  ],
  "contexts": [
    {"name": "content", "description": "Hay ventanas de contenido abiertas", "state": "windows.content"}
  ],
  "tools": []
}
```

**Recuentos como estado.** Eurus cuenta las ventanas abiertas de cada tipo declarado y lo
usa como la señal de estado `windows.<tipo>`. Las herramientas propias de un tipo se publican
mientras haya al menos una ventana de ese tipo, sea o no la activa. Dejan de publicarse en
el cambio de turno siguiente a que no quede ninguna. Así, abrir un PDF a mano activa `pdf`, y
cerrar el último lo libera.

**Enlace con un contexto.** El `context` de un tipo puede ser:

- un contexto de Eurus (`pdf`): Eurus fija su clave de estado en `windows.<tipo>`;
- uno declarado por el cliente: su `state` debe ser `windows.<tipo>`; si no, se corrige con
  un aviso.

Un `context` inexistente deja el tipo sin contexto, con un aviso. Dos tipos no pueden
apuntar al mismo contexto: el segundo pierde el enlace.

**Herramientas por tipo.** Una herramienta propia que actúa sobre una ventana declara
`"target": "window"`. Su destino debe ser una ventana de un tipo cuyo `context` esté en el
`context` de la herramienta. En el escritorio, `content.update` declara
`context: ["content", "pdf"]` y `target: "window"`, y `content.save_as`, `context: ["content"]`.

## Las ventanas de contenido siguen su archivo

Una ventana de texto o markdown siempre muestra la última versión de un archivo: no hay tool
para cambiar su contenido (`content.update` solo cambia el título y navega un PDF). Quien quiera
cambiar lo que se ve edita el archivo: Eurus con el MCP filesystem, un agente de código con sus
propias herramientas o el usuario en otro editor.

- **Texto suelto.** `content.show` con `content` (o `eurus_show_text` / `eurus_show_markdown`
  por MCP) guarda el texto en un archivo temporal y devuelve su `path`. Va a
  `<proyecto>/.eurus/tmp/` cuando hay proyecto (el `cwd` del agente que llama por MCP, el panel
  que abrió la ventana o la sesión a la que Eurus está puenteado) y si no a `~/.eurus/tmp/`. En
  un repo git se añade `.eurus/tmp/` a `info/exclude`, sin tocar el `.gitignore`.
- **Guardar donde se quiera.** «Guardar como…» en la ventana (siempre visible si el archivo es
  temporal) o `content.save_as` (`saveContentAs`, `{windowId, path}`) mueven el texto al destino,
  borran el temporal y la ventana pasa a seguir el archivo nuevo.
- **Limpieza.** Cerrar la ventana no borra el temporal. Al escribir un temporal nuevo en una
  carpeta se borran los suyos que llevan más de 7 días sin cambios.

## Acciones generales

Son entradas normales del manifiesto con `namespace: "window"`. El cliente declara solo las
que puede ejecutar; Eurus no publica las demás. Las que solo necesitan el id van en una sola
tool, `client_window` (entrada con `name: ""`, RPC `windowDo`), con `action`; las que llevan
datos propios (`list`, `resize`, `move`) tienen la suya. La guarda de ventanas lee la acción
del argumento (`unpin` y `restore` piden `pin` y `maximize` en las `actions` de la ventana);
`show` abre una ventana de la app por su nombre y no pasa por la guarda. Un cliente puede
seguir declarando `client_window_close`, `_focus`, `_pin`, `_maximize` y `_show` por separado
(la app móvil): Eurus las trata igual.

| Herramienta | Argumentos | Respuesta correcta |
|---|---|---|
| `client_window_list` | `type?` | la instantánea más `"ok": true` |
| `client_window` | `action`: `show` (`windowId`: `flows`, `context`, `conversations`, `settings`, `setup`) | `{ok, code}` |
| `client_window` | `action`: `close`, `focus`; `windowId?` | `{"ok": true, "code": "closed"}` / `"focused"` |
| `client_window` | `action`: `pin`, `unpin` (solo macOS), `maximize`, `restore`; `windowId?` | `{"ok": true, "code": "pinned"}`, `"unpinned"`, `"maximized"` o `"restored"` |
| `client_window_resize` | `windowId?`, `width?`, `height?` (fracción del área útil, 0.2 a 1) | `{"ok": true, "code": "resized"}` |
| `client_window_move` | `windowId?`, `position` (`center`, `left`, `right`, `top`, `bottom`, `top-left`, `top-right`, `bottom-left`, `bottom-right`) | `{"ok": true, "code": "moved"}` |

**Comportamiento:**

- `close` usa el cierre propio del tipo: cerrar un panel de agente termina su sesión y cierra
  sus ventanas de contenido, como al cerrarlo a mano.
- `focus` muestra la ventana, le da el foco y la hace activa.
- En modo multiagente cada sesión es un recuadro de la ventana `agents`, pero sigue siendo una
  ventana `acp` en la instantánea, solo con `close` y `focus`. `focus` trae la ventana `agents`
  al frente y cambia a la pestaña del proyecto de la sesión.
- `maximize` ocupa el área útil de la pantalla de la ventana y `on: false` la restaura.
  Mover o redimensionar una ventana maximizada la deja sin maximizar.

**Errores del cliente:**

- `state_gone`: el id ya no existe.
- `invalid_args`: un argumento está fuera de rango.

Ninguna respuesta dice «no soportado»: lo que no se puede hacer no se declara.

Sustituyen a las herramientas retiradas `client_content_list_windows`, `client_content_close`
y `client_acp_close_panel`. `client_content_close_by_source` y
`client_acp_close_panel_content` se mantienen.

## Guarda de Eurus

Eurus comprueba el destino antes de llamar al cliente:

1. **Tipos compatibles.** Cualquiera para `client_window_*`. Para una herramienta con
   `target`, los tipos cuyo `context` está en el de la herramienta.
2. **Con `windowId`.**
   - Si no está en la instantánea, o no es de un tipo compatible, responde
     `{"ok": false, "code": "unknown_window"}`.
   - Si es una acción general que la ventana no admite, responde `action_not_allowed`.
3. **Sin `windowId`.** Elige la activa si es compatible; si no, la única ventana compatible
   abierta; si no hay destino único, responde `window_required`.
4. **Llamada.** Con un error de la guarda no se hace ningún RPC. Si no hay error, el RPC
   recibe siempre `windowId`.
5. **Refresco.** Una respuesta de `client_window_list` sin `type` sustituye la instantánea
   de Eurus si no es más antigua.

Si la ventana desaparece entre la comprobación y la llamada, el cliente responde
`state_gone` y la instantánea siguiente lo corrige.

## Consulta bajo demanda

Eurus mantiene la instantánea siempre al día con lo que publica el cliente, pero no la añade
a los turnos ni a las instrucciones. El modelo la consulta solo cuando la necesita: llama a
`client_window_list` para saber qué hay abierto o qué ventana está activa, y a
`acp_session` list para las sesiones de agentes de código. Una acción sin `windowId` va a la
ventana activa, así que «cierra esta» no necesita consulta.

`WINDOWS_GUIDANCE` explica esto al modelo y solo se incluye si el cliente declaró
`window_types`. Abrir o cerrar ventanas no cambia las instrucciones ni invalida la caché del
prompt. Cada cambio emite el evento `WINDOWS` con `opened`, `closed`, `active` y `counts`.

## Lista de conformidad

Lo mínimo que un cliente nuevo debe implementar:

1. Declarar `window_types`.
2. Declarar `window.list` y `window.close`, y el resto de acciones según pueda.
3. Publicar `eurus.state.windows` en cada cambio y al reconectar, con una `epoch` nueva por
   arranque.
4. Responder `state_gone` para un id inexistente.
5. Usar ids únicos y estables que no se reutilicen mientras el cliente siga conectado.

Por tipo de cliente:

- **Móvil:** pantallas apiladas como ventanas, con solo `list`, `close` y `focus`. Ejemplo:
  `tests/fixtures/mobile_manifest.json` (tipo `note`, contexto `notes`) con
  `tests/fixtures/mobile_windows.json`.
- **Terminal:** paneles o pestañas como ventanas; `move` como ancla del multiplexor si lo hay.
- **Web:** pestañas o diálogos como ventanas, sin `pin`.

La conformidad se comprueba sin ejecutar el cliente: las pruebas validan contra los esquemas
los ejemplos y cada bloque JSON de este documento.

## Escritorio

`src-tauri/src/app/windows.rs` lleva un registro único para los tres tipos de ventanas del
escritorio:

- contenido y PDF (`content-<n>`);
- paneles (id de sesión);
- `specs`, `settings` y `config-graph`.

Lleva también la ventana activa con una lista de uso reciente. La instantánea llega a la
barra de entrada por el IPC `windows:snapshot`, y `useLiveKit.ts` la publica como atributo y
la repite al reconectar.

**Acciones por ventana:**

- `close`, `focus` y `move` siempre;
- `resize` y `maximize` si la ventana es redimensionable;
- `pin` solo en macOS.

## Prueba manual

Pendiente (tarea 6.2 de `add-window-layer`).
