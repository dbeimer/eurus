"""Every LLM call Eurus makes, saved as a training example (OpenAI chat format, JSONL per day).

One line = exactly what the model saw (messages + tools) and what it answered (text + tool
calls). The system prompt and the tool schemas are ~50 KB and rarely change, so each is stored
once under its hash (`prompts/<h>.txt`, `tools/<h>.json`) and the line keeps only the hash.
Never pruned; filtering good/bad examples happens later, offline.
"""

from __future__ import annotations

import hashlib
import json
import time
import uuid
from pathlib import Path

from livekit.agents import llm
from loguru import logger

from eurus.config.paths import project_path

DIR = project_path("storage/dataset")


def _stored(kind: str, ext: str, text: str) -> str:
    h = hashlib.sha256(text.encode()).hexdigest()[:16]
    path = DIR / kind / f"{h}.{ext}"
    if not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    return h


def record(chat_ctx, tools, text: str, calls: list, interrupted: bool = False) -> None:
    """Append one example; a failure is logged, never raised into the conversation."""
    try:
        messages, _ = chat_ctx.to_provider_format("openai", inject_dummy_user_message=False)
        system = None
        if messages and messages[0].get("role") == "system":
            system = _stored("prompts", "txt", str(messages[0]["content"]))
            messages = messages[1:]
        schemas = llm.ToolContext(tools or []).parse_function_tools("openai")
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
            "messages": [*messages, reply],
        }
        day = DIR / f"{time.strftime('%Y-%m-%d')}.jsonl"
        day.parent.mkdir(parents=True, exist_ok=True)
        with day.open("a", encoding="utf-8") as f:
            f.write(json.dumps(line, ensure_ascii=False, default=str) + "\n")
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
