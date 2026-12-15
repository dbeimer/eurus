"""ChatGPT OAuth credentials for the LiveKit Responses adapter."""

import asyncio
import json
import os
import tempfile
import time
from pathlib import Path

import httpx2 as httpx
from livekit.plugins import openai as livekit_openai
from openai import AsyncOpenAI

from eurus.config.paths import TOKEN_PATH


class OAuthTokens:
    def __init__(self, path=TOKEN_PATH):
        self.path = Path(path)
        self.lock = asyncio.Lock()

    async def token(self):
        async with self.lock:
            try:
                data = json.loads(self.path.read_text())
            except (OSError, ValueError) as exc:
                raise RuntimeError("Inicia sesión con: node scripts/openai-login.mjs") from exc
            if data.get("access_token") and data.get("expires_at", 0) > time.time() + 60:
                return data["access_token"]
            if not data.get("refresh_token"):
                raise RuntimeError("Sesión OAuth expirada. Ejecuta node scripts/openai-login.mjs")
            async with httpx.AsyncClient() as client:
                response = await client.post(
                    "https://auth.openai.com/api/accounts/oauth/token",
                    data={
                        "grant_type": "refresh_token",
                        "client_id": data["client_id"],
                        "refresh_token": data["refresh_token"],
                        "resource": "https://api.openai.com/v1",
                    },
                    timeout=30,
                )
            if response.status_code != 200:
                raise RuntimeError(
                    "No se pudo renovar OAuth. Ejecuta node scripts/openai-login.mjs"
                )
            updated = response.json()
            if not updated.get("access_token"):
                raise RuntimeError("Respuesta OAuth sin access_token")
            data.update(updated)
            data["expires_at"] = time.time() + float(updated.get("expires_in", 0))
            temporary = None
            try:
                with tempfile.NamedTemporaryFile(mode="w", dir=self.path.parent, delete=False) as f:
                    temporary = Path(f.name)
                    os.chmod(temporary, 0o600)
                    json.dump(data, f)
                temporary.replace(self.path)
            finally:
                if temporary:
                    temporary.unlink(missing_ok=True)
            return data["access_token"]


async def create_oauth_llm(model):
    tokens = OAuthTokens()
    await tokens.token()  # Fail before downloading/opening audio if login is missing.
    client = AsyncOpenAI(api_key=tokens.token, base_url="https://api.openai.com/v1")
    engine = livekit_openai.responses.LLM(
        model=model,
        client=client,
        use_websocket=False,
        store=False,
        # OAuth model catalogs may advertise models without cache breakpoint support.
        prompt_cache_breakpoints=False,
    )
    # Custom clients are owned by the caller rather than by the plugin.
    original_close = engine.aclose

    async def close():
        try:
            await original_close()
        finally:
            await client.close()

    engine.aclose = close
    return engine
