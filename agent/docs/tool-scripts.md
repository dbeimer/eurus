# Modo código: scripts que llaman a las tools

Con `tool_scripts.enabled`, una tarea de varios pasos («busca el precio de X en tres tiendas y
dime la más barata») no pasa cada resultado por el modelo: Eurus escribe un script, lo ejecuta y
solo recibe lo que imprime. Los scripts llaman a las tools por la API local (`docs/tool-api.md`).

## Interruptor

`tool_scripts.enabled` (`false` por defecto). Apagado: `script_run` no se publica, la API no se
levanta, la guía no habla de scripts y `skill_run` se comporta como siempre. Encendido por
`config.yaml` o por voz («activa el modo código» → tool `settings`), todo entra en el mismo turno
y se conserva entre sesiones (`storage/settings.json`, ver `docs/agent-config.md`).

## Flujo

1. `script_run(purpose, code, language, args, timeout, approved)` escribe el código en
   `storage/tool_scripts/<AAAAMMDD-HHMMSS>-<slug del propósito>.py|.sh` (y `eurus_tools.py` al
   lado) y lo ejecuta con el mismo runner que `skill_run` (`uv run --script` o `bash`; 120 s por
   defecto, 600 s máximo) con la API levantada y `EURUS_TOOLS_URL`/`EURUS_TOOLS_TOKEN` inyectadas.
2. Devuelve `exit code: N` y la salida; si es larga, `offload` con preview de la cola y `recall`.
3. Un fallo (código ≠ 0) no lanza excepción; `timeout` mata el proceso y cierra la API.

Los scripts no están en un sandbox: corren con los permisos del usuario, igual que los de las
skills. El juez y la ventana «Scripts» son la mitigación.

## Juez de seguridad

Antes de ejecutar un script cuyo hash no está aprobado (`storage/skill_approvals.json`, clave
`tool_scripts/<archivo>`), un modelo lo revisa y responde `allow` o `deny` con un motivo:

- Modelo: `tool_scripts.judge` (`provider`, `model`) o, sin él, el modelo de voz.
- Niega: acciones destructivas ajenas al propósito, lectura de secretos (`.env`, `~/.ssh`,
  tokens), red a destinos que el propósito no justifica, shell crudo donde ya hay una tool.
- `allow`: aprueba el hash y corre sin preguntar; una repetición del mismo script no vuelve a
  pasar por el juez.
- `deny` o juez caído (error, respuesta que no es `allow`/`deny`): `needs_approval` con
  `reason: "deny"` o `"judge_unavailable"`. El asistente corrige el script o explica el motivo;
  solo un «sí» del usuario en un turno posterior, con `approved: true`, lo ejecuta y aprueba el
  hash (misma regla de turnos que `skill_run`).

## Acciones reservadas

Antes del juez, una lista determinista sobre el código y las tools que llama: `rm -r/-f`,
`shutil.rmtree` y `os.remove` (salvo en líneas que apuntan a `storage/tool_scripts`), `git push`, y
tools cuyo nombre encaje con `tool_scripts.reserved_tools` (`*send*`, `*mail*`, `*pay*`,
`*publish*`). Si encaja: `needs_approval` con `reason: "reserved"` y el motivo concreto, sin
llamar al juez; el juez nunca levanta una reservada.

## Ventana «Scripts»

Cada script que `script_run` ejecuta o rechaza se muestra completo (propósito, veredicto y
código) en una ventana de texto titulada «Scripts»: `client_content_show` la primera vez (el
texto queda en un archivo temporal, cuyo `path` devuelve) y después se reescribe ese archivo,
que la ventana sigue. Sin esa tool publicada (consola) no se intenta y
queda solo la frase hablada. La primera ejecución de un script de skill con el modo encendido
también se muestra.

## Registro, repeticiones y limpieza

- `storage/tool_scripts/log.jsonl`: una línea por ejecución (fecha, `purpose`, archivo, tools,
  veredicto, código de salida).
- La respuesta de `script_run` incluye `similar_purposes` (hasta 3, con fecha): propósitos
  anteriores con solapamiento de palabras (Jaccard ≥ 0.5) en los últimos 200 registros.
- Al arrancar se borran los scripts con más de `tool_scripts.keep_days` días (14); `log.jsonl` no.

## Reutilización y promoción a skill

La guía manda mirar primero el índice de skills: si ya hay un script guardado, `skill_run` con el
mínimo cambio. Si `similar_purposes` trae dos o más, el asistente propone guardarlo como skill
(`skill_manage` con el script en `scripts/` y un `SKILL.md` que diga cómo invocarlo); desde
entonces usa `skill_run`.

## Configuración

Ver `eurus/config/config.yaml` (`tool_scripts`). La sección es de solo lectura para el cliente
remoto (`docs/agent-config.md`): activar un modo que ejecuta programas es decisión local.
