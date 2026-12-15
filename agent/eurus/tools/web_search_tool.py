"""`web_search`: Claude's server-side web search (a separate call to `web_search.model`), with
DuckDuckGo as the fallback when there is no Anthropic key or the call fails."""

import asyncio
import os

from livekit.agents import RunContext

from eurus.adapters.observability.logging import logger
from eurus.application import event_types as ET
from eurus.application.events import emit

# `web_search` in config.yaml overrides these (bootstrap calls `configure`).
OPTIONS = {"model": "claude-sonnet-5-5", "max_uses": 3, "effort": "medium", "country": ""}
PROMPT = (
    "Search the web and answer this for a voice assistant: {query}\n\n"
    "Reply in the language of the question, in at most five short sentences with the concrete "
    "facts (names, figures, dates). End with a line 'Fuentes:' and the site names. If the "
    "results do not answer it, say so plainly."
)
_client = None


def configure(options: dict | None) -> None:
    OPTIONS.update({k: v for k, v in (options or {}).items() if k in OPTIONS})


async def web_search(context: RunContext, query: str) -> str:
    """
    Search the web for up-to-date information.
    Summarize findings in 2-3 spoken sentences. Never read URLs aloud.

    Args:
        query: The search query.
    """
    await emit(ET.WEB_SEARCH, {"query": query})
    logger.info("web_search | query={} model={}", query, OPTIONS["model"])
    if os.environ.get("EURUS_ANTHROPIC_API_KEY"):
        try:
            answer = await _claude(query)
            await emit(ET.WEB_RESULT, {"query": query, "source": "claude"})
            return answer
        except Exception as exc:
            logger.warning("web_search via Claude failed, using DuckDuckGo | {!r}", exc)
    try:
        results = await _ddg(query, limit=5)
    except Exception as e:
        logger.error("web_search failed | error={}", e)
        await emit(ET.TOOL_ERROR, {"tool": "web_search", "error": str(e)})
        return "I couldn't search the web right now."
    await emit(ET.WEB_RESULT, {"query": query, "count": len(results)})
    if not results:
        return "No results found."
    lines = [f"- {r.get('title', '')}: {r.get('body', '')[:300]}" for r in results]
    return f"Found {len(results)} results:\n" + "\n".join(lines)


def _tool() -> dict:
    tool = {"type": "web_search_20260318", "name": "web_search", "max_uses": OPTIONS["max_uses"]}
    location = {"type": "approximate", "timezone": _timezone()}
    if OPTIONS["country"]:
        location["country"] = OPTIONS["country"]
    if location["timezone"] or OPTIONS["country"]:
        tool["user_location"] = {k: v for k, v in location.items() if v}
    return tool


def _timezone() -> str:
    """The Mac's IANA zone (/etc/localtime → …/zoneinfo/America/Lima), or ''."""
    try:
        return os.readlink("/etc/localtime").split("zoneinfo/", 1)[1]
    except (OSError, IndexError):
        return ""


async def _claude(query: str) -> str:
    import anthropic

    global _client
    if _client is None:
        _client = anthropic.AsyncAnthropic(
            api_key=os.environ["EURUS_ANTHROPIC_API_KEY"], timeout=60.0, max_retries=1
        )
    messages = [{"role": "user", "content": PROMPT.format(query=query)}]
    for _ in range(3):  # a long server-side search can stop with pause_turn: resume it
        response = await _client.beta.messages.create(
            model=OPTIONS["model"],
            max_tokens=4096,
            output_config={"effort": OPTIONS["effort"]},
            betas=["server-side-fallback-2026-07-01"],
            fallbacks="default",  # a refusal is retried on another model by the API
            tools=[_tool()],
            messages=messages,
        )
        if response.stop_reason != "pause_turn":
            break
        messages = [messages[0], {"role": "assistant", "content": response.content}]
    if response.stop_reason == "refusal":
        raise RuntimeError("search refused")
    used = getattr(response.usage.server_tool_use, "web_search_requests", 0) or 0
    logger.debug("web_search done | searches={} stop={}", used, response.stop_reason)
    text = "".join(b.text for b in response.content if b.type == "text").strip()
    if not text:
        raise RuntimeError(f"empty answer ({response.stop_reason})")
    return text


async def _ddg(query: str, limit: int) -> list[dict]:
    from duckduckgo_search import DDGS

    def _sync():
        with DDGS() as d:
            return list(d.text(query.replace('"', ""), max_results=limit))

    return await asyncio.get_running_loop().run_in_executor(None, _sync)
