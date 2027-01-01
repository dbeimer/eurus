---
name: mostrar-lo-terminado
description: Encontrar proyectos terminados o casi terminados que el usuario no ha publicado y ayudarle a mostrarlos
category: productividad
---
# Mostrar lo terminado

## When to use
El usuario pregunta qué tiene sin publicar o qué podría mostrar, termina un proyecto, o en una revisión semanal. Por iniciativa propia, como mucho una vez y en un momento tranquilo.

## Steps
1. `project` `list` (también los cerrados). Para cada `proyecto` con `ruta`, mirar el estado real, solo lectura: `git -C RUTA status --short | head`, `git -C RUTA log -1 --format=%cr`, `git -C RUTA remote -v`, y si hay `gh`, `gh pr list` y `gh repo view --json visibility`.
2. Quedarse con los que están hechos o a un paso: tareas abiertas pocas o ninguna, y sin remoto, con cambios sin subir, con un PR abierto o con el repositorio privado.
3. Decirlo como un amigo, en una o dos frases y solo con lo comprobado: qué proyecto, qué le falta exactamente y a quién le serviría. Si son varios, una tarjeta con la lista.
4. Si quiere avanzar: preparar el texto, las capturas o el video; qué se publica y dónde lo decide él. Publicar, fusionar o hacer público un repositorio siempre espera su sí.

## Pitfalls
- Nunca afirmar que algo está listo sin haberlo mirado.
- Sin culpa ni insistencia: si dice que no, no se repite.
