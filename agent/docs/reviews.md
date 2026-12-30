# Cierre del día y de la semana

Un repaso corto para seguir enfocado en tus metas. Eurus pone lo que hiciste, te hace unas
preguntas y guarda tus respuestas en tu nota diaria o semanal. Al día siguiente, el resumen del
encendido parte de ahí.

Código: `eurus/application/reviews.py` (texto y fechas), `eurus/adapters/review_file.py` (registros
y notas), `eurus/adapters/livekit/reviews.py` (tool, oferta y resumen).

## Cuándo

- **Cuando lo pides o te despides hasta mañana**, con las palabras que sea: lo decide el modelo
  (`REVIEW_GUIDANCE`). Un «ahora vuelvo» no lo abre.
- **A tu hora:** con `reviews.day_at`, Eurus lo ofrece una vez si no lo hiciste. El día de
  `reviews.week_day` la oferta incluye la semana.
- **Si se apagó sin cerrar:** al encender, Eurus cierra el último día con trabajo solo con lo que
  dicen los registros, sin preguntas. Mira hasta 7 días atrás y solo desde tu primer cierre.

El día empieza a las 05:00: lo que haces de madrugada cuenta para el día anterior.

## De dónde sale cada cosa

| Parte | Registro |
|---|---|
| Avanzaste | `hechas.md` con esa fecha ([tasks.md](tasks.md)); una tarea se cuenta en un solo cierre |
| Trabajaste en | Último turno de ese día en el `avance.md` de cada tarea abierta |
| Quedó pendiente | Tareas abiertas que tocaste o que ya vencieron |
| Para mañana / Lo que viene | Tareas con `para` en el día (o la semana) siguiente y la primera de cada ficha activa |
| Metas | Sección `Metas` de `general.md` y de las fichas activas ([projects.md](projects.md)) |

El modelo recibe además las conversaciones del día, tus respuestas del cierre anterior y las de la
última semana. El semanal recibe los cierres diarios como estén en tus notas, con tus cambios.

## La nota

Si `projects.dir` está dentro de tu bóveda de Obsidian ([notes.md](notes.md)), es la misma
nota que abre Obsidian: carpeta, formato y plantilla de su plugin «Notas diarias», o de «Periodic
Notes» si lo tienes activo. Sin formato semanal, la semana va junto a las diarias como
`2026-W53.md`. Sin bóveda, van en `<projects.dir>/diario/`.

| La nota de ese día | Qué hace Eurus |
|---|---|
| No existe | La crea con tu plantilla y añade su sección. Una plantilla de Templater (`<%`) no se aplica |
| Existe | Añade `## Cierre del día` al final; el resto no cambia |
| Ya tiene la sección de Eurus | La actualiza en su sitio |
| Editaste esa sección | Queda como la dejaste; solo se añaden al final las respuestas nuevas |

Los nombres de mes y de día se escriben en el idioma de tus notas de los últimos 60 días (español o
inglés). Las semanas son ISO, de lunes a domingo.

## Las preguntas

Se cambian en Ajustes → Eurus → Cierre del día, o en `config.yaml`:

```yaml
reviews:
  day_at: "21:30"
  week_day: domingo
  day_questions: [...]
  week_questions: [...]
```

## Tool `goals_review`

| `action` | Argumentos | Respuesta |
|---|---|---|
| `start` | `kind` (`day`, `week`), `date` | Escribe la sección y devuelve `questions` por hacer, `answered`, los registros, `goals`, `last_time`, `last_week` y `conversations`, o `days` en la semana |
| `answer` | `kind`, `question`, `text`, `date` | Guarda la respuesta y devuelve las preguntas que quedan |

Errores: `invalid_value` y `not_saved` (no se pudo escribir la nota). Está entre las tools directas
de la búsqueda ([tool-search.md](tool-search.md)), porque al despedirte nadie la pide.

## Archivo

`storage/reviews.json`: los últimos 60 cierres de cada tipo, con sus registros, sus respuestas, el
texto que Eurus dejó en la nota y si ya lo contó al encender.
