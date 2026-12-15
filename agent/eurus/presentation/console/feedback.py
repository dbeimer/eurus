"""Console wording and formatting for structured application results/events."""

from eurus.application.ports import OperationResult

MESSAGES = {
    "busy": "Eurus está ocupado. Conservamos tu mensaje; espera un momento.",
    "blocked": "Reintenta iniciar una nueva conversación o cierra la sesión.",
    "reset_started": "Comenzando una nueva conversación…",
    "reset_complete": "Nueva conversación lista.",
    "reset_failed": "No se pudo reiniciar. Reintenta iniciar una nueva conversación.",
    "mode_failed": "No se pudo cambiar de modo. Puedes reintentar el cambio.",
    "submit_failed": "No se pudo enviar. Puedes reintentar el envío.",
    "reply_failed": "La respuesta falló. Puedes volver a escribir.",
    "interrupt_failed": "No se pudo interrumpir.",
}


def feedback(result: OperationResult) -> str:
    message = MESSAGES.get(result.code, "")
    return f"{message} {result.detail}".strip() if message else ""


def activity_text(event) -> str:
    details = " · ".join(f"{key}: {value}" for key, value in event.payload.items())
    return f"{event.type.lower()}  {details}"
