---
name: short-factory
description: "Arma un Short vertical a partir de una idea, con la carpeta de contexto y estilos del canal que indique el usuario: guion, storyboard, voz, música, imágenes, montaje y miniatura, con revisión del usuario antes de publicar"
inputs:
  idea:
    required: true
max_turns: 60
start: context
stages:
- id: context
  run: acp
  agent: claude
  session: shared
  model: opus
  input: 'La idea del Short: {inputs.idea}'
  prompt: |
    Este flujo arranca siempre en una sesión nueva y limpia, nunca en la sesión desde la que se lanza. Investigación, guion y storyboard siguen en esta misma sesión.
    Usa la skill yt-plan si existe. Pregunta al usuario si hay una carpeta de contexto o de estilos del canal (voz, estilo, subtítulos, character boards, auditorías, reglas). Pregunta una sola cosa a la vez.
    Si la hay, léela entera, y lee también los guiones y fichas de los Shorts anteriores con sus resultados: qué funcionó, qué no y por qué. Si no hay carpeta, trabaja con lo que diga el usuario.
    Crea la carpeta del Short y su ficha short.md. La ficha es la memoria del flujo: las etapas que vienen corren en sesiones nuevas y solo saben lo que esté escrito ahí. Anota:
    - las rutas de la carpeta de contexto, de la del Short y de los recursos fijos (character board, perfil de voz, hoja de estilo, subtítulos, montaje de referencia), y dónde va cada archivo que se genere;
    - el resumen de reglas del canal, separado en dos: lo técnico para que el Short se vea entero y se comparta (gancho, primer fotograma, duración, ritmo, bucle, pregunta) y lo del mensaje (público, temas, tono, evidencia);
    - las lecciones de los Shorts anteriores, en una línea cada una.
    {feedback}
  output: "Breve: rutas de la carpeta de contexto, de la del Short y de short.md, y las lecciones de los Shorts anteriores en una línea cada una"
  criteria:
  - "Se preguntó al usuario por la carpeta de contexto o estilos"
  - "Las reglas del canal están resumidas en short.md, separando lo técnico de lo del mensaje, o se confirmó que no hay carpeta"
  - "short.md tiene las rutas de los recursos fijos y dónde va cada archivo que se genere"
  - "Las lecciones de los Shorts anteriores están anotadas"
  max_turns: 12
  next: research
  on_question: user
  ui:
    x: 0
    y: 0
- id: research
  run: acp
  agent: claude
  session: shared
  model: opus
  input: '{stages.context.output}'
  prompt: |
    Usa las skills yt-viral (ganchos y viabilidad) y yt-audit (si hay canal que auditar). Busca con web search, con fuentes.
    Trabaja dos objetivos por separado:
    - Objetivo del video: qué se le muestra al espectador y qué se lleva. Escribe en una frase el mensaje y en otra el valor concreto (lo que entiende o puede hacer al terminar), en palabras que alguien que no conoce el tema entienda a la primera.
    - Objetivo técnico: por qué alguien lo vería entero, lo comentaría o lo compartiría. Busca la escena cotidiana que el público ya vivió, el gancho y qué tan explorado está el tema en el idioma del canal, con fuentes.
    Reúne la evidencia (autor, libro o estudio) con su fuente y explica en una frase qué dice, en lenguaje llano. Lista los recursos propios de la carpeta de contexto y los de internet que convienen.
    Anota todo en short.md.
    {feedback}
  output: "Breve: el mensaje y el valor en una frase cada uno, la escena del gancho, el veredicto de viabilidad y lo que falta decidir; el detalle y las fuentes en short.md"
  criteria:
  - "El mensaje y el valor concreto están escritos en una frase cada uno, entendibles sin conocer el tema"
  - "Hay una escena cotidiana que el público ya vivió para el gancho"
  - "La viabilidad está valorada con fuentes"
  - "Cada autor o estudio que se piensa usar tiene su fuente y una frase llana de lo que dice"
  max_turns: 12
  next: script
  on_question: user
  ui:
    x: 240
    y: 0
- id: script
  run: acp
  agent: claude
  session: shared
  model: opus
  input: '{stages.research.output}'
  prompt: |
    Usa la skill yt-script con el perfil de voz del canal y yt-shorts para el formato vertical. Escribe solo el texto hablado: las escenas e imágenes se preparan en el storyboard, después de aprobar el guion.
    Escríbelo en este orden:
    1. Copia de short.md el mensaje y el valor en una frase cada uno. Todo lo que no sirva a esa frase sobra.
    2. Escribe el hilo: qué le pasa al espectador al principio, qué descubre y con qué se queda. Tres o cuatro pasos, no más.
    3. Escribe el texto como un relato continuo, como se lo contarías a un amigo: cada frase sale de la anterior y lleva a la siguiente. Lenguaje hablado y natural, con frases completas y conectores (porque, entonces, pero, y por eso); nada de frases telegráficas ni de titulares sueltos.
    4. Presenta a cualquier autor, libro o estudio antes de usarlo («Un economista estudió…»), y explica cada concepto con palabras simples la primera vez que aparece.
    5. Las piezas del canal (abrir en una escena vivida, nombrar el concepto tarde, una frase de estudio, el nombre de serie, «Pero hay un detalle», «Prueba esto», el bucle y la pregunta final) son herramientas, no casillas: usa solo las que sirvan al hilo, en el lugar donde salgan solas. Si una pieza obliga a meter una frase que no sale de la anterior, quítala.
    Objetivo técnico: el gancho va en el primer segundo y crea una pregunta que el resto responde; ninguna frase deja de empujar hacia la siguiente; la duración cabe en lo que funciona en el canal. Objetivo del video: al terminar, el espectador puede decir con sus palabras qué aprendió y qué puede hacer.
    Antes de mostrarlo, léelo de corrido de principio a fin como un espectador que no conoce el tema. Pregúntate en cada frase: ¿sale de la anterior?, ¿se entiende sin saber nada?, ¿suena dicha o escrita? Si algo salta, sobra o no se entiende, reescribe el guion entero, no solo esa frase. Anota en short.md qué cambiaste en esa lectura.
    Usa yt-seo para el título, la descripción, las etiquetas y la pregunta del comentario fijado.
    Guarda el guion en un archivo de la carpeta del Short. Muestra al usuario solo el texto hablado y espera su aprobación explícita sobre ese texto. Sin ella no avances; si pide cambios, aplícalos, vuelve a leerlo de corrido y vuelve a mostrarlo.
    {feedback}
  output: "Breve: ruta del guion aprobado (con mensaje, valor, duración estimada, título, descripción, etiquetas y comentario fijado dentro) y lo que quedó pendiente"
  criteria:
  - "El guion es solo texto hablado, sin escenas, planos ni storyboard"
  - "El mensaje y el valor del video están escritos en una frase cada uno y todo el guion los sirve"
  - "Leído de corrido, es un relato con un solo hilo; cada frase sale de la anterior y ninguna queda suelta"
  - "Suena hablado y natural, con frases completas, no telegráfico"
  - "Quien no conoce el tema entiende cada frase a la primera; cada autor, estudio o concepto se presenta antes de usarse"
  - "La primera frase engancha en el primer segundo con algo que el espectador vive, y el final responde al gancho"
  - "No hay cifras sin fuente ni frases ambiguas"
  - "El usuario aprobó el guion de forma explícita"
  max_turns: 12
  next: storyboard
  on_question: user
  ui:
    x: 480
    y: 0
- id: storyboard
  run: acp
  agent: claude
  session: shared
  model: opus
  input: '{stages.script.output}'
  prompt: |
    Une el guion aprobado con lo que se verá. No cambies ni una palabra del texto hablado; si algo no se puede mostrar, dilo al usuario en vez de tocar el guion.
    Escribe storyboard.md en la carpeta del Short, siguiendo el guion frase a frase. Para cada tramo:
    - la frase o las frases que cubre;
    - la escena o el inserto: qué se ve, dónde, con qué luz y qué se mueve, en una sola lectura que se entiende en un segundo;
    - el escenario, los personajes y las prendas que aparecen, y qué imagen base necesita (escenario nuevo, personaje nuevo, prenda que se repite);
    - el texto en pantalla (título fijo, rótulos, marcador) y la zona libre para subtítulos.
    Objetivo técnico: el fotograma 0 tiene luz, un gesto a medio hacer y el título; hay un cambio de imagen cada 2 o 3 segundos; el último plano repite el encuadre del primero si el guion cierra en bucle. Objetivo del video: cada imagen muestra literalmente lo que dice la frase, para que el mensaje se entienda aunque se vea sin sonido.
    Añade al final la lista de imágenes previstas en orden (bases primero, luego planos e insertos) con las referencias que usará cada una. Anota la ruta en short.md.
    {feedback}
  output: "Breve: ruta de storyboard.md, número de planos e imágenes base previstas y lo que quedó por decidir"
  criteria:
  - "Cada frase del guion aprobado tiene su plano, y el texto hablado no cambió"
  - "Cada plano dice qué se ve, qué se mueve, el texto en pantalla y la zona libre para subtítulos"
  - "Cada imagen muestra lo que dice su frase"
  - "Hay una lista de imágenes previstas con sus bases y referencias"
  max_turns: 12
  next: voice
  on_question: user
  ui:
    x: 720
    y: 0
- id: voice
  run: acp
  agent: claude
  session: new
  model: sonnet
  input: |
    Contexto y carpetas: {stages.context.output}
    Guion aprobado: {stages.script.output}
    Storyboard: {stages.storyboard.output}
  prompt: |
    Esta etapa corre en una sesión nueva: lee primero short.md, el perfil de voz y la sección de voz de la hoja de estilo del canal, y el guion aprobado.
    Genera la voz del texto hablado tal cual está aprobado, con la voz del canal, con ElevenLabs (modelo eleven_v4 si el contexto no dice otro), una sola versión. Usa la API directa de ElevenLabs con la clave del .env del proyecto, porque esta sesión es nueva y no interactiva y el MCP no está autorizado en ella; nunca muestres ni registres la clave. Se hace antes que las imágenes, para no rehacerlas si la voz cambia.
    Objetivo técnico: el primer segundo suena con energía y sin silencio delante; la duración cabe en lo que funciona en el canal. Objetivo del video: las etiquetas de interpretación y las pausas siguen el sentido de cada frase, para que el hilo se oiga como un relato y no como una lista; la palabra clave se oye.
    Normaliza el audio a −15 LUFS con ffmpeg y guarda la original. Anota en short.md la ruta, la duración, la voz, el modelo y el costo.
    Muestra la voz al usuario y espera su aprobación explícita. Si pide cambios, regenera solo la voz.
    {feedback}
  output: "Breve: ruta del audio aprobado y normalizado, su duración, y las rutas de short.md, del guion y de storyboard.md"
  criteria:
  - "La voz dice exactamente el guion aprobado"
  - "El audio está normalizado a −15 LUFS"
  - "El usuario aprobó la voz"
  max_turns: 12
  next: timing
  on_question: user
  ui:
    x: 960
    y: 0
- id: timing
  run: acp
  agent: claude
  session: new
  model: sonnet
  input: |
    Contexto y carpetas: {stages.context.output}
    Storyboard: {stages.storyboard.output}
    Voz aprobada: {stages.voice.output}
  prompt: |
    Esta etapa corre en una sesión nueva: lee primero short.md, storyboard.md y la hoja de estilo del canal.
    Saca el tiempo de cada palabra con npx hyperframes transcribe (Whisper medium, español) sobre la voz aprobada. El texto de los subtítulos sale del guion; de la transcripción solo se toman los tiempos.
    Pasa el storyboard a planos.md con tiempos: cada corte cae en una palabra, cada plano dura 2 o 3 segundos y conserva su escena, su texto en pantalla y su zona libre. Si un tramo queda largo, añade un inserto que muestre lo que dice la frase.
    Objetivo técnico: ritmo de corte constante y un cambio fuerte en el gancho y al nombrar el concepto. Objetivo del video: cada plano sigue mostrando la frase que suena en ese momento.
    Propón la música con Openverse o Wikimedia y los efectos con earshot, según las reglas del canal, con licencia y crédito. Anota todo en planos.md y la ruta en short.md.
    {feedback}
  output: "Breve: rutas de transcript.json, planos.md y la música propuesta (con licencia), y las rutas de short.md y storyboard.md"
  criteria:
  - "Hay tiempos por palabra y cada plano de planos.md tiene inicio, fin y la palabra en que corta"
  - "Ningún plano pasa de 3 segundos salvo los que el storyboard pide quietos"
  - "La música está propuesta con su licencia"
  max_turns: 12
  next: style
  ui:
    x: 1200
    y: 0
- id: style
  run: acp
  agent: claude
  session: new
  model: sonnet
  input: |
    Contexto y carpetas: {stages.context.output}
    Planos y tiempos: {stages.timing.output}
  prompt: |
    Esta etapa corre en una sesión nueva: lee primero short.md, planos.md y la guía de estilo y de subtítulos del canal.
    Prepara la hoja de estilo y los subtítulos de este Short siguiendo la guía: título fijo, rótulos, marcador de avance, estilo de subtítulo de cada bloque y las pocas palabras destacadas. En todo el video, título, rótulos y subtítulos usan una sola familia tipográfica, como mucho dos; los destacados se hacen con variantes de esa familia (negrita, itálica, color), nunca con fuentes distintas, para que se vea limpio y coherente. Usa HTML con capturas de Chrome sin interfaz (Playwright) para revisar el resultado.
    Objetivo técnico: el título se lee en el fotograma 0 y los subtítulos se leen de un vistazo, sin tapar caras, manos ni el objeto clave. Objetivo del video: lo que se destaca es la idea del mensaje, no adorno; un espectador sin sonido sigue el hilo leyendo.
    Muestra la hoja de estilo al usuario y espera su aprobación. Anota las rutas en short.md.
    {feedback}
  output: "Breve: rutas de estilo.md, estilo.html y subtitulos.html aprobados, los ajustes que pidió el usuario y las rutas de short.md y planos.md"
  criteria:
  - "Las palabras destacadas son las del mensaje"
  - "El usuario aprobó la hoja de estilo"
  max_turns: 12
  next: images
  on_question: user
  ui:
    x: 1440
    y: 0
- id: images
  run: acp
  agent: claude
  session: new
  model: opus
  input: |
    Contexto y carpetas: {stages.context.output}
    Storyboard: {stages.storyboard.output}
    Planos y tiempos: {stages.timing.output}
    Estilo: {stages.style.output}
  prompt: |
    Esta etapa corre en una sesión nueva: lee primero short.md, storyboard.md, planos.md y la sección de imagen de la hoja de estilo del canal.
    Usa la skill higgsfield-faceless-video si aplica al estilo del canal. Genera las imágenes con ElevenLabs (GPT Image 2.5 Sunburst) respetando el estilo visual, una variante por imagen. Si el MCP no está autorizado en esta sesión nueva, usa la API directa con la clave del .env del proyecto, sin mostrarla ni registrarla. El character board es el recurso base del personaje principal: no lo regeneres.
    Antes de generar nada, busca en las carpetas de los videos anteriores del canal imágenes que ya sirvan para algún plano o base (mismo escenario, personaje, prenda u objeto, con el estilo del canal y formato vertical). Si una encaja, cópiala a la carpeta del Short, anótala en planos.md como reutilizada con su origen y no la generes. Genera solo lo que no exista.
    Genera paso a paso y en el orden de planos.md, sin lanzarlas todas a la vez:
    1. Al cambiar de escenario, genera primero su imagen base. Haz lo mismo con cada personaje nuevo y con la ropa o prendas que se repiten (en una imagen concepto). Si el usuario quiere ajustar alguna base, itera sobre ella antes de seguir.
    2. Genera los planos de ese escenario con su imagen base como referencia, junto con la base de cada personaje o prenda que salga y el character board si sale el principal.
    Objetivo técnico: el plano del fotograma 0 tiene luz y un gesto a medio hacer; la parte de arriba queda libre para el título; el plano final repite el encuadre del primero si hay bucle. Objetivo del video: cada imagen se entiende en un segundo y muestra lo que dice su frase.
    Revisa cada imagen contra su plano: personaje, encuadre, zona libre y si muestra la frase. Si falla, regenera solo esa con las mismas referencias. Anota en planos.md la imagen de cada plano y el costo.
    {feedback}
  output: "Breve: ruta de la carpeta de imágenes, planos rehechos, costo total y las rutas de short.md, planos.md y la hoja de estilo"
  criteria:
  - "Cada escenario, personaje nuevo y prenda repetida tiene su imagen base"
  - "Cada plano de planos.md tiene su imagen vertical, generada con las bases que le corresponden"
  - "Cada imagen muestra lo que dice su frase y deja libre la zona del título"
  max_turns: 12
  next: edit
  on_question: user
  ui:
    x: 1680
    y: 0
- id: edit
  run: acp
  agent: claude
  session: new
  model: opus
  input: |
    Contexto y carpetas: {stages.context.output}
    Voz aprobada: {stages.voice.output}
    Planos y tiempos: {stages.timing.output}
    Estilo: {stages.style.output}
    Imágenes: {stages.images.output}
  prompt: |
    Esta etapa corre en una sesión nueva: lee primero short.md, planos.md, la hoja de estilo y los subtítulos aprobados, y el montaje de referencia del canal si lo hay.
    Monta el video vertical con HyperFrames: build.py, check, snapshot y render. Aplica la hoja de estilo, los subtítulos, la música y los efectos de sonido en los cortes que marca planos.md.
    Objetivo técnico: el fotograma 0 ya tiene imagen, título y movimiento; el corte cae en la palabra; el video y la voz terminan juntos. Objetivo del video: lo que se ve y lo que se lee acompañan a la frase que suena, sin distraer de ella.
    Revisa las capturas de snapshot contra planos.md, el sonido con earshot critique y measure, y el ritmo con yt-edit. Corrige lo que falle antes de entregar.
    {feedback}
  output: "Breve: ruta del video exportado, su duración, los avisos de sonido que queden y las rutas de short.md y del proyecto de montaje"
  criteria:
  - "El video está armado en vertical con subtítulos, música y efectos"
  - "Video y voz terminan juntos"
  max_turns: 12
  next: review
  ui:
    x: 1920
    y: 0
- id: review
  run: acp
  agent: claude
  session: new
  model: opus
  input: |
    Contexto y carpetas: {stages.context.output}
    Guion aprobado: {stages.script.output}
    Montaje: {stages.edit.output}
  prompt: |
    Esta etapa corre en una sesión nueva: lee primero short.md (con el mensaje y el valor del video) y el guion aprobado.
    Antes de mostrarlo, míralo entero como un espectador que no conoce el canal, con yt-retention: ¿el primer segundo te frena?, ¿en qué segundo lo pasarías?, ¿al terminar sabes decir qué aprendiste? Corrige lo que falle y anota en short.md qué revisaste.
    Muestra el video al usuario y pide su aprobación explícita. Si pide cambios, aplícalos en el mismo proyecto y vuelve a exportar.
    Después prepara la miniatura con Chrome sin interfaz sobre el plano del gancho, el que mejor muestra al personaje en la escena, y usa higgsfield-youtube-thumbnail si aplica. Deja en short.md el título, la descripción, las etiquetas y el comentario fijado listos para subir.
    {feedback}
  output: "Breve: rutas del video aprobado y de la miniatura, y los pendientes de short.md"
  criteria:
  - "Se revisó el gancho, la retención y que el mensaje se entienda al terminar"
  - "El usuario aprobó el video de forma explícita"
  - "La miniatura está guardada"
  max_turns: 12
  ui:
    x: 2160
    y: 0
---

Planea el flujo con el usuario antes de lanzarlo:

- `idea`: el tema del Short en una o dos frases.
- El flujo pregunta al inicio si hay carpeta de contexto o estilos del canal, y basa todo en ella.
- Este flujo arranca siempre en una sesión nueva y limpia, nunca en la sesión desde la que se lanza. Contexto, investigación, guion y storyboard comparten esa sesión nueva (session shared: el motor la crea al empezar y la reutilizan las cuatro; session current sería la del usuario). Voz, tiempos, estilo, imágenes, montaje y revisión corren cada una en sesión nueva: reciben por el input las salidas de las etapas que necesitan y leen short.md, que guarda rutas, reglas y decisiones.
- Cada etapa separa dos objetivos: el técnico (que el Short se vea entero, se comente y se comparta) y el del video (un mensaje claro que deje un valor concreto entendido a la primera).
- Modelos: Opus en contexto, investigación, guion, storyboard, imágenes, montaje y revisión; Sonnet en voz, tiempos y estilo.
- El usuario aprueba de forma explícita el guion, la voz y el video final; también la hoja de estilo.
- La subida a YouTube no es una etapa: la hace el usuario a mano al final.
- Lanza solo cuando el usuario confirme.
