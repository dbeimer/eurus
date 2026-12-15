"""Interactive OAuth setup presentation; no credential persistence logic."""

import asyncio
import getpass
import subprocess
import time

from eurus.adapters.auth.openai_oauth import OAuthTokens
from eurus.adapters.auth.setup import available_models, configure, save_token
from eurus.config.paths import PROJECT_DIR


def main():
    try:
        print("Configurar LLM con OAuth de OpenAI")
        print("1. Iniciar sesión en el navegador (URL y guardado automático)")
        print("2. Pegar un access token existente")
        choice = input("Opción [1]: ").strip() or "1"
        pasted = None
        if choice == "1":
            subprocess.run(["node", str(PROJECT_DIR / "scripts/openai-login.mjs")], check=True)
            token = asyncio.run(OAuthTokens().token())
        elif choice == "2":
            token = getpass.getpass("Access token (entrada oculta): ").strip()
            if not token or any(c.isspace() for c in token):
                raise RuntimeError("El access token está vacío o contiene espacios.")
            minutes = float(input("Minutos de validez restantes [60]: ").strip() or "60")
            if not 1 < minutes <= 43200:
                raise RuntimeError("Indica una duración entre 2 y 43200 minutos.")
            pasted = {"access_token": token, "expires_at": time.time() + minutes * 60}
        else:
            raise RuntimeError("Opción desconocida.")
        models = asyncio.run(available_models(token))
        if not models:
            raise RuntimeError("La cuenta no devolvió modelos disponibles para OAuth.")
        for i, model in enumerate(models, 1):
            print(f"{i}. {model}")
        selected = int(input("Número del modelo: "))
        if not 1 <= selected <= len(models):
            raise RuntimeError("Número de modelo fuera de rango.")
        if pasted:
            save_token(pasted)
        configure(models[selected - 1])
        print("Listo: pipeline configurado con OAuth.")
        print("Inicia: uv run --no-sync eurus console_v2")
        if pasted:
            print("El token pegado no se renueva automáticamente; repite el asistente al expirar.")
    except (KeyboardInterrupt, EOFError):
        print("\nConfiguración cancelada.")
    except Exception:
        # SDK/network exceptions can contain credentials or response bodies.
        print("No se completó la configuración. Comprueba el acceso, el token y la selección.")
        raise SystemExit(1) from None
