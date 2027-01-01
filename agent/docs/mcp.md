# Herramientas MCP

Eurus admite herramientas por **stdio**, **Streamable HTTP** y **SSE** explícito.
Las herramientas se suman a las integradas, tanto en texto como en voz y en consola
como en worker. Los servidores HTTP con OAuth se conectan desde la app (ver
[Servidores con OAuth](#servidores-con-oauth)). No admite recursos/prompts MCP, sampling,
elicitation ni inicio de sesión por device code. Los servidores se buscan e instalan en la app (ver
[Tienda MCP](#tienda-mcp)). Configura solo servidores de confianza: una herramienta puede modificar
sistemas externos.

## Dos fuentes: la aplicación y el agente

| Fuente | Dónde vive | Quién la cambia |
| --- | --- | --- |
| Aplicación | Ajustes → MCP del cliente de escritorio (`mcpServers`) | El usuario en Ajustes, o Eurus desde la conversación |
| Agente | `mcp.servers` de `eurus/config/config.yaml` | Solo a mano; es de solo lectura para Eurus y para el RPC de configuración |

La aplicación envía sus servidores activos en los metadatos de la sala y el agente los
suma a los suyos. Los agentes de código (ACP) solo reciben los marcados «Agentes de código»
(`codeAgents: true`), al abrir sesión; si el cerebro de voz es un agente ACP, él conecta todos los de
Eurus directamente ([acp.md](acp.md)). Si un id coincide, gana `config.yaml`.

Eurus gestiona sus propios MCPs **solo en la aplicación**, con las herramientas del cliente
`client_mcp` (`action`: `list`, `test`, `enable`, `disable`, `remove`; `id` salvo en `list`) y
`client_mcp_add`, que lleva sus propios datos. Están en el contexto `admin`.

- **Alta:** `add` registra el servidor desactivado.
- **Activación:** `enable` lo prueba y lo activa. Ese mismo turno se conecta en la sesión
  (`MCPManager.add_server`) y sus herramientas quedan disponibles.
- **Baja:** `disable` y `remove` cierran el servidor en la sesión (`remove_server`) y retiran sus
  herramientas. `disable` lo apaga también para los agentes de código.
- **Secretos:** nunca se dictan. Tokens, cabeceras y variables de entorno se añaden a mano en
  Ajustes → MCP, y las respuestas muestran solo sus nombres.
- **Servidores del agente:** se listan con origen `agent`, pero `remove`, `enable` y `disable`
  sobre ellos se rechazan antes de llegar al cliente (`adapters/livekit/mcp_manage.py`). Tampoco se
  puede agregar un id que ya exista en cualquiera de las dos fuentes.
- **Eventos:** cada acción emite `TOOL_MCP` con `stage: "manage"`, `action`, `origin` y `code`.

## Tienda MCP

Ajustes → Tienda MCP busca en el [registro oficial de MCP](https://registry.modelcontextprotocol.io)
e instala en Ajustes → MCP (`desktop/src/lib/mcpRegistry.ts`, `components/McpStore.tsx`).

- **Qué comprueba el registro:** que quien publica controla la cuenta de GitHub o el dominio de su
  nombre, y que el paquete es suyo. No revisa el código ni la descripción, y casi no modera. La
  tienda muestra siempre la cuenta o el dominio completos, junto al título.
- **«Para empezar»:** una lista corta y fija (`FEATURED`) de servidores que publica la propia empresa
  del servicio. Sus datos se leen del registro.
- **Instalar:** guarda el servidor desactivado; no ejecuta nada. Si es una URL, prueba la conexión y,
  si pide iniciar sesión, lo deja con OAuth para pulsar «Conectar». Se activa en Ajustes → MCP.
- **En este Mac:** npm (`npx`), PyPI (`uvx`) y Docker, siempre stdio y con la versión publicada. El
  comando completo se ve antes de instalar, y corre con los permisos del usuario al activarlo.
- **No se instalan desde aquí:** los que solo ofrecen SSE, MCPB, NuGet o Cargo, ni las URL sin https o
  con parámetros, que Eurus no admite.
- **Búsqueda:** el registro solo busca un trozo del nombre, de tres letras o más. Su API está en vista
  previa y sin garantía de disponibilidad: si no responde, los servidores ya instalados siguen igual.

## Servidores con OAuth

Los servidores que piden iniciar sesión (Linear, Notion, GitHub…) se añaden **en la app**:
Ajustes → MCP, servidor HTTP, «Autenticación: OAuth» y «Conectar». La app abre el navegador,
recibe el código en `127.0.0.1`, guarda los tokens en el Llavero y los renueva. Si el navegador
no vuelve a la app, se pega la dirección de vuelta en el mismo panel. Sin registro automático
en el servidor, se indica un `client_id`, y su secreto si lo tiene, en «Cliente registrado a
mano» (ver [Gmail, Calendar y Drive](#gmail-calendar-y-drive)).

OAuth se deduce, no se pregunta: si un servidor HTTP sin cabecera `Authorization` responde que
hay que iniciar sesión, queda con OAuth él solo, al añadirlo (tienda, a mano con «Probar», o por
voz) y al probarlo o activarlo por voz (`withDeducedAuth` en `desktop/src/lib/mcpManage.ts`).
Solo falta pulsar «Conectar»; el navegador nunca se abre solo.

- **Eurus no guarda tokens:** pide uno vigente a la app por RPC cada vez que lo necesita y lo
  mantiene solo en memoria. Contrato en [oauth.md](oauth.md).
- **Estado `needs_auth`:** sin sesión iniciada, el servidor queda en `needs_auth` en
  `TOOL_MCP`, en `client_mcp` list y en `eurus mcp test`, sin afectar al resto. Al conectarlo
  en la app, Eurus lo conecta y publica sus herramientas sin reiniciar la sesión; al
  desconectarlo, las retira.
- **Por voz:** la acción `connect` de `client_mcp` abre el navegador del Mac. Eurus nunca pide
  tokens.
- **`config.yaml`:** no admite OAuth (`auth` se rechaza con un mensaje), porque sin la app no
  hay tokens. Eurus en consola sin la app ve esos servidores en `needs_auth`.
- **Agentes de código:** reciben la URL del servidor, nunca los tokens de la app.

### Gmail, Calendar y Drive

Google no permite el registro automático: cada persona crea su propio cliente OAuth, una sola vez
para los tres.

1. Abre la [guía de Google](https://developers.google.com/workspace/guides/configure-mcp-servers) y
   usa la configuración rápida en **modo personal**, con el tipo **Desktop app** (no Web: Eurus
   recibe el código en un puerto que cambia). Deja marcado «Use this client for an AI-powered
   agent» y copia el Client ID y el Client Secret.
2. En Ajustes → MCP agrega un servidor HTTP con OAuth y pega esto en su configuración:

   ```json
   {
     "type": "http",
     "url": "https://gmailmcp.googleapis.com/mcp/v1self",
     "auth": "oauth",
     "oauth": {
       "clientId": "….apps.googleusercontent.com",
       "scopes": [
         "https://www.googleapis.com/auth/gmail.readonly",
         "https://www.googleapis.com/auth/gmail.compose",
         "https://www.googleapis.com/auth/gmail.modify"
       ]
     }
   }
   ```

3. Escribe el secreto en «Cliente registrado a mano» y pulsa «Conectar».

Para los otros dos cambian la URL y los permisos; con el mismo `clientId` no hace falta repetir el
secreto.

| Servidor | URL | `scopes` (prefijo `https://www.googleapis.com/auth/`) |
| --- | --- | --- |
| Calendar | `https://calendarmcp.googleapis.com/mcp/v1self` | `calendar.calendarlist.readonly`, `calendar.events.freebusy`, `calendar.events.readonly`, `calendar.events` |
| Drive | `https://drivemcp.googleapis.com/mcp/v1self` | `drive.readonly`, `drive.file` |

- **`scopes`:** sin ellos se piden todos los que anuncia el servidor, incluido borrar correos para
  siempre.
- **`/v1self`:** es la dirección de Google para clientes sin elicitation, como Eurus. Deja fuera lo
  que Google pide confirmar: enviar, responder y reenviar correos, compartir archivos o borrar
  eventos. Los borradores sí se pueden crear.
- **Modo personal:** solo entra la cuenta que creó el cliente, sin verificación ni aviso de app no
  verificada. Un proyecto «External» en estado «Testing» obliga a conectar de nuevo cada siete días.
- **Al cambiar la contraseña de Google,** hay que volver a conectar Gmail.

## Ejemplo local listo para ejecutar

Desde la raíz del proyecto, después de instalar las dependencias:

```sh
uv run eurus mcp --config examples/mcp-local.yaml test local_example
uv run eurus mcp --config examples/mcp-local.yaml call local_example echo --arguments '{"text":"Hola Eurus"}'
```

`examples/mcp-local.yaml` inicia `examples/mcp_echo.py` por stdio. Publica una
herramienta `echo` que devuelve el texto recibido, sin credenciales ni servicios
externos. El segundo comando devuelve `structuredContent` con `{"echo":"Hola Eurus"}`.

Para usarla con el asistente, cambia `mcp.servers.local_example.enabled` a `true`
en `eurus/config/config.yaml` y reinicia la sesión. Esa entrada ya apunta al mismo
servidor local; los ejemplos HTTP y SSE permanecen desactivados.

## Aprobación antes de actuar

Una llamada que actúa en nombre del usuario (enviar un correo, crear un evento) no se ejecuta
hasta que él la aprueba. La retiene Eurus, no el modelo (`MCPManager`,
`adapters/livekit/action_approval.py`):

1. La llamada queda guardada con sus argumentos exactos, como un permiso más de los que ya piden
   los agentes de código (`AcpVoice.pending`), y el modelo recibe `needs_approval`.
2. El usuario ve una tarjeta con el contenido y Eurus le pregunta. Responde en la tarjeta, de voz
   o escribiendo.
3. De palabra, el modelo llama a `permission_choose` y el juez de la voz externa
   ([external-voice.md](external-voice.md)) lee lo que dijo el usuario desde que se le preguntó.
   Sin un sí claro a esa acción no pasa nada, y si el juez no responde queda la tarjeta.
4. Se ejecuta lo que quedó guardado. Un cambio es otra llamada, con otra aprobación.

Nadie espera por ella: un flujo o un script reciben `needs_approval` como error y siguen, y una
rutina la cuenta en su aviso. Una rutina no espera cuando su texto pide la acción y dice a quién
llega ([routines.md](routines.md)); la tarjeta queda una hora. Una conversación nueva retira lo pendiente.

**Qué espera.** Decide el verbo del nombre de la herramienta, o el de su argumento `action`,
`operation` o `method`: enviar, responder, reenviar, publicar, compartir, invitar, pagar o borrar,
y crear o cambiar eventos, mensajes, issues o comentarios (`application/approvals.py`). Leer,
crear borradores, mover el ratón o escribir archivos no esperan. Las anotaciones de MCP no sirven
para distinguirlos: son opcionales y un clic puede llevar las mismas que un correo.

`approval` (opcional, en `config.yaml` o en la aplicación) lo cambia para un servidor: `auto` (por
defecto), `always` (cada llamada, también las de leer) o `never`. Pon `always` en un servidor cuyos
nombres no digan lo que hacen.

| Quién llama | Qué pasa |
| --- | --- |
| Modelo directo, búsqueda de tools, flujos y scripts | Pasan por `MCPManager`: esperan |
| Cerebro ACP | Un servidor que puede actuar no va directo al agente: sigue por Eurus y espera ([acp.md](acp.md)) |
| Agentes de código (`codeAgents: true`) | Lo conectan ellos: valen los permisos de cada agente, no esta aprobación |
| Consola, sin la aplicación | Nadie puede aprobar: la llamada se rechaza |
| `eurus mcp call` | Se ejecuta: la escribe el usuario |

**Límites.** Cubre los MCP, no la terminal, con la que un modelo puede actuar por otra vía. De voz,
la pregunta la redacta el modelo; el contenido exacto está en la tarjeta. No es elicitation: los
servidores que la exigen (Google en `/mcp/v1`) siguen sin poder usarse para enviar.

## Calendario de macOS

La entrada `calendar` de `config.yaml` lee y, con tu aprobación, cambia los calendarios de
Calendario.app, incluidas las cuentas de iCloud, Google o Exchange que tengas ahí. No usa OAuth.
Es [mcp-server-apple-events](https://github.com/FradSer/mcp-server-apple-events) (MIT, de
terceros), con la versión fija, por EventKit; necesita Node 20 o posterior.

1. Pon `enabled: true` en `mcp.servers.calendar` y reinicia la sesión.
2. La primera vez, macOS pide acceso completo al calendario a nombre de quien lanza el agente:
   Eurus, o la terminal si lo arrancas a mano. Se cambia en Ajustes del Sistema → Privacidad y
   seguridad → Calendarios.

Quedan apagadas sus herramientas de Recordatorios. Invitar a otras personas pasa además por
Calendario.app y pide el permiso de Automatización, que la aplicación no declara.

## Agregar un servidor

Edita `eurus/config/config.yaml`: `mcp.servers` es un mapa por identificador estable
(letras minúsculas, números y guiones bajos). El archivo incluye ejemplos completos
**desactivados** de los tres transportes. Sin bloque MCP no se abre ninguna conexión.
`enabled` es `true` por defecto; reinicia la sesión para aplicar cambios.

Para stdio usa `transport: stdio`, `command`, `args` (lista, sin shell), `cwd`
opcional relativo al proyecto, `env` con valores literales no secretos y `env_from`
con pares `VARIABLE_HIJO: VARIABLE_ENTORNO_EURUS`. No se instalan paquetes ni se
expanden expresiones de shell. El proceso recibe el entorno mínimo heredado del
SDK y las variables configuradas; declara explícitamente sus credenciales.

Para HTTP usa `transport: streamable_http` o `sse`, `url`, `headers` para cabeceras
no secretas y `headers_from_env` con pares `CABECERA: VARIABLE_ENTORNO_EURUS`.
La variable contiene el valor completo, por ejemplo `Bearer …` para Authorization.
No se permiten credenciales, query ni fragmento en URL. Las claves literales y
referenciadas no pueden repetirse (las cabeceras ignoran mayúsculas).

`disabled_tools` (opcional) es una lista de nombres de herramienta del servidor que Eurus no
publica al modelo ni permite llamar; sirve para recortar servidores amplios (ver AXterminator en
`config.yaml`). Un nombre que el servidor no tiene se ignora.

`init_calls` (opcional) es una lista de `{tool, arguments}` que Eurus llama una vez al conectar
el servidor; si una falla, el servidor sigue disponible. `default_arguments` (opcional) se añade
a cada llamada que no los trae, solo en las herramientas cuyo esquema los acepta. En ambos,
`{connection}` se sustituye por una etiqueta única de esa conexión. Los dos llegan también desde
la aplicación. Ejemplo, Cua Driver con el cursor de Eurus (tema `ai.eurus.cursor.arrow`): cada
acción va a la sesión de esa conexión, que lleva el tema.

```json
"cua_driver": {
  "command": "/opt/homebrew/bin/cua-driver", "args": ["mcp"],
  "init_calls": [
    {"tool": "start_session", "arguments": {"cursor_theme": {"theme_id": "ai.eurus.cursor.arrow"}}},
    {"tool": "set_agent_cursor_theme", "arguments": {"theme_id": "ai.eurus.cursor.arrow"}}
  ],
  "default_arguments": {"session": "{connection}"}
}
```

`context` (opcional) asigna las herramientas del servidor a un contexto de herramientas
(`code`, `pdf`, `reading`, `admin`, `permission`): se publican solo mientras ese contexto
está activo. Sin la clave son generales. Un nombre desconocido impide el arranque con
`mcp.servers.<id>.context: contexto desconocido <nombre>`. El diagnóstico `eurus mcp` las
lista e invoca igual, sin depender de ningún contexto. Ver [tool-contexts](tool-contexts.md).

`connect_timeout_seconds` (10 por defecto) acota negociación y descubrimiento;
`call_timeout_seconds` (30) acota cada llamada. Deben ser números finitos positivos.
Se valida la estructura de todas las entradas; solo las habilitadas resuelven
variables de entorno. `.env` se carga desde la raíz del proyecto. Un valor ausente
informa servidor y nombre de variable, nunca otras credenciales.

## Revisar de forma interactiva

```sh
uv run eurus mcp
# Abrir directamente un servidor, o usar una configuración de ejemplo:
uv run eurus mcp inspect local_example
uv run eurus mcp --config examples/mcp-local.yaml inspect
```

El menú muestra los servidores configurados, su transporte y si están habilitados.
Selecciona uno para conectar y descubrir sus herramientas; después elige una
herramienta para ver su descripción y esquema de argumentos. Usa `0` para volver
o salir; también puedes finalizar con Ctrl+C o Ctrl+D.

Puedes elegir un servidor desactivado: se conecta únicamente para esa revisión,
sin modificar el YAML ni habilitarlo para el asistente. Las credenciales se resuelven
solo para el servidor elegido, por lo que una variable ausente de otro MCP no
impide recorrer el menú. Se muestran los nombres de las variables requeridas,
nunca sus valores. Las conexiones se cierran antes de explorar los detalles.
La revisión no ejecuta herramientas; para invocar una usa `mcp call` explícitamente.

## Probar y usar

1. Configura el servidor y sus variables, y establece `enabled: true`.
2. Ejecuta `uv run eurus mcp test` o `uv run eurus mcp test local_example`.
   La prueba negocia y lista nombres originales y esquemas, **sin llamar herramientas**.
3. Si deseas ejecutar una acción explícita, usa
   `uv run eurus mcp call local_example echo --arguments '{"text":"hola"}'`.
   Solo se invoca ese destino y se muestra su resultado. El JSON debe ser un objeto
   válido según el esquema de entrada. No ejecutes acciones que no desees realizar.
4. Inicia `uv run eurus console_v2` o el worker habitual para usarlo conversacionalmente.
   El asistente recibe nombres `mcp_<servidor>_<herramienta>` estables, saneados y
   acotados a 64 caracteres, con hash cuando sea necesario. El CLI usa nombres originales.

Para usar otro archivo de configuración: `uv run eurus mcp --config /ruta/config.yaml test`.

Los comandos MCP no crean sesión de voz, dispositivos ni clientes LLM, y no requieren
credenciales OpenAI o de sala LiveKit. Código 0: éxito; 1: conexión, protocolo o llamada;
2: uso, configuración, servidor desactivado/desconocido, herramienta o argumentos inválidos.
Un servidor inaccesible no impide usar los demás ni las herramientas integradas.

## Límites y diagnósticos

No hay reconexión ni reintentos automáticos de acciones: una sesión o prueba nueva
vuelve a conectar. Texto y datos estructurados llegan al asistente; imágenes, audio,
recursos y otros bloques se indican como omitidos, sin decodificarlos. El esquema
de entrada se conserva; un esquema inválido hace fallar el descubrimiento del servidor.
Los diagnósticos usan servidor, etapa y código, sin URL completa, argumentos, cabeceras,
stderr ni excepciones remotas. La salida explícita de `call` contiene el resultado
solicitado y no se copia a logs persistentes por defecto. Descripciones, esquemas y
resultados son datos remotos: evita incluir secretos en el catálogo del servidor.

Cada sesión posee sus conexiones y procesos. Limpiar cancela llamadas pendientes,
drena las entregas de la conversación anterior y conserva catálogo y conexiones
sanas. Cancelar **no revierte** efectos remotos ya ejecutados. Cerrar libera todos
los clientes incluso si uno falla; stderr stdio se descarta para evitar filtraciones.
