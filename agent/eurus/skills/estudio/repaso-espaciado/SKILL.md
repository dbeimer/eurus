---
name: repaso-espaciado
description: Repasar con tarjetas de estudio y repetición espaciada (FSRS), enlazadas a las notas del usuario y citando la fuente
category: estudio
---
# Repaso espaciado

## When to use
El usuario quiere repasar o estudiar algo («quiero repasar inglés»), pide crear tarjetas de estudio de una nota o un libro, o pregunta qué le toca repasar.

## Steps
1. El mazo es un archivo `repaso.json` en la carpeta de la ficha del proyecto de estudio (aprender algo es un proyecto; si no tiene ficha, ofrecer crearla). Nunca en la carpeta de esta skill.
2. Desde la carpeta de esta skill: `uv run --script scripts/repaso.py MAZO due --limit 10` lista las que tocan (una línea JSON por tarjeta: id, front, back, source) y cuántas quedan.
3. Preguntar una a una, por voz o con una tarjeta `flashcards` en pantalla; nunca leer la respuesta antes de que conteste. Según cómo respondió: `uv run --script scripts/repaso.py MAZO grade ID again|hard|good|easy` (again = no la sabía; hard = con esfuerzo; good = bien; easy = al instante). El script dice cuándo vuelve.
4. Crear tarjetas: `... add --front "…" --back "…" --source "[[Nota#Parte]]"`. El contenido sale de una nota del usuario o de un libro que él validó, y `--source` lo cita. Sin fuente, el script lo avisa: decírselo y no inventar contenido.
5. Al terminar, decir cuántas repasó y cuándo toca la siguiente (`... stats`); si quiere, dejar una tarea con esa fecha.

## Pitfalls
- No improvisar el contenido de una tarjeta: si no hay fuente, se dice.
- Una pregunta a la vez; sin regañar por los fallos.
- La primera ejecución descarga la librería `fsrs` y puede pedir aprobación del script.
