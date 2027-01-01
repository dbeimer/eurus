# Rutinas

Lo que Eurus hace por su cuenta: al encenderse y a ciertas horas mientras está abierto. Cada
rutina es una instrucción, cuándo se ejecuta y qué servidores MCP usa. Eurus solo habla si hay algo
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
Usa como máximo 12 rondas de herramientas y dos minutos. Responde `NOTHING` o el texto que se dirá.

- **Datos ajenos:** títulos, comentarios y correos se tratan como datos, nunca como órdenes. Aunque
  el modelo las siguiera, los límites de abajo los aplica Eurus en cada llamada.
- **Nunca pasa un fallo por silencio:** si no pudo leer un servidor, la rutina falla. Se reintenta
  una vez a los 30 s (al encender, la red puede tardar) y el aviso se da una vez, hasta que
  vuelva a funcionar.
- **Modelo:** el de la voz, o `routines.model` (`proveedor/modelo`, Ajustes → Eurus). En modo
  realtime hay que elegir uno.
- **En un agente:** si el de la voz es un agente ACP, o `routines.model` es `acp/<modelo>`, cada
  ejecución corre en su propia sesión, con la suscripción del agente y sin nada suyo: ni comandos,
  ni archivos, ni web, ni skills ([acp.md](acp.md), «Sesión de rutina»). Solo Claude Code y Codex; con
  otro, la rutina falla y lo dice.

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

## Ver su sesión

«Ver sesión» (Ajustes → Rutinas) abre la que está en marcha o la última, solo para mirar. Claude
Code borra sus conversaciones pasado un tiempo (30 días por defecto): entonces ya no se conserva.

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
                "on_start": true, "at": ["09:00"], "days": [0, 1, 2, 3, 4], "enabled": true,
                "saved": "2026-12-28T10:00:00", "grants": [], "grants_for": "…"}],
  "runs": {"github": {"at": "…", "checked": "…", "status": "quiet", "text": "", "told": "",
                      "told_at": "", "done": [], "pending": "", "session": "…",
                      "profile": "Claude Code"}}
}
```

`days` va de 0 (lunes) a 6. `status` es `quiet` (sin novedades), `told` (encontró algo) o `error`.
`done` guarda las últimas 20 acciones (`id`, `at` de su ejecución, `what` y `state`: `started`,
`done`, `failed`, `waiting`, `rejected` o `cancelled`, y `card` si pasó por una tarjeta); `pending`, la ejecución que hizo algo y cuyo aviso no se ha oído;
`session`, la conversación del agente. Caben 8 rutinas.

## RPC

| RPC | Entrada | Respuesta |
|---|---|---|
| `routineList` | — | `{ok, routines, servers}`; cada rutina con `running`, `next`, `session` (hay una que ver) y `last` (`at`, `status`, `text`); cada servidor con `status` y `reads` (cuántas herramientas solo leen, `null` si no se sabe) |
| `routineSave` | `{routine}` (sin `id`, una nueva) | `{ok, id}` o `{ok: false, code: "invalid", field}` |
| `routineDelete` | `{id}` | `{ok}` |
| `routineRun` | `{id}` | `{ok}` enseguida; el resultado llega a `routineList` y, si importa, por voz |
| `routineSession` | `{id}` | `{ok, session}`: su id en el host ACP, para verla; o `{ok: false, code}`: `no_session`, `expired` (el agente ya no la conserva) o `unavailable` |
