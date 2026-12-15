"""Best-effort teardown of all resources, including partial construction."""

import inspect


async def close_components(components):
    errors = []
    for component in reversed(components):
        close = getattr(component, "aclose", None)
        if close is None:
            continue
        try:
            result = close()
            if inspect.isawaitable(result):
                await result
        except Exception as exc:
            errors.append(exc)
    if errors:
        raise ExceptionGroup("Errors closing provider resources", errors)
