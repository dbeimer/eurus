"""Markdown documents with YAML frontmatter, shared by skills and project cards.

One parser, one name rule and one folder scan (add-active-project-context D0): a document
whose frontmatter is broken is kept with fallback metadata and a warning, never dropped.
"""

import os
import re
from pathlib import Path

from eurus.adapters.observability.logging import logger

MAX_NAME_LENGTH = 64
# Names: lowercase, digits, hyphen, underscore, dot; first char a letter or digit.
VALID_NAME_RE = re.compile(r"^[a-z0-9][a-z0-9._-]*$")


def parse_frontmatter(content: str, kind: str = "Document") -> tuple[dict, str]:
    """(metadata, body). Without frontmatter, or with an invalid one, ({}, content)."""
    if not content.startswith("---"):
        return {}, content
    parts = content.split("---", 2)
    if len(parts) < 3:
        return {}, content
    try:
        import yaml

        meta = yaml.safe_load(parts[1])
        if meta is None:
            meta = {}
        if not isinstance(meta, dict):
            logger.warning(
                "{} frontmatter must be a YAML mapping | type={}", kind, type(meta).__name__
            )
            return {}, content
        return meta, parts[2].lstrip("\n")
    except Exception as e:
        logger.warning("{} frontmatter parse failed | error={}", kind, e)
        return {}, content


def load_metadata(path: Path, required: tuple[str, ...], kind: str = "Document") -> dict | None:
    """The frontmatter of `path`, or None when the file is missing. A missing required key
    is warned; the caller decides whether to fall back or skip."""
    if not path.exists():
        return None
    meta, _ = parse_frontmatter(path.read_text(encoding="utf-8"), kind)
    missing = [k for k in required if k not in meta]
    if missing:
        logger.warning("{} missing required frontmatter | path={} need={}", kind, path, missing)
        meta["_missing"] = missing
    return meta


def write_document(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".md.tmp")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, path)


def validate_name(name: str, kind: str = "Document") -> str | None:
    if not name:
        return f"{kind} name is required."
    if len(name) > MAX_NAME_LENGTH:
        return f"{kind} name exceeds {MAX_NAME_LENGTH} characters."
    if not VALID_NAME_RE.match(name):
        return (
            f"Invalid {kind.lower()} name '{name}'. Use lowercase letters, numbers, "
            "hyphens, dots, and underscores. Must start with a letter or digit."
        )
    return None
