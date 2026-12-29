# API local de tools

Mientras corre un script con el modo código encendido (`tool_scripts.enabled`, ver
`docs/tool-scripts.md`), Eurus expone sus tools como una API HTTP local. El script las llama paso
a paso y solo lo que imprime vuelve al modelo: los resultados intermedios no entran al historial.

Código: `eurus/adapters/livekit/tool_server.py` (`ToolServer`); cliente generado en
`eurus/application/tool_scripts.py` (`render_client`).

## Alcance y vida

- Una API por ejecución, en `127.0.0.1` y un puerto libre; se cierra cuando el script termina,
  falla o agota su tiempo.
- Cada ejecución recibe un token propio (`secrets.token_urlsafe(32)`). Sin `Authorization:
  Bearer <token>` válido, 401 `unauthorized`. Con el script terminado, el token no vale (o la
  conexión se rechaza porque ya nadie escucha).
- Variables de entorno del script: `EURUS_TOOLS_URL` (p. ej. `http://127.0.0.1:53211`) y
  `EURUS_TOOLS_TOKEN`. Con el modo apagado no existen.

## Rutas

### `GET /tools`

```json
{"ok": true, "tools": [{"name": "web_search", "description": "…", "parameters": {"type": "object", …}}]}
```

`parameters` es el mismo esquema JSON que ve el modelo. Las tools excluidas no aparecen.

### `POST /tools/<nombre>`

Cuerpo: JSON con los argumentos. Respuesta: `{"ok": true, "result": "<salida completa>"}`.

La tool se ejecuta con la misma función, guardas, límites y eventos que una llamada del modelo
(por ejemplo `terminal` rechaza igual un comando peligroso). La salida llega **completa**: el
servidor deshace el recorte de `offload` (`recall_tool.restore`), así que el script ve el texto
entero y el historial del modelo no.

## Errores

`{"ok": false, "code": "<código>", "detail": "<texto opcional>"}`

| HTTP | `code` | Cuándo |
|---|---|---|
| 401 | `unauthorized` | Falta el token o no es el de esta ejecución |
| 403 | `forbidden` | La tool está en `tool_scripts.exclude` |
| 404 | `unknown_tool` | No hay una tool publicada con ese nombre |
| 400 | `invalid_arguments` | El cuerpo no es un objeto JSON o no cumple el esquema (`jsonschema`) |
| 502 | `tool_error` | La tool falló o rechazó la llamada; `detail` trae el mismo texto que vería el modelo |
| 504 | `timeout` | La tool tardó más de 120 s |

## Qué tools expone

Las publicadas al modelo en ese momento (propias, del cliente y MCP; los contextos activos
cuentan) menos `tool_scripts.exclude`. Por defecto se excluyen `script_run`, `skill_run`,
`skill_manage`, `new_conversation`, `compact_conversation`, `sleep`, `stay_silent`, `tool_context`, `permission_choose`,
`permission_describe`, `action_approve`, `recall` y `settings`. Un script no puede hacer lo que el modelo tampoco
podría hacer en ese momento.

Las herramientas compartidas de otro cliente (docs/client-contexts.md) aparecen con su nombre
publicado (`client_<cliente>_<namespace>_<name>`) solo si el hablante las habilitó; si no,
`unknown_tool`. La llamada llega al cliente dueño.

## Python: `eurus_tools.py`

Junto a cada script `.py` se escribe `eurus_tools.py` (stdlib pura: funciona aunque el script no
declare dependencias):

```python
import eurus_tools

hits = eurus_tools.web_search(query="zapatillas trail precio")  # devuelve `result`
try:
    eurus_tools.terminal(command="rm -rf /")
except eurus_tools.ToolError as error:
    print(error.code, error.detail)  # tool_error …
print([t["name"] for t in eurus_tools.list()])
```

Una función por tool, argumentos por nombre, la descripción como docstring. Los nombres que no
son identificadores Python se normalizan (`mcp-fs.read` → `mcp_fs_read`); una tool llamada `list`
o una palabra reservada solo se alcanza por HTTP. `ToolError(code, detail)` también cubre la
conexión caída (`code == "connection"`).

## Shell: `curl`

```bash
curl -s -H "Authorization: Bearer $EURUS_TOOLS_TOKEN" "$EURUS_TOOLS_URL/tools"
curl -s -H "Authorization: Bearer $EURUS_TOOLS_TOKEN" -H 'Content-Type: application/json' \
  -d '{"query": "zapatillas trail"}' "$EURUS_TOOLS_URL/tools/web_search"
```
