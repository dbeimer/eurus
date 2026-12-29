# Fichas de proyectos y metas

Eurus guarda lo que sabe de cada proyecto o meta personal en una **ficha**: una carpeta propia
dentro de `projects.dir`, con la ficha en `<nombre>/PROJECT.md` y sus recursos al lado, como las
skills (`config.yaml`; por defecto `eurus/memory/projects`, editable desde la
pestaña «Eurus» de Ajustes, surte efecto en la siguiente sesión). Las fichas siguen el patrón de
las skills: un índice corto siempre en el prompt y una ficha completa cargada solo mientras se
trabaja en ella. Código: `eurus/tools/projects_tool.py`; lo compartido con skills (frontmatter,
nombres) en `eurus/tools/markdown_docs.py`.

## La ficha

`<name>/PROJECT.md`; la carpeta da el nombre (minúsculas, dígitos, `-`, `_` o `.`):

```markdown
---
name: mi-canal
tipo: proyecto            # proyecto | personal
estado: activo            # activo | pausado | cerrado
description: Canal de divulgación sobre cognición
aliases: [el canal]       # opcional: cómo lo nombras por voz
padre: acme           # opcional: ficha que lo agrupa
ruta: ~/dev/canal         # opcional, solo en tipo: proyecto; base de los enlaces relativos
---
## Ritmo
Un vídeo al mes; guion la primera semana.
## Metas
Llegar a 1000 suscriptores en 2027.
## Contexto
Formato corto decidido; nada de directos.
## Tareas
- Guion del vídeo 3   ← la primera es la próxima acción
- Grabar
## Materiales
- [guiones](guiones/) cuando toque escribir
```

| Parte | Quién la cambia |
|---|---|
| `name`, `tipo`, `estado`, `description`, `ruta`, `aliases`, `padre` | Tú al crear; Eurus solo con tu «sí» |
| Ritmo, Metas, Contexto | Con tu «sí» |
| Tareas, Materiales | Eurus, sin preguntar |

Las propiedades que Eurus no conoce (`tags`, las de un plugin de Obsidian) se conservan. Una ficha
con frontmatter inválido, sin `tipo`/`estado`, con `name` distinto de su carpeta o con
`ruta` en una `personal` se omite del índice con un aviso en el log; las demás siguen. Las fichas
`cerrado` no aparecen en el índice. Lo que contiene un material o cómo se abre no es asunto de la
ficha: solo enlaza.

### En una bóveda de Obsidian

Si `projects.dir` está dentro de una bóveda, las fichas nuevas se llaman como su carpeta
(`mi-canal/mi-canal.md`), porque Obsidian muestra y enlaza cada nota por el nombre de su archivo.
Las `PROJECT.md` que ya existen siguen valiendo; si las renombras en Obsidian al nombre de su
carpeta, Eurus las reconoce igual. Cómo mover las fichas y qué hace con las notas:
[notes.md](notes.md).

### Recursos

Lo que Eurus guarda para una ficha (notas, referencias, borradores) va en su carpeta, nunca suelto
en `projects.dir`; un `proyecto` con `ruta` deja sus archivos de trabajo en `ruta`. Los enlaces
relativos de Materiales parten de `ruta`, o de la carpeta de la ficha si no la tiene. Un
`[[enlace]]` es una nota: Eurus la lee con `memory_search`.
`<active_project>` lleva `ficha:` (el `PROJECT.md`) y `carpeta:`.

### `general.md`

Misma carpeta, mismas secciones, sin frontmatter. Metas y notas que quieres que Eurus tenga en
cuenta aunque no pertenezcan a ningún proyecto. No se activa ni se desactiva ni sale en el índice:
va siempre en el prompt (capa volátil, tope de 2200 chars). Si falta, se considera vacía.

### Tareas

Cada línea de `## Tareas` es una tarea con claves opcionales, su carpeta y sus sesiones; el
formato y la tool `task` están en [tasks.md](tasks.md).

## Qué va en el prompt

- Capa estable: `<available_projects>` con una línea por ficha no cerrada:
  `- nombre (tipo, estado): descripción · alias: …`, y la guía de fichas. Solo con la tool
  `project` publicada.
- Capa volátil: el bloque `GENERAL` (siempre que no esté vacío) y, con una ficha activa,
  `<active_project>` (tope 3000 chars): identidad (con `ficha:`, la ruta del archivo, para
  abrirla con `content show` y editarla en vivo) y `Tareas` primero, luego el resto; si se
  recorta, termina en `[… recortado a N chars]`.

Cualquier edición (por la tool o a mano en disco) se refleja en el siguiente `rebuild()`: la tool
lo lanza al momento y, al cerrar cada turno del usuario, Eurus compara la fecha de modificación de
`general.md` y de la ficha activa y reconstruye si cambió. En la ventana «Contexto en vivo» cada
bloque llega con su fuente (ruta del archivo) y su uso del tope, y activar una ficha emite
`CONTEXT_ATTACHED` `{"kind": "file", "source": "project:<name>", "path", "bytes"}`.

## Reglas de carga y descarga

| Situación | Qué hace Eurus |
|---|---|
| Nombras un proyecto o alias con `estado: activo` | Activa sin preguntar y lo dice en pocas palabras |
| Nombras uno `pausado` | Pregunta antes |
| Nombras otro distinto del activo | Cambia; nunca hay dos a la vez |
| Cambias a algo que no es ningún proyecto | Responde y pregunta si deja la ficha; descarga solo con tu «sí» |
| Dices que terminaste | Repasa en una frase, ajusta Tareas y descarga |
| Reinicias la conversación | Se desactiva; `storage/active_project` recuerda cuál era y Eurus ofrece retomarla una vez |
| Ambigüedad («el canal» coincide con dos fichas) | Pregunta cuál |

Mientras hay ficha activa está activo el contexto `project` (sin tools propias), de modo que
`TOOL_CONTEXT` registra la entrada y la salida con la ficha como causa.

## Tool `project`

| `action` | Argumentos | Respuesta |
|---|---|---|
| `list` | — | índice con todas las fichas, cerradas incluidas |
| `activate` | `name` (nombre o alias) | `{"ok": true, "name"}`; `ambiguous` con `candidates`; `unknown_project` con `available` |
| `deactivate` | — | `{"ok": true}` o `{"ok": true, "name": null}` si no había |
| `create` | `name`, `field`=tipo, `value`=estado (por defecto `activo`), `content`=descripción | `{"ok": true, "name", "path"}`; `invalid_name`, `invalid_value` |
| `patch` | `name` (o `general`) + `section` y `content`, o `field` y `value` (`aliases` separados por coma; `value` vacío quita el campo) | `{"ok": true, "name", "section"\|"field", "estado"}`; `unknown_project`, `unknown_section`, `invalid_value`, `io_error` |

Cada escritura es atómica (temporal + `os.replace`), conserva el resto del archivo y emite
`PROJECT_UPDATED` `{"name", "action", "section"? | "field"?}` sin el contenido. `estado: cerrado`
sobre la ficha activa la desactiva.

## Archivos

- `projects.dir/<nombre>/PROJECT.md` — cada ficha, con sus recursos en esa carpeta;
  `projects.dir/general.md` la general. `eurus/memory/` no se versiona.
- `storage/active_project` — nombre de la última ficha activa, en texto plano. Se escribe al
  activar, se borra al desactivar o cerrar; el reinicio de conversación lo conserva.
