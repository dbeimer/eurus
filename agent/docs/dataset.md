# Registro para entrenar

Eurus puede guardar cada llamada a su modelo como ejemplo de entrenamiento. **Viene apagado**:
no guarda nada hasta que lo enciendas en Ajustes → Eurus → «Registro para entrenar» (o
`dataset.enabled: true` en `config.yaml`). Todo se queda en este equipo; nada se envía.

## Qué guarda y dónde

En `storage/dataset/` (código: `eurus/agent/dataset.py`):

- `AAAA-MM-DD.jsonl`: una línea por llamada, con lo que el modelo vio (toda la conversación
  hasta ese momento) y lo que respondió (texto y llamadas a tools), en formato de chat de OpenAI.
- `prompts/<hash>.txt` y `tools/<hash>.json`: el system prompt y los esquemas de las tools, una
  vez cada uno; la línea guarda solo el hash. `dataset.load(ruta)` los vuelve a unir.

Los archivos nuevos se crean con permisos `0600`. En la misma carpeta viven `synthetic/` y
`seed-logs-*.jsonl`, que no son del registro: ninguna limpieza ni borrado los toca.

## Ajustes

| Clave | Por defecto | Qué hace |
|---|---|---|
| `dataset.enabled` | `false` | Guardar las conversaciones para entrenar. Apagarlo deja de guardar; no borra. |
| `dataset.keep_days` | `0` | Al arrancar se borran los días más viejos. `0`: no se borra por antigüedad. |
| `dataset.max_mb` | `500` | Al superarlo Eurus deja de guardar y lo avisa una vez en el log. No borra nada. |

Los tres se cambian en Ajustes y valen al momento (el plazo se aplica en el siguiente arranque).

## Filtro de claves

Antes de calcular hashes y de escribir, `scrub()` cambia por `[redacted]`:

- claves con forma conocida: `sk-…`, `ghp_…`/`github_pat_…`, `AKIA…`, `xox?-…`, JWT,
  `Bearer <token>` y bloques `-----BEGIN … PRIVATE KEY-----`;
- el valor de pares `nombre=valor` o `"nombre": "valor"` cuyo nombre acaba en `password`,
  `secret`, `token`, `api_key`, `authorization` o `contraseña`;
- el valor real de las variables de entorno que acaban en `_KEY`, `_SECRET` o `_TOKEN`.

Límite: reconoce claves por su forma y su nombre. Lo que digas en la conversación (nombres,
direcciones, salud) se guarda tal cual; si no lo quieres guardado, deja el registro apagado.

## Limpieza y borrado

- **Por antigüedad**: con `keep_days` mayor que 0, al arrancar se borran los días más viejos y
  los `prompts/`/`tools/` que ya no cite ningún día.
- **A mano**: Ajustes muestra lo que ocupa («Guardado: 1,6 GB, 24 días») y el botón «Borrar lo
  guardado». RPC `datasetInfo` → `{ok, enabled, bytes, days, first, last}` y `datasetClear`
  (misma respuesta, ya vacía).

Aparte, `storage/traces/prompt_*.txt` (copias del system prompt para depurar) conserva solo
las 20 más recientes.
