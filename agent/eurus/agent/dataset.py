"""Every LLM call Eurus makes, saved as a training example (OpenAI chat format, JSONL per day).

One line = exactly what the model saw (messages + tools) and what it answered (text + tool
calls). The system prompt and the tool schemas are ~50 KB and rarely change, so each is stored
once under its hash (`prompts/<h>.txt`, `tools/<h>.json`) and the line keeps only the hash.

Off unless `dataset.enabled` (docs/dataset.md). Every text goes through `scrub` before it is
hashed or written. Recording stops above `dataset.max_mb`; days older than `dataset.keep_days`
go at startup (0 keeps them). `synthetic/` and `seed-logs-*.jsonl` share the folder and are
never touched: only the `YYYY-MM-DD.jsonl` days and the prompts/tools no line cites any more.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import time
import uuid
from datetime import date, timedelta
from pathlib import Path

from livekit.agents import llm
from loguru import logger

from eurus.config.paths import project_path

DIR = project_path("storage/dataset")
OPTIONS = {"enabled": False, "keep_days": 0, "max_mb": 500}  # `dataset` in config.yaml
REDACTED = "[redacted]"

_DAY = re.compile(r"^\d{4}-\d{2}-\d{2}\.jsonl$")
_STORED = re.compile(r"^[0-9a-f]{16}\.(txt|json)$")
_CITED = re.compile(r'"(?:system|tools)": "([0-9a-f]{16})"')
_SECRETS = re.compile(
    r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?(?:-----END [A-Z ]*PRIVATE KEY-----|\Z)"
    r"|\bsk-[A-Za-z0-9_-]{16,}"
    r"|\bgh[pousr]_[A-Za-z0-9]{20,}|\bgithub_pat_[A-Za-z0-9_]{20,}"
    r"|\bAKIA[0-9A-Z]{16}\b"
    r"|\bxox[baprs]-[A-Za-z0-9-]{10,}"
    r"|\beyJ[\w-]{8,}\.[\w-]{8,}\.[\w-]+",
    re.DOTALL,
)
_BEARER = re.compile(r"(?i)\b((?:Bearer|Basic)\s+)[\w.~+/=-]{8,}")
# A sensitive name, then its value: quoted (`"api_key": "…"`, also inside escaped JSON) or bare
# (`TOKEN=…`). A quoted name with a bare value (`"token": 12`) stays: replacing it would break
# the JSON of a tool call's arguments. The replacement has no quote or backslash for the same
# reason.
# ponytail: by name and shape only; a value with an escaped quote is cut at it, and personal
# data that is not a credential is not recognised. An entity model if that is ever needed.
_NAME = r"(?:password|passwd|contraseña|secret|token|api[_-]?key|authorization)(?![A-Za-z0-9])"
_QUOTED = re.compile(rf"""(?i)({_NAME}\\*["']?\s*[:=]\s*\\*["'])[^"'\\\n]+""")
_BARE = re.compile(rf"""(?i)({_NAME}\s*[:=]\s*)(?!\[redacted\])[^\s"'\\,;&]+""")

_size: int | None = None  # bytes the record takes; counted once, then added to on each line
_warned = False


def configure(options: dict) -> None:
    """The validated `dataset` section (`settings.dataset_options`), also when it changes live."""
    global _size
    OPTIONS.update(options)
    _size = None


def scrub(value):
    """`value` (text, or lists and dicts of it) with credentials replaced by `[redacted]`."""
    env = sorted(
        (
            v
            for k, v in os.environ.items()
            if k.endswith(("_KEY", "_SECRET", "_TOKEN")) and len(v) >= 8
        ),
        key=len,
        reverse=True,
    )

    def walk(item):
        if isinstance(item, dict):
            return {k: walk(v) for k, v in item.items()}
        if isinstance(item, list):
            return [walk(v) for v in item]
        if not isinstance(item, str):
            return item
        for secret in env:
            item = item.replace(secret, REDACTED)
        item = _BEARER.sub(rf"\1{REDACTED}", _SECRETS.sub(REDACTED, item))
        return _BARE.sub(rf"\1{REDACTED}", _QUOTED.sub(rf"\1{REDACTED}", item))

    return walk(value)


def _days() -> list[Path]:
    return sorted(p for p in DIR.glob("*.jsonl") if _DAY.match(p.name))


def _own() -> list[Path]:
    """The record's files: its days and stored prompts/tools. Nothing else in the folder."""
    stored = [p for kind in ("prompts", "tools") for p in (DIR / kind).glob("*")]
    return _days() + [p for p in stored if _STORED.match(p.name)]


def _bytes() -> int:
    return sum(p.stat().st_size for p in _own())


def _full() -> bool:
    """Above `max_mb`: nothing more is recorded (and nothing deleted); warns once."""
    global _size, _warned
    if _size is None:
        _size = _bytes()
    if _size <= OPTIONS["max_mb"] * 1024 * 1024:
        _warned = False
        return False
    if not _warned:
        logger.warning("Dataset over dataset.max_mb: not recording | mb={}", OPTIONS["max_mb"])
        _warned = True
    return True


def _append(path: Path, text: str) -> None:
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
    with open(fd, "a", encoding="utf-8") as f:
        f.write(text)


def _stored(kind: str, ext: str, text: str) -> str:
    h = hashlib.sha256(text.encode()).hexdigest()[:16]
    path = DIR / kind / f"{h}.{ext}"
    if not path.exists():
        _append(path, text)
    return h


def _drop_orphans() -> None:
    """Delete the stored prompts/tools no remaining line cites. Every `.jsonl` left in the
    folder counts as citing (the seed logs and `synthetic/` too), so theirs stay."""
    cited: set[str] = set()
    for path in DIR.rglob("*.jsonl"):
        with path.open(encoding="utf-8", errors="replace") as f:
            for line in f:
                cited.update(_CITED.findall(line))
    for path in _own():
        if not _DAY.match(path.name) and path.stem not in cited:
            path.unlink(missing_ok=True)


def cleanup(today: date | None = None) -> int:
    """At startup: delete the days older than `keep_days` and what only they cited. 0 keeps
    everything and touches nothing. Returns how many days went."""
    global _size
    keep = OPTIONS["keep_days"]
    if keep <= 0 or not DIR.is_dir():
        return 0
    limit = ((today or date.today()) - timedelta(days=keep)).isoformat()
    old = [p for p in _days() if p.stem < limit]
    for path in old:
        path.unlink(missing_ok=True)
    _drop_orphans()
    _size = None
    return len(old)


def clear() -> int:
    """Delete the whole record (the user asked): days, then the prompts/tools left uncited."""
    global _size
    days = _days()
    for path in days:
        path.unlink(missing_ok=True)
    _drop_orphans()
    _size = None
    return len(days)


def info() -> dict:
    days = _days()
    return {
        "enabled": OPTIONS["enabled"],
        "bytes": _bytes(),
        "days": len(days),
        "first": days[0].stem if days else None,
        "last": days[-1].stem if days else None,
    }


def record(chat_ctx, tools, text: str, calls: list, interrupted: bool = False) -> None:
    """Append one example; a failure is logged, never raised into the conversation."""
    global _size
    try:
        if not OPTIONS["enabled"] or _full():
            return
        messages, _ = chat_ctx.to_provider_format("openai", inject_dummy_user_message=False)
        system = None
        if messages and messages[0].get("role") == "system":
            system = _stored("prompts", "txt", scrub(str(messages[0]["content"])))
            messages = messages[1:]
        schemas = scrub(llm.ToolContext(tools or []).parse_function_tools("openai"))
        reply: dict = {"role": "assistant", "content": text or None}
        if calls:
            reply["tool_calls"] = [
                {
                    "id": c.call_id,
                    "type": "function",
                    "function": {"name": c.name, "arguments": c.arguments},
                }
                for c in calls
            ]
        line = {
            "id": uuid.uuid4().hex,
            "ts": time.time(),
            "interrupted": interrupted,  # cut by the user or a newer turn: a hint, not a label
            "system": system,
            "tools": _stored("tools", "json", json.dumps(schemas, ensure_ascii=False)),
            "messages": scrub([*messages, reply]),
        }
        out = json.dumps(line, ensure_ascii=False, default=str) + "\n"
        _append(DIR / f"{time.strftime('%Y-%m-%d')}.jsonl", out)
        # ponytail: a new prompt/tools file is not added here; the next start counts it.
        _size = (_size or 0) + len(out.encode())
    except Exception as exc:
        logger.warning("Dataset example not saved | {!r}", exc)


def load(path: str | Path) -> list[dict]:
    """Lines of one day with `system` and `tools` resolved back: ready for a chat template."""
    out = []
    for raw in Path(path).read_text(encoding="utf-8").splitlines():
        ex = json.loads(raw)
        if ex["system"]:
            prompt = (DIR / "prompts" / f"{ex['system']}.txt").read_text(encoding="utf-8")
            ex["messages"] = [{"role": "system", "content": prompt}, *ex["messages"]]
        ex["tools"] = json.loads((DIR / "tools" / f"{ex['tools']}.json").read_text())
        out.append(ex)
    return out
