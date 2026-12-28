# ruff: noqa: E501  (data: one entry per line)
"""Evaluation set: what a user says → the tools that must be found.

`expect`: every tool the goal needs (all of them count for success); "a|b" accepts either. `state`: live signals
(`windows.pdf`, `acp_sessions`, `windows.canvas`, `permission`) present at that moment.
Written as people talk to a voice assistant, without copying the tool descriptions."""

Q = [
    # time, web, memory, recall
    ("qué hora es", ["get_time"]),
    ("a cuántos estamos hoy", ["get_time"]),
    ("busca en internet quién ganó el partido de anoche", ["web_search"]),
    ("averigua el precio actual del iPhone 17 en Perú", ["web_search"]),
    ("acuérdate de que prefiero las respuestas cortas", ["memory"]),
    ("olvida lo que te dije de mi dirección", ["memory"]),
    ("guarda que mi hermana se llama Lucía", ["memory"]),
    ("dame más detalles de ese resultado largo de antes", ["recall"]),
    ("what's the weather going to be like tomorrow in Lima", ["mcp_weather_get_forecast"]),
    ("va a llover el fin de semana en Cusco", ["mcp_weather_get_forecast"]),
    # screen
    ("mira mi pantalla y dime qué error sale", ["look_at_screen"]),
    ("qué ves en esta imagen que tengo en el escritorio", ["look_at_screen"]),
    # conversation control
    ("empecemos de cero, borra esta conversación", ["new_conversation"]),
    ("vete a dormir", ["sleep"]),
    ("chau, hasta luego", ["sleep"]),
    # terminal
    ("cuánto espacio libre me queda en el disco", ["terminal|skill:diagnostico_espacio"]),
    ("lista los archivos de la carpeta descargas", ["terminal|mcp_filesystem_search_files"]),
    ("arranca el servidor de desarrollo y déjalo corriendo", ["terminal_open"]),
    ("qué terminales tengo abiertas", ["terminal_list"]),
    ("muéstrame lo último que salió en la terminal del servidor", ["terminal_read"]),
    ("cierra esa terminal que dejaste corriendo", ["terminal_close"]),
    ("haz un git status en el repo de eurus", ["terminal"]),
    # settings / modes
    ("activa el modo código", ["settings"]),
    ("cambia la voz a una más grave", ["settings"]),
    ("desactiva la palabra de activación", ["settings"]),
    ("pon el modo inmersivo", ["client_presentation_set"]),
    ("vuelve a mostrarte como la bolita flotante", ["client_presentation_set"]),
    # skills
    ("qué habilidades tienes guardadas", ["skills_list"]),
    ("muéstrame cómo es la skill de nginx", ["skill_view"]),
    ("corre el script de diagnóstico de espacio", ["skill_run"]),
    ("crea una skill para hacer backups de mi carpeta de fotos", ["skill_manage"]),
    ("haz que claude code le escriba el script a esa skill", ["skill_build"]),
    ("expón el puerto 3000 para que mi amigo lo vea desde fuera", ["skill:exponer-puerto-ngrok"]),
    ("ayúdame a montar un proyecto de python con uv", ["skill:python-uv-setup"]),
    ("escríbeme el mensaje de commit siguiendo la convención", ["skill:git-commit-conventional"]),
    ("instala nginx en mi servidor ubuntu", ["skill:deploy-nginx"]),
    ("mi mac está lleno, qué puedo borrar", ["skill:diagnostico_espacio|terminal"]),
    # scripts
    (
        "compara el precio de unas zapatillas en tres tiendas y dime cuál es la más barata",
        ["script_run", "web_search"],
    ),
    # code agents (no session yet)
    (
        "abre una sesión de claude code en el repo eurus y dile que arregle los tests",
        ["acp_create_session"],
    ),
    ("crea un agente con opencode en la carpeta del blog", ["acp_create_session"]),
    ("qué conversaciones viejas tengo con los agentes de código", ["acp_list_history"]),
    ("qué terminó haciendo el agente ayer en la sesión del api", ["acp_read_last_turns"]),
    ("retoma la conversación de ayer con el agente del frontend", ["acp_load_session"]),
    ("reinicia el host de los agentes, se quedó colgado", ["acp_restart_host"]),
    # code agents (session open)
    ("dile al agente que también agregue tests", ["acp_send"], {"acp_sessions": 1}),
    ("para al agente, se está equivocando", ["acp_cancel"], {"acp_sessions": 1}),
    ("cierra la sesión del agente, ya terminamos", ["acp_end_session"], {"acp_sessions": 1}),
    ("qué sesiones de código hay abiertas ahora", ["acp_list_sessions"], {"acp_sessions": 1}),
    ("cámbiale el modelo al agente a opus", ["acp_set_option"], {"acp_sessions": 1}),
    (
        "con qué modelo y esfuerzo está trabajando el agente",
        ["acp_get_options"],
        {"acp_sessions": 1},
    ),
    ("quiero hablar directo con el agente sin que te metas", ["bridge"], {"acp_sessions": 1}),
    ("enséñame el panel del agente en esta pantalla", ["client_acp_show"], {"acp_sessions": 1}),
    (
        "cierra todas las ventanas que abrió ese agente",
        ["client_acp_close_panel_content"],
        {"acp_sessions": 1},
    ),
    # permissions
    ("qué es lo que quiere ejecutar el agente", ["permission_describe"], {"permission": 1}),
    ("sí, déjalo que lo haga", ["permission_choose"], {"permission": 1}),
    ("no le des permiso", ["permission_choose"], {"permission": 1}),
    # content windows
    ("muéstrame el archivo README en una ventana", ["client_content_show"]),
    ("abre este pdf del contrato", ["client_content_show"]),
    (
        "ponle de título 'notas de la reunión' a esa ventana",
        ["client_content_update"],
        {"windows.content": 1},
    ),
    (
        "guarda lo que muestra la ventana en mi carpeta de documentos",
        ["client_content_save_as"],
        {"windows.content": 1},
    ),
    ("cierra todas las ventanas que abriste tú", ["client_content_close_by_source"]),
    ("en qué parte del archivo estoy, qué tengo seleccionado", ["client_editor_get_context"]),
    # pdf & reading
    ("léeme el pdf en voz alta", ["reading"], {"windows.pdf": 1}),
    ("pausa la lectura", ["reading"], {"windows.pdf": 1}),
    ("sigue leyendo desde donde quedaste", ["reading"], {"windows.pdf": 1}),
    ("léeme este documento de texto", ["reading"]),
    ("anota en el pdf que la cláusula tres está mal", ["pdf_comments"], {"windows.pdf": 1}),
    ("qué comentarios le hice al contrato", ["pdf_comments"], {"windows.pdf": 1}),
    ("borra el comentario de la página dos", ["pdf_comments"], {"windows.pdf": 1}),
    # windows
    ("qué ventanas tengo abiertas", ["client_window_list"]),
    ("cierra la ventana de ajustes", ["client_window_close"]),
    ("trae al frente la ventana del diagrama", ["client_window_focus"]),
    ("haz la ventana más pequeña, a la mitad", ["client_window_resize"]),
    ("manda esa ventana a la esquina derecha", ["client_window_move"]),
    ("que esa ventana me siga en todos los escritorios", ["client_window_pin"]),
    ("pon esa ventana a pantalla completa", ["client_window_maximize"]),
    ("abre los ajustes", ["client_window_show"]),
    ("enséñame el historial de conversaciones", ["client_window_show"]),
    ("quiero ver qué sabes ahora mismo, el contexto en vivo", ["client_context_show"]),
    ("reinicia la app de escritorio", ["client_app_restart"]),
    # flows
    ("qué flujos tengo", ["flow_list"]),
    ("lanza el flujo de revisión de código sobre la rama nueva", ["flow_run"]),
    ("cómo va la ejecución del flujo", ["flow"]),
    ("pausa el flujo que está corriendo", ["flow"]),
    ("crea un flujo que primero investigue y luego escriba el informe", ["flow_manage"]),
    ("muéstrame el flujo en la pantalla", ["client_flows_show"]),
    # projects / specs
    ("carga el proyecto de la tesis", ["project"]),
    ("qué proyectos personales tengo activos", ["project"]),
    ("anota en el proyecto de inglés que ya terminé la unidad cinco", ["project"]),
    ("qué spec estoy mirando ahora en la ventana de specs", ["specs_focus"]),
    # canvas
    ("dibújame la arquitectura del backend", ["client_canvas_show", "client_canvas_write"]),
    ("agrega un nodo de base de datos al diagrama", ["client_canvas_write"], {"windows.canvas": 1}),
    (
        "cambia el texto de esa caja por 'API gateway'",
        ["client_canvas_edit"],
        {"windows.canvas": 1},
    ),
    ("une el frontend con la API con una flecha", ["client_canvas_connect"], {"windows.canvas": 1}),
    (
        "quita la flecha entre caché y base de datos",
        ["client_canvas_disconnect"],
        {"windows.canvas": 1},
    ),
    ("borra ese nodo del diagrama", ["client_canvas_remove"], {"windows.canvas": 1}),
    (
        "deshaz lo último que cambiaste en el diagrama",
        ["client_canvas_undo"],
        {"windows.canvas": 1},
    ),
    ("alinea esas cajas a la izquierda", ["client_canvas_move"], {"windows.canvas": 1}),
    (
        "selecciona todos los servicios del diagrama",
        ["client_canvas_select"],
        {"windows.canvas": 1},
    ),
    ("qué hay en el diagrama ahora", ["client_canvas_get_context"], {"windows.canvas": 1}),
    # MCP admin
    ("qué servidores mcp tengo configurados", ["client_mcp_list"]),
    ("agrega el servidor mcp de github", ["client_mcp_add"]),
    ("prueba si el servidor de notion conecta", ["client_mcp_test"]),
    ("activa el mcp de spotify", ["client_mcp_enable"]),
    ("desactiva el servidor de slack", ["client_mcp_disable"]),
    ("borra el mcp de linear", ["client_mcp_remove"]),
    # MCP tools
    ("crea un issue en github diciendo que el login falla", ["mcp_github_create_issue"]),
    ("qué pull requests hay abiertos en eurus", ["mcp_github_list_pull_requests"]),
    ("pasó el CI de la última versión", ["mcp_github_list_workflow_runs"]),
    ("tengo correos nuevos de Ana", ["mcp_gmail_search_emails"]),
    ("mándale un correo a Pedro diciendo que llego tarde", ["mcp_gmail_send_email"]),
    ("déjame un borrador de respuesta para el cliente", ["mcp_gmail_create_draft"]),
    ("qué tengo en la agenda mañana", ["mcp_gcal_list_events"]),
    ("agéndame una reunión con Carla el jueves a las tres", ["mcp_gcal_create_event"]),
    (
        "cuándo tengo un hueco libre esta semana para una llamada de una hora",
        ["mcp_gcal_find_free_time"],
    ),
    ("busca en notion mis apuntes de marketing", ["mcp_notion_search_pages"]),
    ("pon algo de jazz", ["mcp_spotify_play"]),
    ("para la música", ["mcp_spotify_pause"]),
    ("siguiente canción", ["mcp_spotify_next_track"]),
    ("qué canción está sonando", ["mcp_spotify_now_playing"]),
    ("prende la luz de la sala", ["mcp_homeassistant_turn_on"]),
    ("apaga el ventilador del cuarto", ["mcp_homeassistant_turn_off"]),
    ("sube la calefacción a 22 grados", ["mcp_homeassistant_set_temperature"]),
    ("agrega a mis pendientes comprar leche mañana", ["mcp_todoist_add_task"]),
    ("qué tareas tengo para hoy", ["mcp_todoist_list_tasks"]),
    ("avisa en el canal de equipo de slack que el deploy terminó", ["mcp_slack_post_message"]),
    ("recuérdame a las seis llamar a mamá", ["mcp_reminders_create_reminder"]),
    ("cuánto está el dólar hoy en soles", ["mcp_finance_convert_currency"]),
    ("cuánto me demoro en llegar al aeropuerto en carro", ["mcp_maps_directions"]),
    ("hay una farmacia cerca", ["mcp_maps_search_places"]),
    ("traduce esto al inglés: nos vemos el lunes", ["mcp_translate_translate_text"]),
    ("resúmeme este video de youtube", ["mcp_youtube_get_transcript"]),
    ("qué contenedores de docker están corriendo", ["mcp_docker_list_containers"]),
    ("escríbele por whatsapp a Juan que ya salí", ["mcp_whatsapp_send_message"]),
    # multi-step goals
    (
        "revisa mis correos de hoy y agéndame las reuniones que me pidan",
        ["mcp_gmail_search_emails", "mcp_gcal_create_event"],
    ),
    (
        "busca el clima de mañana y si llueve recuérdame llevar paraguas",
        ["mcp_weather_get_forecast", "mcp_reminders_create_reminder"],
    ),
    (
        "mira los errores de sentry y abre un issue en github con el más frecuente",
        ["mcp_sentry_list_issues", "mcp_github_create_issue"],
    ),
]


def queries() -> list[dict]:
    out = []
    for item in Q:
        q, expect = item[0], item[1]
        state = item[2] if len(item) > 2 else {}
        out.append({"q": q, "expect": expect, "state": state})
    return out
