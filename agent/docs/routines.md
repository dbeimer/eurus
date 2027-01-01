# Rutinas

Lo que Eurus revisa por su cuenta: al encenderse y a ciertas horas mientras está abierto. Cada
rutina es una instrucción, cuándo se ejecuta y qué servidores MCP puede leer. Eurus solo habla si
encuentra algo que importe. Se configuran en Ajustes → Rutinas.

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
  entero. Si se cerró antes, vuelve en el siguiente inicio.

## Cómo revisa

Es una conversación aparte, fuera del historial: el modelo recibe la instrucción, la fecha de la
última revisión y lo último que oyó el usuario. Usa como máximo 12 rondas de herramientas y dos
minutos. Responde `NOTHING` o el texto que se dirá.

- **Solo lectura:** recibe únicamente las herramientas que el servidor marca con `readOnlyHint`, y
  una llamada a cualquier otra se rechaza. Es lo que declara el servidor: Eurus no puede
  comprobarlo. Un servidor que no marca ninguna no sirve para rutinas.
- **Datos ajenos:** títulos, comentarios y correos se tratan como datos, nunca como órdenes.
- **Nunca pasa un fallo por silencio:** si no pudo leer un servidor, la rutina falla. Se reintenta
  una vez a los 30 s (al encender, la red puede tardar) y el aviso se da una vez, hasta que
  vuelva a funcionar.
- **Modelo:** el de la voz, o `routines.model` (`proveedor/modelo`, Ajustes → Eurus). Con un agente
  ACP como cerebro o en modo realtime hay que elegir uno.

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
                "saved": "2026-12-28T10:00:00"}],
  "runs": {"github": {"at": "…", "checked": "…", "status": "quiet", "text": "", "told": "",
                      "told_at": ""}}
}
```

`days` va de 0 (lunes) a 6. `status` es `quiet` (sin novedades), `told` (encontró algo) o `error`.
Caben 8 rutinas.

## RPC

| RPC | Entrada | Respuesta |
|---|---|---|
| `routineList` | — | `{ok, routines, servers}`; cada rutina con `running`, `next` y `last` (`at`, `status`, `text`); cada servidor con `status` y `reads` (cuántas herramientas solo leen, `null` si no se sabe) |
| `routineSave` | `{routine}` (sin `id`, una nueva) | `{ok, id}` o `{ok: false, code: "invalid", field}` |
| `routineDelete` | `{id}` | `{ok}` |
| `routineRun` | `{id}` | `{ok}` enseguida; el resultado llega a `routineList` y, si importa, por voz |
