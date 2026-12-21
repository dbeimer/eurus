# Skills con código

Una skill es una carpeta con `SKILL.md` y, opcionalmente, archivos de apoyo (convención de
Agent Skills):

```
eurus/skills/<nombre>/
├── SKILL.md        # cuándo y cómo usarla (frontmatter + pasos)
├── scripts/        # código: .py (uv run --script) o .sh (bash)
├── references/     # documentación que se lee solo cuando hace falta
└── assets/         # plantillas y datos
```

## Tools

| Tool | Qué hace |
|---|---|
| `skill_manage` `write_file` / `remove_file` | Escribe o borra `scripts/x.py`, `references/x.md`, `assets/x`. Ruta relativa, sin `..`, sin enlaces simbólicos, máximo 200 KB por archivo y 50 por skill. `delete` borra la carpeta entera |
| `skill_view` | Cuerpo de `SKILL.md` y, debajo, `Archivos:` con ruta y tamaño. Con `file_path` devuelve ese archivo |
| `skill_run(skill, script, args, timeout, approved)` | Ejecuta un script de `scripts/` con `cwd` en la skill. `.py` con `uv run --script`, `.sh` con `bash`; `args` se pasan literales (sin shell). Tiempo límite 120 s (máximo 600 s). Devuelve `exit code: N` y la salida combinada; una salida larga queda en `recall` (se ve la cola) |
| `skill_build(skill, task)` | Abre una sesión ACP en la carpeta de la skill (`isolate: false`, sin worktree) con el perfil de `skills.builder`, y le envía la tarea con una consigna fija (PEP 723, actualizar `SKILL.md`, probar el script). Sin cliente ACP responde `no_acp_client` |

### Tools de una skill

Una skill es un contexto concreto, así que puede traer sus tools: `tools:` en el frontmatter, con nombres o patrones (`fnmatch`), por ejemplo `tools: [mcp_cua_driver_click, mcp_cua_driver_get_*]`. Al cargarla con `skill_view`, Eurus registra y activa el contexto `skill:<nombre>` con las tools de la sesión que encajan, y las publica directas, sin pasar por `tool_find`. El resultado de `skill_view` las nombra primero. Como la respuesta en curso sigue con la lista de tools con la que empezó, Eurus la corta ahí y encadena un turno (como `tool_context enable`) que ya las ve como funciones; `tool_call` también las alcanza. Cuándo descargarlas lo decide el modelo según la conversación: cuando la tarea de la skill terminó, llama `tool_load(names=['skill:<nombre>'], unload=true)` (el resultado de la carga se lo indica) y el contexto desaparece; es la misma tool con la que carga por su cuenta cualquier tool encontrada ([tool-search](tool-search.md)). Si no lo hace, se va igual al reiniciar la conversación (`/new`). En ambos casos sus tools vuelven a ser solo buscables. El chat de Eurus muestra la carga como «Skill · nombre · N tools» y la descarga como «Tools descargadas · skill:nombre». Conviene nombrar solo las tools que la skill usa: cada una suma tokens mientras está cargada.

Errores de `skill_run`: `not_found` (con `available`), `needs_approval`, `timeout`, `uv_missing`.

## Dependencias

Cada script declara las suyas en su cabecera (PEP 723); `uv` las instala en una caché propia, sin
tocar el `.venv` de Eurus. `uv` debe estar en el PATH del worker.

```python
# /// script
# dependencies = ["pypdf"]
# ///
```

## Aprobaciones

`storage/skill_approvals.json` guarda `{"<skill>/<script>": sha256}`.

- Lo que escribe Eurus con `write_file` en `scripts/` queda aprobado (el usuario vio el código antes).
- Un script escrito por un agente ACP, o editado a mano, no coincide con el hash: `skill_run`
  responde `needs_approval` con las primeras líneas. El asistente muestra el código
  (`client_content_show`, `type: "code"`), lo explica, pide el «sí» y llama otra vez con
  `approved: true`, que guarda el hash y ejecuta.
- `approved: true` solo vale si hubo un turno del usuario desde el `needs_approval`; si no, se
  trata como `needs_approval`.
- Los scripts corren con los permisos del usuario, sin sandbox.

### Con el modo código encendido (`tool_scripts.enabled`, `docs/tool-scripts.md`)

- `skill_run` levanta la API de tools para esa ejecución, inyecta `EURUS_TOOLS_URL` y
  `EURUS_TOOLS_TOKEN` y escribe `eurus_tools.py` junto al script (en `scripts/`; `skill_view` y
  el límite de 50 archivos lo ignoran, y no es ejecutable con `skill_run`). Ver `docs/tool-api.md`.
- La primera ejecución de un script no aprobado ya no pregunta: la revisa el juez de seguridad.
  `allow` aprueba el hash y corre; `deny`, juez caído o acción reservada responden
  `needs_approval` con `reason` y requieren el «sí» del usuario con `approved: true`.
- Apagado, nada de esto existe: `skill_run` pregunta al usuario como antes.

## Configuración

```yaml
skills:
  builder:
    profile: claude   # perfil del agente que escribe los scripts
    model: opus       # opcional; se fija con setAcpOption antes de enviar la tarea
```

## Ejemplo completo

`eurus/skills/word-count/SKILL.md`:

```markdown
---
name: word-count
description: Cuenta las palabras más repetidas de un archivo de texto
---

# Contar palabras

## Cuándo usar
El usuario pide las palabras más frecuentes de un texto.

## Pasos
1. `skill_run("word-count", "top_words.py", ["<ruta>", "5"])`.
2. Resume el resultado.
```

`eurus/skills/word-count/scripts/top_words.py`:

```python
# /// script
# dependencies = []
# ///
import sys
from collections import Counter
from pathlib import Path

words = Path(sys.argv[1]).read_text().lower().split()
for word, n in Counter(words).most_common(int(sys.argv[2])):
    print(f"{n} {word}")
```

Una skill como esta se crea con `skill_manage` `create`, se delega el script en `skill_build` y,
cuando el agente termina, se prueba con `skill_run` (primera vez: `needs_approval`).
