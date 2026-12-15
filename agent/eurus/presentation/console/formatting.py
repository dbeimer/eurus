"""Terminal-only text sanitization."""


def plain(value: object, limit: int = 1200) -> str:
    return "".join(c for c in str(value) if c.isprintable() or c == "\n")[:limit]
