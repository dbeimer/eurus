"""A side call to the session's model, outside the voice turn: the whole reply as text."""


async def complete(llm, ctx) -> str:
    parts = []
    async with llm.chat(chat_ctx=ctx) as stream:
        async for chunk in stream:
            if chunk.delta is not None and chunk.delta.content:
                parts.append(chunk.delta.content)
    return "".join(parts).strip()
