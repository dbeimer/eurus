# Terminales de Eurus: contrato con los clientes

Las terminales son de Eurus, el agente: shells reales en el servidor donde corre. Los clientes (la ventana de terminal del escritorio, el panel flotante del iPhone) son visores: las ven y escriben en ellas. Spec: `openspec/changes/add-native-terminal`.

```mermaid
flowchart LR
  H["Servicio de terminales<br/>eurus/terminals/host.py<br/>(shells, scrollback, run/read)"]
  A1["Eurus · llamada del escritorio"] -- socket Unix --> H
  A2["Eurus · llamada del iPhone"] -- socket Unix --> H
  D["Ventana de terminal<br/>(orb: src/lib/terminalClient.ts)"] -- LiveKit --> A1
  P["Panel flotante<br/>(eurus/TerminalPanel.swift)"] -- LiveKit --> A2
```

- **Servicio de terminales** (`eurus/terminals/host.py`): un proceso propio, compartido por todas las llamadas. El agente lanza un proceso por llamada, así que las shells no pueden vivir en él: morirían al colgar y dos llamadas no verían las mismas. El primer proceso de Eurus que lo necesita lo arranca (`python -m eurus.terminals.host`, socket `~/.eurus/terminals.sock`, solo el usuario; log `~/.eurus/terminals.log`). Vive hasta que se le mata; las shells con él.
- **Eurus** (`eurus/terminals/client.py`, `tools/terminal_tool.py`): sus tools `terminal`, `terminal_manage` (`list`, `close`), `terminal_open`, `terminal_read` hablan con el servicio. Funcionan igual hable el usuario desde donde hable, también en la consola. Si el servicio no arranca, `terminal` ejecuta en un proceso aparte (8 s, sin terminal).
- **Relé** (`adapters/livekit/terminal_relay.py`): en cada llamada, el agente atiende las RPC de visor de los clientes de su sala (abajo) y les envía la salida.
- **Mostrar** una terminal en la pantalla del usuario es del cliente: cada uno ofrece `terminal.show {id}` en su manifiesto (`client_terminal_show` para el modelo), y como el modelo ve las tools nativas de quien habla, se abre donde habla el usuario.

## Terminales

| `id` | Qué es | Directorio inicial |
|---|---|---|
| `eurus` | La terminal de Eurus | `$HOME` |
| `eurus:<nombre>` | Terminal con nombre (`[a-z0-9-]{1,32}`), creada por el usuario o por Eurus | `$HOME` o el `cwd` pedido al crearla |
| `session:<panelId>` | La de una sesión de agente de código del escritorio | el `cwd` que manda el escritorio al abrirla (el worktree de la sesión) |

La shell es `$SHELL -l` (o `/bin/zsh`) en una PTY real, sin las variables `EURUS_*`. Nace al abrirla por primera vez y vive hasta que alguien la cierra (`terminalClose`, `terminal_manage` close, el escritorio al cerrar la sesión dueña) o el usuario sale de ella. Cerrar una ventana o el panel no la termina.

Las terminales abiertas se guardan en `~/.eurus/terminals.json` (`[{id, cwd, title}]`). Si el servicio se reinicia, vuelven con su id, su carpeta (`$HOME` si ya no existe) y su título, pero con una shell nueva: lo que corría en ellas y su historial en pantalla no sobreviven. Las cerradas a propósito no vuelven.

## RPC de visor (cliente → agente)

Payload y respuesta JSON. Cualquier error responde `{"error": "<texto>"}`.

| Método | Payload | Respuesta |
|---|---|---|
| `terminalList` | `{}` | `{"terminals":[{"id","title","cwd","alive"}]}`: siempre `eurus` y las que estén vivas |
| `terminalOpen` | `{"id", "cwd"?}` (`cwd` solo cuenta si la crea) | `{"id"}` y empieza el stream (abajo) |
| `terminalInput` | `{"id", "data"}`: `data` en **base64** (bytes del teclado) | `{"ok":true}` |
| `terminalResize` | `{"id", "cols", "rows"}` (1–1000) | `{"ok":true}` |
| `terminalDetach` | `{"id"}` | `{"ok":true}`; corta el stream hacia quien llama: el usuario cerró la ventana, así que la shell termina si nadie más la mira (salvo `eurus`, la de Eurus, que siempre sigue) |
| `terminalClose` | `{"id"}` | `{"ok":true}`; termina la shell para todos |

## RPC hacia el visor (agente → cliente)

| Método | Payload | Cuándo |
|---|---|---|
| `terminalClosed` | `{"id"}` | La shell terminó; el stream de esa terminal se cierra |
| `showTerminal` | `{"id"}` | Tool `terminal.show` del manifiesto del cliente: mostrarla en su pantalla. Responde `{"id"}` o `{"ok":true}` |

## Salida: byte stream

Tras `terminalOpen`, el agente publica un byte stream con topic `terminal/<id>`, dirigido solo a quien llamó (uno por `(id, participante)`). Orden: primero `ESC[0m` + el scrollback acumulado (hasta 1 MiB, lo más reciente al final) y después cada bloque de salida (hasta 16 KiB) tal como llega. El visor lo escribe tal cual en su emulador. Un segundo `terminalOpen` del mismo visor reinicia el stream (scrollback otra vez). Si el participante sale de la sala, el agente corta sus streams sin cerrar ninguna shell.

Tamaño: la PTY tiene uno solo y manda la última pantalla que lo cambió. El iPhone lo publica al abrir y al cambiar su panel; la ventana del escritorio lo recupera al enfocarse.

## Ejecutar (tool `terminal` de Eurus)

El servicio escribe `Ctrl-U` + el comando + Enter en la PTY (los visores lo ven como si lo tecleara el usuario) y espera a que la shell vuelva a tener el primer plano y la salida lleve 150 ms quieta, o a `wait` (1–120 s, 30 por defecto). Devuelve lo que imprimió el comando en texto plano (sin secuencias ANSI, sin la línea del comando ni el prompt final), hasta 12 KiB, y si sigue en marcha. No hay código de salida.

Si el comando sigue en marcha al agotar `wait`, la respuesta lleva `running: true` y un `command_id` (`c1`, `c2`…), y el servicio lo vigila (`Host._watch`): cuando la shell recupera el primer plano y la salida lleva 150 ms quieta, difunde a todas las conexiones `{"ev": "done", "id", "command_id", "output"}` (el cliente de `client.py` los entrega a `on_done`). La tool `terminal` devuelve ese `command_id` y lo recuerda; `adapters/livekit/terminal_notice.py` convierte el `done` en un aviso `command_done` de la fuente `terminal` solo si el `command_id` es de un comando que lanzó Eurus: lo que el usuario teclea a mano en la terminal no avisa. El aviso lleva la terminal como sujeto, `(terminal, command_id)` como origen y el comando como tema; se descarta (`reason: "check"`) si Eurus ya leyó esa terminal con `terminal_read` tras acabar el comando. Formato, retención (1 s) y foco: [code-agents.md](code-agents.md), «Avisos». Al cambiar `host.py` hay que matar el servicio que corre para que el siguiente proceso arranque el nuevo. Si la terminal tiene un proceso en primer plano, responde `busy: …`. Una shell recién creada espera hasta 3 s a que su rc y su prompt terminen.

## Clientes

- **Escritorio** (`eurus-tauri`): la ventana de terminal (`TerminalWindow.tsx`) recibe los bytes por su canal binario (`terminal_attach`); el orb, que está en la sala, abre el stream y los pasa (`src/lib/terminalClient.ts`, `src-tauri/src/app/terminal.rs`). Al cerrar una sesión de agente de código, el escritorio llama `terminalClose` de su `session:<panelId>`.
- **iPhone** (`eurus/eurus/TerminalPanel.swift`, SwiftTerm): una ventana flotante por terminal sobre la pantalla de voz. Cada una se arrastra por su barra, se redimensiona por la esquina, se maximiza con doble toque y se minimiza a una burbuja en el borde derecho. Tocar una ventana la selecciona: pasa al frente, se marca con borde de acento y recibe el teclado. `+` en la barra abre la lista para otra terminal. Al volver del segundo plano cada ventana repite `terminalOpen`.

## Confianza

La sala es la frontera de confianza: quien esté en ella obtiene una shell del usuario con su entorno. Eurus ejecuta sin lista fija de comandos bloqueados y decide por el contexto (`agent/guidance.py`). El socket del servicio solo lo abre el usuario (permisos 600).
