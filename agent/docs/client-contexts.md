# Contrato de cliente: identidad, contextos y estado

Este documento describe cómo un cliente se presenta a Eurus y cómo le dice qué herramientas
tiene, a qué contexto pertenece cada una, en qué estado está la aplicación y qué significan
sus errores. Con él, un cliente nuevo puede implementarse sin tocar Eurus. Los contextos y su
mecánica interna están en [tool-contexts.md](tool-contexts.md). El esquema del manifiesto es
[client-manifest.schema.json](client-manifest.schema.json).

El escritorio (`eurus-tauri/`) es el primer cliente conforme. El ejemplo de conformidad de un
cliente distinto es `tests/fixtures/mobile_manifest.json`.

## Manifiesto

Eurus llama el RPC `getCapabilities` al conectar el participante. La respuesta es un objeto
JSON, o el mismo JSON comprimido con gzip y codificado en base64 si supera los 15 KiB de
LiveKit. Solo `tools` es obligatorio; los campos desconocidos se ignoran.

```json
{
  "client": {"id": "eurus-mobile", "form": "mobile", "os": "ios", "version": "0.1.0"},
  "contexts": [
    {"name": "notes", "description": "Notas abiertas en la app del móvil", "state": "notes_open"}
  ],
  "tools": [
    {"namespace": "notes", "name": "open", "description": "Open a note by title, or create it",
     "rpc_method": "openNote", "input_schema": {"type": "object"},
     "activates": [{"when": {"ok": true}, "contexts": ["notes"]}]},
    {"namespace": "notes", "name": "append", "description": "Append text to the open note",
     "rpc_method": "appendNote", "input_schema": {"type": "object"}, "context": "notes",
     "releases": [{"when": {"code": "state_gone"}, "contexts": ["notes"]}]}
  ]
}
```

### `client`

- **Campos:** `id`, `form` (`desktop`, `mobile` o `cli`), `os` (`macos`, `linux`, `windows`,
  `ios` o `android`) y `version`.
- **Tipo de cliente:** el par `form` y `os`. Un valor desconocido se acepta con un aviso, sin
  reglas propias.
- **Varios participantes:** rige el primero que declara `client`. El estado y los contextos se
  guardan por participante.
- **No es un permiso:** el tipo adapta las herramientas y la guía, pero no autoriza nada.

### `contexts`

Cada contexto propio del cliente tiene estos campos:

| Campo | Contenido |
|---|---|
| `name` | Minúsculas, dígitos, `-` y `_`, hasta 32 caracteres. |
| `description` | Una línea para el modelo. Se recorta a 200 caracteres y los saltos de línea pasan a espacios. |
| `state` | Opcional. Clave de estado que lo activa y libera (ver «Estado»). |
| `exclude` | Opcional. Herramientas que oculta mientras está activo. |
| `clients` | Opcional. Lista de `{"form", "os"}`, con `*` como comodín. |

Un cliente puede aportar herramientas y reglas a los contextos de Eurus (`code`, `pdf`,
`reading`, `permission`, `admin`), pero no redefinirlos: esa entrada se omite con un aviso.
Los contextos de un cliente desaparecen cuando se desconecta.

### Por herramienta: `context`, `activates`, `releases` y `clients`

- **`context`:** una cadena o una lista. La herramienta solo se publica con alguno de esos
  contextos activo. Sin `context` es general.
- **`activates` y `releases`:** listas de reglas `{"when", "contexts"}`.
  - `when` solo admite igualdad sobre `ok`, `code` y `args.<clave>`.
  - Una regla con otro operador, o que apunta a un contexto que nadie define, se omite con un
    aviso; la herramienta se registra igual.
  - `activates` solo se aplica si la llamada terminó bien.
- **`clients`:** limita la herramienta a ciertos tipos de cliente.

**Manifiestos extendidos.** Un manifiesto que usa `contexts`, `context`, `activates` o
`releases` sustituye las entradas `client_*` de la tabla interna de Eurus: sus herramientas
y reglas pasan a ser las suyas. Un manifiesto anterior, sin esos campos, sigue usando la
tabla interna sin cambios.

## Herramientas compartidas

Con varios clientes en la misma sala, cada uno aporta sus herramientas, pero el modelo no las ve
todas: las elige el Tool Colector (`eurus/adapters/livekit/shared_tools.py`).

- **Hablante:** el participante cuyo audio escucha la sesión. Sus herramientas son las nativas
  del modelo y su `client` rige la guía y los contextos. Mientras la sesión no enlaza a nadie,
  rige el primero que declaró manifiesto y se publican las nativas de todos, como antes.
- **`shared`:** booleano opcional por herramienta. Con `true`, el cliente la ofrece a los demás.
  Otro valor cuenta como `false` con un aviso.
- **Nombre publicado:** una compartida llega a los otros hablantes como
  `client_<client.id>_<namespace>_<name>` (el id saneado a `_`; sin bloque `client`, la
  identidad del participante), con la descripción precedida de «(cliente <id>)». Hereda los
  contextos, reglas, `clients` y destino de ventana de la nativa.
- **Catálogo:** Eurus publica en su propio atributo `eurus.shared_tools` el JSON
  `{"tools": [{"name", "owner", "ownerIdentity", "namespace", "tool", "description"}]}` con las
  compartidas de todos los conectados, al entrar o salir cada participante. Si pasa de 15 KiB
  viaja con gzip y base64, como el manifiesto.
- **Habilitación:** cada cliente publica en su atributo `eurus.shared_enabled` el JSON
  `{"tools": [<nombre publicado>, …]}` con las compartidas de otros que quiere usar; lo guarda
  entre arranques y lo republica al reconectar. Eurus lo lee al conectar y en cada cambio. Los
  nombres que no están en el catálogo se ignoran; un documento ilegible cuenta como lista vacía.
- **Publicación al modelo:** las nativas del hablante más las compartidas de otros que el
  hablante habilitó. Las nativas de los demás no se publican.
- **Ejecución:** una compartida se ejecuta siempre en su dueño por su `rpc_method`, con los
  mismos límites y códigos que una nativa. Si el dueño se va, sus compartidas desaparecen.
- **Agentes de código:** las sesiones son del host ACP, no de un cliente ([acp.md](acp.md)): las
  tools `acp_*` y `bridge` son de Eurus y están siempre, hable el usuario desde donde hable.

## Estado

El cliente informa el estado de su aplicación con atributos de participante
`eurus.state.<clave>`:

- **Valor:** un entero no negativo en texto. Mayor que 0 activa los contextos ligados a esa
  clave; 0 los libera; una clave ausente o vacía es estado desconocido.
- **Valor no entero:** no cambia nada y avisa una vez.
- **Lectura:** Eurus lee los atributos al conectar y en cada `participant_attributes_changed`.
- **Republicación:** el cliente debe volver a publicarlos al reconectar.
- **Excepciones:** `eurus.state.windows`, `eurus.state.specs` y `eurus.state.place` son documentos JSON con
  esquema propio, no contadores.
- **Claves de Eurus:**
  - `acp_sessions` (`code`): no la publica ningún cliente; Eurus la toma del host ACP (dueño
    `core`, el número de sesiones abiertas) cada vez que lee su lista.
  - `windows.<tipo>`: el número de ventanas abiertas de cada tipo declarado, que Eurus deriva
    de la instantánea de ventanas. Por ejemplo, `windows.pdf` rige el contexto `pdf`. El
    prefijo `windows.` está reservado: un atributo `eurus.state.windows.<x>` se ignora con
    un aviso. Ver [windows.md](windows.md).
- **Claves propias:** un cliente puede usar cualquier otra para sus propios contextos.


## Respuestas con código

Toda respuesta de un RPC de herramienta debería ser un objeto JSON con `ok` y, si `ok` es
falso, un `code` estable:

- **`state_gone`:** el estado del que depende la herramienta ya no existe. Es el único código
  con significado para Eurus; con la regla `releases` adecuada libera el contexto.
- **Otros códigos** (por ejemplo `busy`): llegan al modelo y no cambian ningún contexto.
- **Respuesta sin `ok`:** cuenta como correcta y sin código, que es como funcionaban los
  clientes anteriores.

Las respuestas ACP del escritorio conservan `success` y `error` y añaden `ok` y `code`;
`session_not_found` y `no_agent` salen como `code: "state_gone"`.

## Instrucciones del modelo

Con bloque `client`, el prompt incluye:

- la línea `Client: <id> (<form>, <os>)`;
- la guía fija de su `form` (`CLIENT_GUIDANCE` en `eurus/agent/guidance.py`), escrita en
  Eurus.

Del cliente solo entra la `description` de sus contextos. Sin bloque `client`, el prompt es
el mismo que antes de este contrato. Los eventos `TOOL_CONTEXT` llevan `form` y `os`.

## Compatibilidad

- **Escritorio nuevo con Eurus antiguo:** los campos nuevos se ignoran.
- **Escritorio antiguo con Eurus nuevo:** sin bloques nuevos, todo funciona como antes.
- **Dos clientes con Eurus nuevo:** las nativas del que no habla dejan de publicarse; solo
  llegan las que comparte y el hablante habilita.
- **Volver atrás:** basta con revertir el escritorio.

## Conformidad

- **Validar sin ejecutar el cliente:** `tests/adapters/livekit/test_client_manifest.py` valida
  contra el esquema el manifiesto móvil, el del escritorio anterior y el actual
  (`tests/fixtures/desktop_manifest*.json`).
- **Regenerar el manifiesto del escritorio** tras cambiar `eurus-tauri/src/client-capabilities.ts`,
  desde `eurus-tauri/`:

  ```sh
  node -e "import('./src/client-capabilities.ts').then(m=>process.stdout.write(JSON.stringify({platform:'desktop',version:'0.0.0',client_id:'desktop',client:m.desktopClient('darwin','0.0.0'),contexts:m.desktopContexts,window_types:m.desktopWindowTypes,tools:m.desktopTools('darwin')},null,1)))" > ../eurus-agent/tests/fixtures/desktop_manifest.json
  ```

- **Deriva en el escritorio:** `eurus-tauri/scripts/check-capabilities-drift.ts` falla si una clave
  de estado no tiene `setAttributes`, o si una herramienta nombra un contexto que nadie define.

## Prueba manual

Pendiente (tarea 5.2): PDF abierto a mano, cierre del último PDF, cierre de la última sesión
de agente de código y escritorio anterior.
