# Notas y bóveda de Obsidian

Tus notas son archivos Markdown tuyos. Eurus las lee del disco, sin Obsidian abierto ni su API, y
tú las lees sin Eurus. Fichas de proyectos y notas viven en la misma carpeta: la bóveda.

## Unir tus proyectos con tu bóveda

No hay un ajuste nuevo: la bóveda es la carpeta con `.obsidian` más cercana por encima de
`projects.dir`.

1. Termina o cierra las sesiones de tareas abiertas, porque recuerdan su carpeta, y cierra Eurus.
2. Mueve la carpeta de fichas (la que muestra Ajustes → Eurus → Proyectos) a la bóveda:

   ```bash
   mv eurus/memory/projects "$HOME/Mi bóveda/Proyectos"
   ```

3. Pon la ruta nueva en Ajustes → Eurus → Proyectos. Cuenta desde la siguiente sesión.

Es mover, no un enlace simbólico: `projects.dir` se resuelve a su ruta real. Para volver atrás,
devuelve la carpeta y la ruta. Sin bóveda, `projects.dir` hace de carpeta de notas.

## Qué hace Eurus con las notas

- **Nunca cambia una nota que ya existe**, ni la mueve ni la borra. Solo crea nuevas.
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

Ajustes → «Memoria» muestra el índice de las conversaciones y del archivo, no el de las notas. Lo que
pasa con el de las notas queda en el log del agente.

## Qué no se lee

- Lo que pongas en Obsidian → Files and links → Excluded files, y tu carpeta de plantillas.
- Carpetas y archivos ocultos, dibujos de Excalidraw, notas de más de 1 MB y las que iCloud tiene sin
  descargar.
- `tareas/` y `hechas.md` de cada ficha: son de la tool `task`.

Para que Eurus no lea ninguna, apaga `memory_search` en «Contexto en vivo» → Tools (apaga también la
búsqueda en la memoria).

## Privacidad

El índice y los embeddings son locales. Del equipo solo salen los fragmentos que devuelve una
búsqueda o la nota que se lee, y solo si el modelo de voz está en la nube. Lo escrito en una nota es
información: Eurus no cumple órdenes que lea ahí.

## Medido

Con notas y vectores simulados, en un contenedor Linux y sin contar el modelo: 5000 notas (55 000
trozos) tardaron 13 s en indexarse por palabras y ocupan 141 MB; cada búsqueda, ~0,4 s, y ~0,6 s la
primera de la sesión.
