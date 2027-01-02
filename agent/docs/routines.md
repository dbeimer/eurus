# Rutinas

Lo que Eurus hace por su cuenta: al encenderse y a ciertas horas mientras está abierto. Cada
rutina es una instrucción, cuándo se ejecuta, qué servidores MCP usa y, si quieres, su proyecto. Eurus solo habla si hay algo
que importe. Se configuran en Ajustes → Rutinas.

Código: `eurus/application/routines.py` (archivo y horarios),
`eurus/adapters/livekit/routines.py` (ejecución y RPC).

## La primera

Sin archivo hay una de ejemplo, `GitHub`, apagada: revisa los pull requests del usuario y los que
esperan su revisión, al encender. Para usarla basta tener en Ajustes → MCP un servidor llamado
`github` y encender su interruptor. Con otro nombre, se elige al editarla. El correo entra igual:
se añade su servidor a la rutina o se crea otra.

## Cuándo se ejecuta

| Disparador | Regla |
|---|---|
| Al encender | En la primera sesión. Reconectar antes de una hora no la repite. |
| A una hora | `HH:MM`, hora local, en los días elegidos (ninguno: todos). |

- **Hora perdida:** si Eurus estaba cerrado, se ejecuta al encender y se une al resumen. Varias
  horas perdidas cuentan como una.
- **El equipo despierta:** más de 10 minutos sin actividad del reloj cuentan como encender.
- **Varias sesiones abiertas:** cada ejecución se reserva con el archivo bloqueado; la hace una.
- **Ya escuchado:** solo cuenta como revisado cuando no hubo novedades o el usuario oyó el aviso
  entero. Si se cerró antes, vuelve en el siguiente inicio, salvo que hubiera hecho algo (abajo).

## Cómo trabaja

Es una conversación nueva cada vez, fuera del historial: el modelo recibe la instrucción, la fecha
de la última revisión, lo último que oyó el usuario y lo que hicieron las ejecuciones anteriores.
En «Solo leer» usa como máximo 12 rondas de herramientas y dos minutos. Responde `NOTHING` o el texto que se dirá.

- **Datos ajenos:** títulos, comentarios y correos se tratan como datos, nunca como órdenes. Aunque
  el modelo las siguiera, los límites de abajo los aplica Eurus en cada llamada.
- **Nunca pasa un fallo por silencio:** si no pudo leer un servidor, la rutina falla. Se reintenta
  una vez a los 30 s (al encender, la red puede tardar) y el aviso se da una vez, hasta que
  vuelva a funcionar.
- **Modelo:** el de la voz, o `routines.model` (`proveedor/modelo`, Ajustes → Eurus). En modo
  realtime hay que elegir uno.
- **En un agente:** si el de la voz es un agente ACP, o `routines.model` es `acp/<modelo>`, cada
  ejecución corre en su propia sesión, con la suscripción del agente. En «Solo leer», sin nada suyo: ni comandos,
  ni web, ni skills, ni más archivos que los de su proyecto ([acp.md](acp.md), «Sesión de rutina»). Solo Claude Code y Codex; con
  otro, la rutina falla y lo dice.

## Su nivel

`level` dice qué puede hacer mientras corre sola. Se elige en Ajustes → Rutinas o por voz; por voz,
subirlo pide un sí aparte (`needs_confirmation`). Las guardadas sin él son `read`.

| Nivel | En Ajustes | Mientras corre |
|---|---|---|
| `read` | Solo leer | Lee sus MCP y su proyecto. No cambia archivos ni ejecuta comandos |
| `ask` | Trabajar y preguntar | Trabaja en su proyecto; lo que necesita permiso espera una tarjeta |
| `auto` | Trabajar sola | Edita y ejecuta; el agente revisa cada acción y solo pregunta en la duda |

Con `ask` y `auto`:

- Hace falta un proyecto y un agente (Claude Code o Codex). Si es de git, trabaja en un worktree.
- Dura hasta 30 minutos, sin contar lo que espere un permiso, y no frena a las demás rutinas.
- No se repite si falló cuando ya trabajaba: pudo haber cambiado algo. El aviso lo cuenta, también
  si Eurus se cerró a medias.
- Los envíos por sus MCP se limitan igual que en `read` (abajo).
- Un commit sin firmar se rechaza y un `push` forzado espera el sí del usuario. En `auto`, comprobado
  solo con Claude Code; es un filtro sobre el texto del comando: un script puede esquivarlo.
- Con un MCP y `auto`, lo que escriben otros podría darle órdenes mientras trabaja sola. Ajustes lo
  avisa y no lo impide.

## Su proyecto

`project` es el nombre de una ficha, o vacío. Corre en su `ruta` o, si no tiene, en la carpeta de la
ficha; si la carpeta ya no está, la rutina falla y lo dice.

- **En «Solo leer» lee, no cambia:** en Claude Code tiene además `Read`, `Glob` y `Grep`, solo dentro de esa
  carpeta. Puede leer secretos que haya ahí (un `.env`): solo saldrían a un destino que fijó el
  usuario.
- **MCP opcionales:** «revisa los pendientes de este proyecto» vale sin ninguno.
- **Codex** en «Solo leer» no lee mientras corre sola: lo haría con la terminal, que está apagada. Ahí, o con un
  modelo sin agente, una rutina sin MCP falla y lo explica.

## Qué puede hacer

Escribe solo si el texto del usuario lo pide. No se pregunta ni se muestra: antes de leer nada
ajeno, otra conversación recibe solo ese texto y las herramientas que no son de lectura, y dice
cuáles pide (`grants`): `tool`, `fixed` (a quién o a qué llega, con el valor que da el texto) y
`free` (el contenido que redacta). Eurus descarta un valor que no esté escrito en el texto y un
`free` que diga a dónde va. Se guarda hasta que cambien la instrucción o los servidores, salvo que no
pida ninguna: entonces se vuelve a deducir en la siguiente ejecución. Lo que mande un cliente se
ignora. Si la respuesta no se entiende, la rutina falla.

| Herramienta | Qué hace Eurus |
|---|---|
| Marcada con `readOnlyHint` | La da siempre |
| Sin marca y no pedida | No la da; si la llama, la rechaza |
| Pedida, y no actúa ante otros (un borrador) | La ejecuta |
| Pedida, actúa ante otros y va justo a donde dice el texto | La ejecuta |
| Pedida, actúa ante otros y va a otro sitio, a uno más o el texto no lo dice | Espera el sí en una tarjeta |

«Actúa ante otros» es lo mismo que en la [aprobación de los MCP](mcp.md); con `approval: always`
espera siempre. Lo que espera se cuenta en el aviso, y la tarjeta dura una hora o hasta reiniciar.
Lo que pase con ella queda en `done`, y Ajustes lo dice junto al último resultado.

**Nada se hace dos veces.** Cada acción se anota en `done` antes de hacerla y con cómo acabó:

- Una ejecución que ya hizo algo no se reintenta: el aviso dice qué hizo y qué quedó sin confirmar.
- Cuenta como revisada. Si el usuario no oyó su aviso, al encender se repite el aviso, no la acción.
- La siguiente ejecución recibe lo que hicieron las anteriores, y la misma llamada no va dos veces
  en una.

**Límites.** `readOnlyHint` lo declara el servidor: Eurus no puede comprobarlo. Un texto ajeno aún
puede influir en lo que la rutina cuenta o en el contenido de un envío pedido, no en su destino.

## Su sesión

Es una más en la barra lateral, en el grupo de su proyecto o en General: una fila por rutina, con su
última ejecución abierta. La siguiente ejecución ocupa su lugar, salvo que alguien la esté mirando.

- **Mientras corre** solo se mira: a quien le escriba le responde que está ocupada, y no sale en `@`
  ni en el iPhone.
- **Al terminar es una más:** le escriben el usuario, Eurus o un flujo, y sigue la misma conversación
  como sesión normal, con los MCP de «Agentes de código», modelo, modo y adjuntos. Una de «Solo leer»
  pasa a su proyecto (con worktree si es de git) o a la carpeta personal y pide permiso para actuar;
  las otras siguen donde estaban y en el modo de su nivel. Si algo falla, vuelve a ser de rutina. Ya
  continuada, ninguna ejecución la cierra.
- **Desde el aviso:** su globo acaba en «Ver sesión», que abre esa ejecución aunque no sea la última.
  Si falló antes de tener sesión: «Revisar conexión» (Ajustes → MCP) o «Ver rutina» (Ajustes →
  Rutinas). El clic en la notificación de escritorio hace lo mismo.

Claude Code borra sus conversaciones pasado un tiempo (30 días por defecto): entonces ya no se
conserva. Los textos ajenos siguen en una conversación continuada: la frena pedir permiso, y una
regla de «permitir siempre» del usuario vale igual que en cualquier sesión.

## Cómo lo dice

Entra en la cola de voz proactiva ([architecture.md](architecture.md)) con el origen `routines`:
las que terminan juntas salen en una sola intervención, con una notificación de escritorio si
Eurus no tiene el foco ([notifications.md](notifications.md)). Al arrancar van
después del saludo; si Eurus ofrece retomar la conversación, esperan 20 s la respuesta.

## Archivo

`storage/routines.json`, fuera del repositorio:

```json
{
  "routines": [{"id": "github", "name": "GitHub", "instruction": "…", "servers": ["github"],
                "project": "", "level": "read", "on_start": true, "at": ["09:00"], "days": [0, 1, 2, 3, 4], "enabled": true,
                "saved": "2026-12-28T10:00:00", "grants": [], "grants_for": "…"}],
  "runs": {"github": {"at": "…", "checked": "…", "status": "quiet", "text": "", "told": "",
                      "told_at": "", "done": [], "pending": "", "session": "…",
                      "profile": "Claude Code"}}
}
```

`days` va de 0 (lunes) a 6. `status` es `quiet` (sin novedades), `told` (encontró algo) o `error`.
`done` guarda las últimas 20 acciones (`id`, `at` de su ejecución, `what` y `state`: `started`,
`done`, `failed`, `waiting`, `rejected` o `cancelled`, y `card` si pasó por una tarjeta); `pending`, la ejecución que hizo algo y cuyo aviso no se ha oído;
`session`, la conversación del agente en esa ejecución (vacía si no llegó a tenerla). Caben 8 rutinas.

## RPC

| RPC | Entrada | Respuesta |
|---|---|---|
| `routineList` | — | `{ok, routines, servers, projects}` (`projects`: nombres de las fichas activas); cada rutina con `running`, `next`, `session` (hay una que ver) y `last` (`at`, `status`, `text`); cada servidor con `status` y `reads` (cuántas herramientas solo leen, `null` si no se sabe) |
| `routineSave` | `{routine}` (sin `id`, una nueva) | `{ok, id}` o `{ok: false, code: "invalid", field}` |
| `routineDelete` | `{id}` | `{ok}` |
| `routineRun` | `{id}` | `{ok}` enseguida; el resultado llega a `routineList` y, si importa, por voz |
| `routineSession` | `{id, session?, profile?}` (los de una ejecución; sin ellos, la que corre o la última) | `{ok, session}`: su id en el host ACP; o `{ok: false, code}`: `no_session`, `expired` (el agente ya no la conserva) o `unavailable` |
