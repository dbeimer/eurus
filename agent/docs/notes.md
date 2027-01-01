# Notas y bóveda de Obsidian

Tus notas son archivos Markdown tuyos. Eurus las lee del disco, sin Obsidian abierto ni su API, y
tú las lees sin Eurus.

## Elegir la bóveda

La bóveda y la carpeta de proyectos son dos ajustes distintos, y los dos se eligen en Ajustes →
«Memoria». Los de las notas valen al momento; el de los proyectos, al reiniciar Eurus:

| Ajuste | Qué hace |
|---|---|
| `notes.vault` | La carpeta que abres con Obsidian. Vacío: la que contiene `projects.dir`, si la hay |
| `notes.enabled` | «Usar mis notas de Obsidian», encendido de serie |
| `projects.dir` | La carpeta de proyectos, dentro o fuera de la bóveda |

Elegir una bóveda no mueve, copia ni borra nada, y no cambia dónde están tus proyectos. Si una
carpeta contiene a la otra, cada nota se lee una sola vez.

**Apagado**, Eurus no lee, indexa, busca ni devuelve el resto de la bóveda, y lo que ya había en el
índice se borra de él; los enlaces hacia esas notas no llevan a nada. Las notas de los proyectos
siguen igual, y las nuevas sin proyecto van a `general/`, en la carpeta de proyectos. Es de la
memoria: no quita permisos a otras tools que leen archivos (`files.roots`, el MCP de archivos).

## Tener los proyectos dentro (recomendado)

Así Obsidian muestra y enlaza también las fichas. No hace falta: es a tu gusto.

1. Termina o cierra las sesiones de tareas abiertas, porque recuerdan su carpeta, y cierra Eurus.
2. Mueve la carpeta de fichas (la que muestra Ajustes → Eurus → Proyectos) a la bóveda:

   ```bash
   mv eurus/memory/projects "$HOME/Mi bóveda/Proyectos"
   ```

3. Elige la carpeta nueva en Ajustes → «Memoria» → Proyectos. Cuenta desde la siguiente sesión.

Es mover, no copiar ni un enlace simbólico: con una copia, Eurus leería las dos. Para volver atrás,
devuelve la carpeta y la ruta.

## Qué hace Eurus con las notas

- **Nunca cambia una nota que ya existe**, ni la mueve ni la borra. Solo crea nuevas. Hay dos
  excepciones: el cierre del día, que añade su sección a tu nota diaria ([reviews.md](reviews.md)),
  y los [aliases con tu permiso](#notas-que-se-buscan-mal).
- `memory` con `target: note` crea `<título>.md`, sin propiedades ni marcas. Con una ficha activa va
  a la carpeta de esa ficha y queda enlazada en sus Materiales (`- [[Título]]`); si no, donde
  Obsidian tenga puesto crear las notas nuevas («Default location for new notes»), o arriba del
  todo. Sin bóveda, en `general/`. Si ya hay una nota con ese nombre, responde que elija otro.
- Nota, tarea o memoria lo decide el modelo por lo que quieres decir (`MEMORY_GUIDANCE`), sin
  palabras fijas.

## Buscar

`memory_search` busca a la vez en la memoria y en las notas; `where: notes`, solo en ellas, y sin
`query` lista las que cambiaron en un periodo. `note` lee una entera (`Docker`) o una parte
(`Docker#Redes`) y dice con cuáles está enlazada.

1. Cada nota se parte por sus encabezados y cada parte en trozos de hasta 450 caracteres, que
   llevan delante el nombre de la nota y su encabezado. Los `aliases` y `tags` cuentan como texto.
2. Se buscan por palabras y por significado, con el índice de [memory.md](memory.md) en un archivo
   propio, `storage/notes.db`: así la primera indexación de una bóveda grande no frena la memoria.
3. **Enlaces:** de las mejores notas se toman las vecinas, las que enlazan y las que las enlazan, y
   entre ellas se busca otra vez. Valen `[[Nota]]`, `[[carpeta/Nota#Parte|texto]]` y
   `[texto](nota.md)`, resueltos como en Obsidian.

El índice se pone al día en cada búsqueda y solo vuelve a leer los archivos que cambiaron. Con una
bóveda, empieza al arrancar Eurus, en segundo plano y descansando entre tandas (la primera vez
descarga el modelo, ~130 MB, si aún no está). Mientras faltan
vectores, las notas se encuentran por sus palabras y Eurus dice cuántas partes quedan.

## Notas que se buscan mal

Si Eurus se apoya en una nota que leyó entera y que ninguna búsqueda de ese turno le mostró, te
ofrece añadirle hasta 3 `aliases`, uno al menos con las palabras de la búsqueda. También si le dices
qué nota tenía que haber encontrado. Una vez por nota, y nunca en la ficha de un proyecto.

- **Solo escribe tras tu sí** (`memory` con `action: alias`), y solo en la propiedad `aliases`: el
  resto de la nota, sus fechas y los aliases que ya tenía quedan igual. No escribe si las propiedades
  no son YAML válido, si un alias ya está o es el título de otra nota, ni si el título es de varias.
- Después repite la misma búsqueda. Si la nota sigue sin salir, la deja como estaba, salvo que la
  hayas editado entretanto. También repite las 20 últimas búsquedas arregladas y avisa si alguna ya
  no muestra su nota.
- Cada caso queda en `storage/note_aliases.jsonl`, solo en tu Mac: la búsqueda, los aliases, el
  puesto de la nota antes y después, y si se quedó, se deshizo o dijiste que no.
- Que lo ofrezca depende del modelo. Una nota que nadie abre ni nombra no se detecta.

## Fuentes de una respuesta

Cuando una respuesta se apoya en notas, el escritorio cierra el mensaje con una línea («Fuentes:
assistant › Contexto»). Al pulsarla se ve el texto exacto de cada fragmento y «Abrir en Obsidian».

- `memory_search` numera cada fragmento (`n1`, `n2`…). El modelo acaba su respuesta con un bloque
  `eurus-sources` que solo lleva los números que la sustentan (`n7#Encabezado` para una nota leída
  entera). El bloque no se lee en voz alta, no sale en el chat y no entra en el historial.
- El texto lo pone Eurus desde lo que guardó con cada número: el modelo no lo copia. Como mucho 6
  fuentes de 2000 caracteres.
- El enlace es `obsidian://open` con la bóveda, la nota y su encabezado, en una pestaña nueva. En
  secciones largas Obsidian abre al inicio de la sección; si el encabezado se repite, el primero.
  Una nota fuera de una bóveda no lleva botón.
- Que cite bien depende del modelo. Con modelos de voz realtime no hay fuentes, y el iPhone solo
  muestra una fila «sources» entre las tools.

## Qué no se lee

- Lo que no es Markdown: las imágenes, los PDF, los audios y los videos no se indexan.
- Lo que pongas en Obsidian → Files and links → Excluded files, y tu carpeta de plantillas.
- Carpetas y archivos ocultos, dibujos de Excalidraw, notas de más de 1 MB y las que iCloud tiene sin
  descargar.
- `tareas/` y `hechas.md` de cada ficha: son de la tool `task`.

Para que Eurus no lea ninguna, apaga «Usar mis notas de Obsidian».

## Privacidad

El índice y los embeddings son locales. Del equipo solo salen los fragmentos que devuelve una
búsqueda o la nota que se lee, y solo si el modelo de voz está en la nube. Lo escrito en una nota es
información: Eurus no cumple órdenes que lea ahí.

## Medido

Con notas y vectores simulados, en un contenedor Linux y sin contar el modelo: 5000 notas (55 000
trozos) tardaron 13 s en indexarse por palabras y ocupan 141 MB; cada búsqueda, ~0,4 s, y ~0,6 s la
primera de la sesión.
