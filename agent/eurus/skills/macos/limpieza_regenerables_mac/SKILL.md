---
name: limpieza_regenerables_mac
description: Liberar espacio en el Mac borrando solo lo que se regenera solo (compilaciones, dependencias, cachés), grupo a grupo y con confirmación
category: macos
---
# Limpieza de archivos regenerables en macOS

## When to use
Cuando el usuario pide liberar espacio en el Mac y no quiere perder código ni configuración. Es el método más elegante que hemos usado; `mo` (Mole) es la alternativa de una sola orden.

## Principios
- Solo se borran carpetas que se regeneran con un comando conocido.
- Nunca tocar código fuente, package.json, lockfiles, archivos de configuración ni el entorno de Python de Eurus (proyecto assistant).
- Cada grupo se confirma antes de borrar. El usuario decide qué grupos entran.

## Steps
1. Diagnóstico: usar la habilidad diagnostico_espacio para ver las carpetas más pesadas.
2. Inventario (solo lectura, desde la carpeta de esta skill): `uv run --script scripts/inventario.py` para todos los grupos, o `uv run --script scripts/inventario.py target venv` para algunos. Muestra por grupo la ruta, el tamaño, el comando para regenerar y el total. Grupos:
   - `target`: compilaciones Rust de proyectos Tauri. Regenera: cargo build.
   - `node_modules`: dependencias de Node. Regenera: pnpm install.
   - `next`: carpetas .next de Next.js. Regenera: next build.
   - `venv`: entornos virtuales de Python, menos los del proyecto assistant. Regenera: uv sync.
   - `uv`: caché de uv. Se regenera sola.
   - `cache_sistema`: contenido de ~/Library/Caches. Se regenera solo.
   - `blender`: instaladores blender-*.dmg en Descargas.
3. Confirmación: el usuario aprueba grupo a grupo. No borrar nada sin su sí.
4. Borrado: `uv run --script scripts/borrado.py grupo1 grupo2` solo con los grupos aprobados. Vuelve a calcular las rutas, pide escribir `si` y muestra el espacio liberado. Si no hay terminal interactiva y el usuario ya dijo que sí a esos grupos, añadir `--confirmado`. Nunca acepta rutas sueltas.
5. Cierre: decir el espacio liberado, el espacio libre total y el comando para regenerar lo que haga falta.

Autocomprobación de los scripts (usa una carpeta falsa temporal, no toca nada real): `uv run --script scripts/test_limpieza.py`.

## Pitfalls
- Tras borrar node_modules o entornos, los proyectos no arrancan hasta reinstalar.
- Playwright vuelve a descargar sus navegadores tras borrar cachés.
- La siguiente compilación de Rust tarda más.
- Los tamaños del inventario cuentan los enlaces duros de pnpm y uv: el espacio liberado real suele ser menor.
- Algunas cachés del sistema están protegidas por macOS; el borrado las salta y lo avisa como parcial.
