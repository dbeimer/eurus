# RPC `notify`: avisos de voz desde el cliente

Cualquier cliente de la sala puede pedir a Eurus que diga un aviso. El aviso entra en la misma
cola de voz proactiva que los avisos internos (ver «Voz proactiva» en `architecture.md`) y se
dice en el siguiente momento seguro: con el asistente escuchando, sin nada sonando, con el
usuario en silencio y tras la gracia. Lo registra `eurus/adapters/livekit/notify_rpc.py`.

## Contrato

| Campo | Tipo | Obligatorio | Uso |
|---|---|---|---|
| `source` | texto | sí | Origen del aviso (`specs`, `test`...). Agrupa y limpia. No puede ser el de una fuente interna registrada. |
| `kind` | texto | sí | Tipo libre que el origen interpreta (`task_done`, `ping`...). |
| `text` | texto | sí | Lo que hay que contar. Más de 1000 caracteres pasa por `offload`. |
| `key` | texto | no | Clave única dentro de `source`. Un `key` que ya espera es un duplicado. Sin él, cada llamada es un aviso nuevo. |
| `project` | texto | no | Carpeta del proyecto. Si la sesión de código puenteada con Eurus trabaja en ella (o en un worktree suyo), el aviso se descarta. |
| `priority` | texto | no | `report` (por defecto), `digest` o `urgent`; ver «Niveles». Cualquier otro valor se rechaza. |
| `subject` | texto | no | De qué cosa trata el aviso (un repositorio, una compilación). Por defecto, `source`. Decide el foco y la presentación (ver «Cómo se dice»). |
| `origin` | texto | no | El tema concreto. Dos avisos del mismo `source` y `origin` que esperan juntos se combinan en uno, con los contenidos en orden. Por defecto, `key`: cada aviso es su propio tema. |
| `supersedes` | booleano | no | `true`: este aviso deja obsoleto al que espera con su mismo `origin`; solo se dice el nuevo. Si ese ya sonaba, Eurus corta su audio y sigue con el nuevo. |
| `hold` | número | no | Segundos que espera desde la primera llegada del tema antes de decirse, para reunir lo que llega casi a la vez. Por defecto, el de `mailbox.sources` de `config.yaml` (0). |
| `expires` | número | no | Segundos desde la primera llegada tras los que se descarta sin decirse (`reason: "expired"`). Por defecto, nunca. |

Respuestas:

- `{"ok": true}`: encolado.
- `{"ok": true, "duplicate": true}`: ese `key` ya esperaba; no se encola otra vez.
- `{"ok": true, "silenced": true}`: la sesión puenteada trabaja en `project`; no se encola.
- `{"ok": false, "error": "..."}`: payload inválido, falta un campo, prioridad desconocida
  u origen reservado. No se encola nada.

Si Eurus no está en la sala, la llamada falla y el cliente decide si reintenta: la cola vive en
memoria y no guarda nada en disco.

## Niveles

| Nivel | Cuándo sale | Cómo |
|---|---|---|
| `question` | Delante de todo; solo fuentes internas (permisos, preguntas de agentes). | Eurus la pregunta y espera. |
| `urgent` | En el siguiente momento seguro, delante de los informes y aunque haya una pregunta abierta. Nunca corta a nadie. | Eurus no lo cuenta: dice de qué trata y pregunta si verlo ahora o después. Queda en el resumen; con «ahora» lo lee de ahí. |
| `report` | En el siguiente momento seguro (por defecto). | Una o dos frases. |
| `digest` | Nunca por sí solo: espera al resumen. | Parte `notices` de la tool `state`. Una línea `[Estado]` le dice a Eurus cuántos esperan, y él decide por el contexto de la charla cuándo contarlos (se cerró un tema, el usuario pregunta qué hay, se despide). Leer la parte por su nombre los entrega; una lectura general solo los cuenta. |

El nivel de un aviso es el de su entrada; si no lo trae, el de `mailbox.sources.<fuente>` o
`….kinds.<tipo>.priority` en `config.yaml`. Por defecto todo es `report`.

**Espera tras una pregunta de Eurus.** Si lo último que dijo Eurus acaba en pregunta, la cola
no dice nada durante `conversation.answer_wait_seconds` (10 s; Ajustes → Conversación; 0 lo
apaga). La espera termina en cuanto el usuario habla. Si se agota sin respuesta, el aviso sale y
Eurus recuerda la pregunta al final. Lo urgente y lo que continúa lo que ya se estaba diciendo
no esperan.

## Cómo se dice

Los avisos de un mismo `source` que esperan juntos salen en una sola intervención: el modelo
los resume en una o dos frases, sin leer rutas ni código. Orígenes distintos salen por
separado, en orden de llegada. Delante van siempre las preguntas abiertas (permisos) y las
respuestas de la sesión puenteada. Un aviso de más de 300 s se dice de forma genérica. Si el
usuario habla mientras suena, el aviso se descarta; si se corta sin que hable, se repite hasta
dos veces. Caben 8 avisos por origen; el más antiguo se descarta.

Al encolarse, el aviso queda además en el historial del modelo (`source · kind · key=…: text`),
aunque luego no llegue a decirse: los turnos siguientes pueden referirse a él.

Cada aviso llega al modelo como una línea `[notification]` cuyo formato depende del foco:
el resultado solo si su `subject` está en foco (puente activo, el último al que el usuario se
dirigió con una tool dentro de `mailbox.focus_window`, o el único abierto de su fuente); «sobre
«tema» (nombre)» la primera vez que se habla de él; «sobre «tema»» después. Para los avisos de
un cliente el tema es el `kind` y el nombre el `source`. Un aviso con el `origin` de lo que Eurus
está diciendo lo continúa, sin esperar la gracia; con `supersedes: true`, corta el audio propio
y sigue de inmediato con el estado nuevo.

`resetContext` vacía la cola entera. Salir del modo código solo borra los avisos de los
agentes de código.

Cada cambio de etapa emite el evento `NOTICE` con `stage` (`received`, `spoken`, `stale`,
`dropped`), `source`, `kind`, `key` y `text`. Cuando `stage` es `dropped` añade `reason`:
`merged` (combinado con otro del mismo origen), `superseded` (lo sustituyó uno más reciente),
`expired` (caducó antes de decirse), `check` (dejó de valer justo antes de salir), `limit`
(el origen superó 8 avisos), `cleared` (se vació la cola) o `user` (el usuario habló o cortó).
Un cliente que no conoce `reason` lo ignora sin más.

## Desde una ventana de la app

```js
await window.eurus.agentRpc("notify", { source: "specs", kind: "task_done", text: "Terminó la spec X." })
```

`agentRpc` va por `agent:rpc` a la ventana de entrada, que llama a `performRpc` sobre Eurus.

## Origen `specs` (app de escritorio)

`SpecsNotifier` (`eurus-tauri/src-tauri/src/specs.rs`) vigila los proyectos de las pestañas de
la ventana de specs, abierta o no, y lee el `tasks.md` de cada cambio activo:

- `manual_test_pending`: solo quedan abiertas tareas que mencionan «manual»; dice cuántas van hechas.
- `change_complete`: todas las tareas marcadas.

Cada nivel se avisa una vez (`key` = árbol, cambio y nivel) y vuelve a avisarse si el cambio
baja y sube otra vez. Lo que ya estaba así al arrancar o al abrir una pestaña no se anuncia.
Manda `project`: mientras la sesión puenteada trabaje en ese proyecto, Eurus lo calla (esa
sesión ya cuenta su avance); una sesión solo mirada desde su panel no lo calla.

Un aviso de tarea terminada de una sesión que ya se dijo no se vuelve a decir aunque la app lo
reenvíe (Eurus recuerda las últimas 200).

## Origen `shortcuts` (app iOS)

Las tools `client_shortcuts_*` responden siempre al momento, con el `run_id` que el atajo recibe
en su diccionario de entrada. Cada atajo tiene un modo en Ajustes. «Espera la respuesta» (por
defecto): `{ok, pending, run_id}`; la respuesta llega cuando el atajo llama a la acción «Notificar
a Eurus» (App Intent de la app, parámetros `run_id` y resultado), que llama a `notify` con
`key` = `run_id` y `kind` `shortcut_done`, sin límite de tiempo. «Solo lo inicia»:
`{ok, started, run_id}` y no llega respuesta. En los dos, si falla o se cancela, la vuelta
`x-error`/`x-cancel` avisa sola (`shortcut_error`, `shortcut_cancelled`). Sin la app conectada
a la sala, la acción falla en el atajo con «Eurus no está conectado».

## Notificaciones de escritorio

Cada entrega de la cola avisa además al cliente con `proactiveNotice`; ver
[notifications.md](notifications.md).
