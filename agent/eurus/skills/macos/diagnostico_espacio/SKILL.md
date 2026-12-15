---
name: diagnostico_espacio
description: Diagnosticar el espacio en disco del Mac y las carpetas más pesadas, sugiriendo qué liberar sin borrar nada
category: macos
---
# Diagnóstico de espacio en disco

## When to use
Cuando el usuario pida revisar el espacio del Mac, qué ocupa más, o liberar espacio. Antes de borrar algo, siempre preguntar.

## Steps
1. Desde la carpeta de esta skill, ejecutar `uv run --script scripts/diagnostico.py` (sin argumentos; solo lectura, no borra nada; tarda unos 20 segundos).
2. Leer el resultado: una línea `Disco: X GB libres de Y GB` y una línea por carpeta (~/Downloads, ~/Desktop, ~/Documents, ~/Library/Caches, ~/.Trash) con su tamaño en GB, de mayor a menor. `(parcial)` indica que alguna subcarpeta no se pudo leer; las carpetas inexistentes o ilegibles aparecen al final.
3. Si el usuario pregunta qué archivos concretos ocupan más, ejecutar `uv run --script scripts/diagnostico.py --archivos`: añade al final los 20 archivos más pesados de esas mismas carpetas, de mayor a menor, con su tamaño en GB y su ruta (también solo lectura).
4. Responder en 1 o 2 frases: cuánto espacio libre queda y qué carpeta ocupa más. Resumir, no leer rutas.
5. Si el usuario quiere liberar espacio, la limpieza general se hace con el comando `mo` (Mole), pero solo cuando lo pida y confirme.

## Pitfalls
- Nunca borrar archivos por iniciativa propia; siempre confirmar antes.
- No leer rutas ni listas largas en voz alta.
- El script puede tardar en carpetas grandes; avisar antes de ejecutarlo.
- La Papelera (~/.Trash) sale como ilegible si la terminal no tiene Acceso total al disco; no es un error del script.
