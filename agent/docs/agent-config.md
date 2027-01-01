# Configuración remota de Eurus

El cliente de escritorio consulta y cambia los ajustes de Eurus desde la pestaña «Eurus» de
Ajustes, sin editar `config.yaml` a mano ni reiniciar el worker. Eurus es la única fuente de
verdad: publica el esquema (tipos, opciones, límites, descripción) y valida cada cambio con las
mismas reglas que al arrancar. El cliente solo pinta el formulario.

## Archivos y qué prevalece

- `eurus/config/config.yaml`: el archivo del usuario, con sus comentarios. Nunca se reescribe.
- `storage/config.overrides.yaml`: los cambios guardados desde el cliente, como mapa anidado con
  solo las claves cambiadas. No se versiona (`.gitignore`).

`load_settings()` combina los dos: los mapas se mezclan por clave y las listas y escalares se
sustituyen. Para un ajuste presente en ambos prevalece el cambio del cliente. Worker, consola y
`mcp_cli` leen la misma combinación. Sin archivo de cambios todo es como antes.

Un archivo de cambios dañado o con un valor que ya no valida (por ejemplo tras actualizar Eurus)
hace fallar la carga antes de adquirir recursos, con un error que nombra el ajuste y el archivo y
dice cómo quitarlo; nunca contiene credenciales.

### Ajustes por voz: la tool `settings`

Eurus cambia sus propios ajustes cuando se lo piden. La tool `settings` trabaja sobre el mismo
`AgentConfig` que el RPC (el worker lo deja en `agent.config`), así que alcanza todo el esquema
con las mismas reglas: solo lectura rechazado, validación completa, `live` al instante y el resto
pendiente de reinicio. La lista de ajustes no va en el prompt: Eurus la busca cuando hace falta.

| Acción | Qué hace |
|---|---|
| `list` | Sin `key`: secciones y cuántos ajustes tiene cada una. Con una palabra en `key`: hasta 15 ajustes cuya clave, sección o descripción la contienen (sin tildes ni mayúsculas), con su valor. |
| `get` | Valor, tipo, límites u opciones, y si pide reinicio (`needs_restart`, `restart_pending`). |
| `set` | Convierte el texto al tipo del ajuste (`true`/`false`, número, opción, lista separada por comas) y guarda en `storage/config.overrides.yaml`. Responde `applied` o `needs_restart`. |
| `reset` | Quita el cambio: vuelve al valor de `config.yaml`. |

`files.roots` (amplía lo que Eurus puede leer) y cualquier clave con nombre de credencial
responden `needs_confirmation` hasta que la llamada lleva `confirmed=true`, que Eurus solo pone
tras un sí del usuario. Ninguna credencial es editable hoy; la regla cubre las que se publiquen.

`code_agents.auto_reply` y `reading.auto_resume` están también en el registro de interruptores:
por voz se guardan como cualquier ajuste y el registro (`Switch.value`, el atributo
`eurus.settings`) se pone al día. `tool_scripts.enabled`, de solo lectura en el esquema, sigue
por el registro. Sin worker (consola) no hay `AgentConfig` y la tool solo ve los interruptores.
Código: `eurus/tools/settings_tool.py`.

### Interruptores por voz: `storage/settings.json`

Los interruptores registrados (`tool_scripts.enabled`, `code_agents.auto_reply`,
`reading.auto_resume`; `eurus/application/settings_registry.py`) se cambian por voz con la tool
`settings` y se guardan como JSON plano `{"<clave con puntos>": valor}` en
`storage/settings.json` (no se versiona). `load_settings()` lo aplica justo después del YAML y
antes de los cambios del cliente, solo para claves registradas: una clave que ya no existe se
ignora con un aviso en el log, y un valor que ya no valida falla el arranque nombrando la clave y
el archivo. `settings(list)` muestra el origen de cada valor (`yaml` o `voz`). Para volver al
YAML, borra el archivo.

La pestaña «Agente» de Ajustes muestra los mismos interruptores: lee el RPC `settingsList`
(`{"settings": [{key, description, kind, choices, value, source}]}`) y cambia con `settingsSet`
(`{key, value}` → la misma respuesta que `settings(set)`, p. ej. `invalid_value`). Cada cambio,
por voz o por RPC, publica el atributo `eurus.settings` (`{key, value, n}`) y la pestaña relee.
Código: `eurus/adapters/livekit/settings_rpc.py`; en el escritorio, `AgentSwitches.tsx`.

**Restablecer**: desde el formulario, el botón «restablecer» de un ajuste con origen `client`
envía `null` para esa ruta y vuelve al valor de `config.yaml`. Para volver atrás del todo, borra
`storage/config.overrides.yaml`.

## RPC

Los dos RPC se registran en `eurus/bootstrap/worker.py` (`_register_rpc`) y los acepta cualquier
participante de la sala, igual que `setBridge`. La lógica vive en `eurus/config/remote.py`.

### `getAgentConfig`

Petición: `{"offset": 0}` (opcional). LiveKit limita cada respuesta a 15 KiB, así que el esquema
se entrega en páginas de 40 ajustes; `next` es el `offset` de la siguiente o `null` en la última.
Cada página trae los valores y el origen de sus propios ajustes; credenciales y `pendingRestart`
van completos en todas.

```json
{
  "schema": [
    {"path": "pipeline.tts_provider", "type": "choice", "section": "Motores",
     "description": "Síntesis de voz.", "apply": "session", "readonly": false,
     "choices": ["elevenlabs", "phonon", "macos_tts"]}
  ],
  "values": {"pipeline.tts_provider": "phonon"},
  "origin": {"pipeline.tts_provider": "file"},
  "credentials": [{"name": "EURUS_OPENROUTER_API_KEY", "set": true, "required": true}],
  "pendingRestart": [],
  "next": 40
}
```

- `type`: `text`, `number`, `integer`, `boolean`, `choice` (con `choices`), `list` (de textos)
  o `lines` (textos que pueden llevar comas: uno por línea).
  `number` e `integer` pueden traer `min` y `max`.
- `apply`: `live` surte efecto en la sesión en curso; `session`, en la próxima sesión de sala
  (el worker carga la configuración al empezar cada sesión, no al arrancar el proceso).
- `when` (opcional): `{ruta: valor}` que deben cumplirse para que el ajuste se use, por ejemplo
  `{"voice.mode": "pipeline", "pipeline.stt_provider": "macos_stt"}`. El cliente agrupa así el
  pipeline: el selector del que dependen otros ajustes (modo, motor, activación) va en la cabecera
  de su sección, solo se ven los ajustes del motor elegido y un `pendingRestart` de un motor sin
  uso no pide reinicio.
- `advanced` (opcional, solo si es `true`): ajuste de nicho o técnico (umbrales, tamaños,
  tiempos de espera, rutas). El cliente lo pliega en «Avanzado» dentro de su sección; la lista
  es `ADVANCED` en `schema.py`, y todo lo de solo lectura lo es.
- `origin`: `file` (`config.yaml`), `client` (archivo de cambios) o `default` (ninguno lo fija;
  el valor es el por defecto del componente).
- `credentials`: nombre, si está definida en el entorno y si la configuración activa la exige.
  Nunca el valor, ni parcial. Ningún RPC escribe credenciales; `.env` se edita a mano.
- `pendingRestart`: rutas `session` cambiadas en esta sesión; la lista vive en memoria y empieza
  vacía en la siguiente.

### `setAgentConfig`

Petición: `{"changes": {"ruta": valor}}`. `null` quita el cambio del cliente para esa ruta.

La petición se aplica entera o no se aplica:

1. cada ruta debe estar en el esquema (`unknown_setting`) y no ser de solo lectura (`read_only`);
2. se comprueban tipo y límites del esquema, y después la configuración completa resultante con
   `settings_from_dict`, igual que al arrancar (`invalid`, con `setting` y `message`);
3. solo entonces se escribe el archivo (temporal + `os.replace`) y se aplican los `live`.

Respuestas:

```json
{"ok": true, "applied": ["code_agents.auto_reply_limit"], "pendingRestart": []}
{"ok": false, "error": "invalid", "setting": "pipeline.tts_provider", "message": "pipeline.tts_provider: usa elevenlabs, phonon, macos_tts"}
{"ok": false, "error": "read_only", "setting": "pipeline.macos_stt.binary_path"}
{"ok": false, "error": "unknown_setting", "setting": "EURUS_OPENROUTER_API_KEY"}
```

## Qué se aplica al momento

Al abrir la sesión, el worker registra un aplicador por sección (`_agent_config`). Cada uno
actualiza en sitio lo que el componente ya lee en cada uso:

| Sección | `live` | Cómo se aplica |
|---|---|---|
| `code_agents` | `auto_reply`, `auto_reply_limit` | `AcpVoice.agents_cfg.update` |
| `bridge` | `name`, `aliases`, `fuzzy_threshold`, `spoken_cap`, `phrases.*` | `AcpVoice.cfg.update` |
| `pipeline.endpointing` | `mode`, `min_delay`, `max_delay` | `AgentSession.update_options(endpointing_opts=…)` |
| `files` | `roots`, `max_file_mb`, `max_image_side` | `agent.files.update` |
| `notes` | `enabled`, `vault` | `agent.notes.configure`: lo que se deja de usar sale del índice (docs/notes.md) |
| `screen` | `width` | `ScreenWatch.width` |
| `reading` | `max_file_mb`, `lead_seconds`, `resume_delay_seconds`, `auto_resume` | `Reader.opts.update` (solo con TTS local) |
| `conversation` | `resume_limit` | `transcript.configure` |
| `dataset` | `enabled`, `keep_days`, `max_mb` | `dataset.configure` (docs/dataset.md). El plazo se aplica al arrancar. |
| `tool_search` | `enabled`, `top_k`, `skills`, `learn_examples`, `core`, `locked` | `agent.configure_tool_search`: índice nuevo y `rebuild()` (docs/tool-search.md). Reutiliza el modelo de embeddings si no cambió. |
| `pipeline` | `stt_provider`, `tts_provider` | `swap_voice`: cierra el STT/TTS/VAD en uso (libera sus modelos locales, p. ej. `MlxWhisperSTT.aclose`) y después carga el nuevo en la sesión viva (`Agent.update_options`). En segundo plano: la voz no responde mientras carga. |
| `cognee` | — | `use`: dónde busca cognee en vez del índice propio (docs/cognee.md). Se lee al abrir la sesión. |
| `guests` | — | Invitados a los que Eurus cede la conversación (docs/guests.md). Se lee al abrir la sesión; no está en el esquema: se edita en `config.yaml`. |

Todo lo demás es `session`: el LLM y las opciones de cada motor, `voice.mode`, VAD,
interrupción y detección de turno, y las voces de Phonon y de lectura (se registran al cargar el
motor); se aplica al reconectar.

## Solo lectura

Se publican para verlos, pero Eurus rechaza cambiarlos con `read_only`:

- las secciones `mcp` (servidores, sin `headers_from_env`, `env` ni `headers`), `logging`,
  `context_windows`, `tool_contexts` y `tool_scripts` (el modo código ejecuta programas);
- las rutas de binarios, modelos, cachés, voces y transcript: `pipeline.macos_stt.binary_path`,
  `pipeline.phonon.model_path`, `voice_path`, `*.download_root`,
  `reading.voice_path`, `conversation.transcript` y el modelo de la búsqueda de tools
  (`tool_search.embeddings.*`).

Las voces de Phonon (`pipeline.phonon.voice`, `reading.voice`) se publican como `choice` con los
archivos `*.safetensors` de `storage/models/phonon-voices`; elegir una fija también su
`voice_path` a ese archivo. Una voz que no está en la carpeta se rechaza con `invalid`.

La excepción es `projects.dir` (carpeta de las fichas de proyectos, docs/projects.md): es
editable porque solo contiene Markdown que Eurus lee y escribe; se aplica en la siguiente sesión.
`notes.vault` también, por lo mismo; solo acepta una carpeta con `.obsidian`.

Motivo: la sala de LiveKit es de confianza para conversar, no para elegir qué programa ejecuta la
máquina de Eurus ni qué archivo carga. Nada de lo editable lanza procesos ni lee credenciales.

## Añadir un ajuste

Un ajuste nuevo en `config.yaml` necesita su `Field` en `eurus/config/schema.py` (o quedar bajo
una sección de solo lectura); `tests/config/test_schema.py` falla si falta. Si es `live`, añade
su sección a `NORMALIZERS` en `remote.py` y un aplicador en `worker._agent_config`. El cliente no
cambia.
