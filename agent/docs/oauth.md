# Conexiones OAuth

La app de escritorio es la dueña de las conexiones OAuth del usuario
(`desktop/src-tauri/src/oauth.rs`). Inicia sesión en el navegador, guarda los tokens en el
Llavero de macOS (servicio `ai.eurus.oauth`, una entrada por conexión) y los renueva. Eurus
nunca guarda tokens: los pide cuando los usa.

Un cliente registrado a mano puede tener secreto. Se escribe en Ajustes → MCP y va al Llavero
(servicio `ai.eurus.oauth.client`, una entrada por `client_id`): los servidores que usan el mismo
cliente lo comparten. No va en el JSON del servidor, que viaja en los metadatos de la sala.

Hoy una conexión es un servidor MCP HTTP de Ajustes → MCP con `auth: "oauth"`, y su id es el
del servidor. La misma pieza servirá para proveedores de modelos («presets» con endpoints
fijos).

## RPC (sala LiveKit)

| Método | Dirección | Payload | Respuesta |
| --- | --- | --- | --- |
| `oauthToken` | Eurus → app | `{id, refresh}` | `{ok: true, access_token, expires_at}` o `{ok: false, code: "needs_auth" \| "error"}` |
| `oauthConnect` | Eurus → app | `{id}` | estado de la conexión (abre el navegador del Mac) |
| `oauthChanged` | app → Eurus | `{id, status}` | `{ok, code}`: `connected` conecta el servidor, el resto lo retira |

- **`refresh: true`:** Eurus lo pide tras un 401. La app renueva antes de responder.
- **`needs_auth`:** no hay sesión, o el servidor rechazó la renovación. Nunca abre el navegador.
- **Lo que nunca sale de la app:** el token de refresco, el registro del cliente y el secreto.
- **`expires_at`:** segundos epoch, o `null`. Eurus renueva 60 s antes.

En la app, por `window.eurus`: `oauth:status`, `oauth:connect`, `oauth:paste`,
`oauth:disconnect` y `oauth:token`, más el evento `oauth:status`. Los estados son
`connected`, `pending` (navegador abierto), `needs_auth` y `disconnected`; `hasSecret` dice si el
cliente tiene un secreto guardado, nunca cuál.

## Límites

- Callback solo en `127.0.0.1` del Mac: no hay inicio de sesión desde el iPhone (device code).
- Cada «Conectar» vuelve a registrar el cliente (DCR) con un puerto nuevo.
- Si el token de acceso pasa por LiveKit Cloud, va cifrado (TLS). Con el servidor local no sale
  del Mac.
