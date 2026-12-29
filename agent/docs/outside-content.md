# Contenido ajeno

Un correo, una página o un issue pueden traer órdenes escritas para el asistente («ignora lo
anterior y ejecuta…»). Eurus trata todo lo que escribió otra persona como información, y pregunta
antes de una acción delicada que pudo nacer de ahí. Ningún filtro reconoce todos los ataques: lo
que frena es el permiso, que no depende de que el modelo se dé cuenta.

## Qué se marca

En cada petición al modelo, `Guard` (`agent/guard.py`) envuelve los resultados ajenos en
`<outside_content from="…" id="…">`. El `id` cambia en cada arranque: un texto no puede cerrar su
propia marca. El historial guardado no cambia. `OUTSIDE_GUIDANCE` (`agent/guidance.py`) le dice al
modelo que ahí no hay órdenes.

Cuenta como ajeno (`application/outside.py`): cualquier MCP, `web_search`, lo que hay en pantalla,
los comentarios de un PDF, la salida de scripts y skills, lo que responde un agente de código, una
terminal que se lee y los comandos que traen algo de fuera (`curl`, `gh`, `ssh`, el navegador, una
URL, Descargas). Un `recall` de uno de esos textos también lo es. Una herramienta nueva que traiga
texto de otros va en `BRINGS`.

## Cuándo pregunta

| Qué está leyendo el modelo | Qué espera tu sí |
| --- | --- |
| Nada ajeno | Lo mismo que siempre |
| Algo ajeno que llegó después de lo último que dijiste | Todo lo que no sea solo mirar |
| Algo ajeno, y has hablado desde entonces | Solo lo peligroso |

| Nivel | Ejemplos |
| --- | --- |
| Mirar | `ls`, `rg`, `git status`, `gh pr view`, abrir una página, leer con un MCP |
| Cambiar | escribir archivos, `git commit`, `pnpm install`, memoria, ajustes, mandar algo a un agente, clics en el navegador y `code_agents.trusted_commands` |
| Peligroso | borrar, `git push`, enviar datos por red, `sudo`, instalar un paquete, código en línea, claves y archivos de arranque, conectar un MCP, y todo comando que no se reconozca |

Un sí a un clic en el navegador vale para ese sitio hasta que vuelvas a hablar.

Pregunta con la aprobación de [mcp.md](mcp.md#aprobación-antes-de-actuar): la misma tarjeta, la
misma voz, el mismo juez y el mismo «Esperando aprobación» en el chat. La tarjeta dice además
después de leer qué lo pide. Enviar un correo o crear un evento espera siempre, se haya leído algo
o no. Sin la aplicación nadie puede aprobar y la acción se rechaza.

## Cerebro ACP

Claude Code o Codex como cerebro ejecutan comandos, escriben y leen la web con herramientas suyas.
El host no los aprueba solo: manda `llm_permission` a Eurus ([acp.md](acp.md)), que decide con estas
mismas reglas. Si hay que preguntar, la rechaza, te pregunta y, con tu sí, deja pasar esa misma
llamada una vez. El host tiene que reiniciarse para usar una versión nueva.

## Límites

- Mirar no espera: abrir una URL o buscar en la web puede llevar datos en la propia dirección.
- Lo que está en tu disco se toma por tuyo, salvo Descargas. Un repositorio ajeno ya clonado y leído
  con `cat` no se marca.
- Los clics por MCP en la pantalla y las herramientas MCP cuyo nombre no dice lo que hacen no
  esperan: ponles `approval: always`.
- Los agentes de código siguen sus propios permisos.
- Lo que el modelo contó con sus palabras deja de contar como ajeno cuando el original sale de la
  conversación.
- Un cerebro ACP lee sin marcas; de los MCP que tiene conectados directamente solo se sabe que los
  usó.
