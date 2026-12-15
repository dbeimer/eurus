---
name: open-warp-terminal
description: Abre una nueva ventana de la app Warp, solo si el usuario nombra Warp
category: macos
---
# Abrir Terminal Warp
## Cuándo usar
Usa esta skill solo cuando el usuario nombre Warp. Si pide «una terminal» sin más, abre la terminal de Eurus con `terminal_open` y muéstrala con `client_terminal_show`.

## Pasos
Ejecuta el siguiente comando en la terminal:
\`\`\`bash
open -n -a Warp
\`\`\`
