---
name: recomendar-lecturas
description: Recomendar libros para que el usuario los lea, según sus intereses y lo que ya leyó, con la fuente
category: estudio
---
# Recomendar lecturas

## When to use
El usuario pide qué leer, quiere profundizar en un tema, o termina un libro.

## Steps
1. Mirar sus intereses y lo ya leído: metas de `general`, sus notas de lectura (`memory_search` con `where: notes`).
2. Buscar con `web_search` dos o tres libros reales sobre el tema; comprobar autor y año. Nunca recomendar de memoria un título sin verificar que existe.
3. Proponer como mucho tres, una frase cada uno: por qué a él, y de dónde sale la recomendación. La lista con enlaces, en pantalla.
4. El objetivo es que lo lea, no resumírselo: si lo quiere, ofrecer anotarlo como tarea o en su lista de lectura. Solo resumir si lo pide.

## Pitfalls
- No inventar libros ni citas.
- No insistir con un libro que dejó pasar.
