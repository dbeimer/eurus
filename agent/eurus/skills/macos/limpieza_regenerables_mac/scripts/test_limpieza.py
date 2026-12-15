# /// script
# requires-python = ">=3.12"
# dependencies = []
# ///
"""Autocomprobación sobre un HOME falso en un directorio temporal. No toca tu carpeta real.

Uso: uv run --script scripts/test_limpieza.py
"""

import os
import tempfile
from pathlib import Path

from borrado import borrar
from inventario import inventario


def crear(home: Path, rel: str, contenido: str = "x") -> Path:
    p = home / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(contenido)
    return p


def main() -> None:
    os.environ.pop("UV_CACHE_DIR", None)
    with tempfile.TemporaryDirectory() as t:
        home = Path(t)
        a_conservar = [
            crear(home, "Documents/projects/app/src-tauri/Cargo.toml"),
            crear(home, "Documents/projects/app/src-tauri/src/main.rs"),
            crear(home, "Documents/projects/app/package.json"),
            crear(home, "Documents/projects/app/pnpm-lock.yaml"),
            crear(home, "Documents/projects/py/pyproject.toml"),
            crear(home, "Documents/projects/assistant/eurus-agent/.venv/pyvenv.cfg"),
            crear(home, "Documents/projects/sin-manifiesto/node_modules/a.js"),  # sin package.json
            crear(home, "Documents/projects/rust/target/a"),  # target que no es de Tauri
            crear(home, "Downloads/otro.dmg"),
        ]
        a_borrar = [
            crear(home, "Documents/projects/app/src-tauri/target/debug/x"),
            crear(home, "Documents/projects/app/node_modules/dep/i.js"),
            crear(home, "Documents/projects/app/.next/cache/c"),
            crear(home, "Documents/projects/py/.venv/pyvenv.cfg"),
            crear(home, ".cache/uv/wheels/w"),
            crear(home, "Library/Caches/com.app/c"),
            crear(home, "Downloads/blender-5.3.0-macos-arm64.dmg"),
        ]

        inv = inventario(home)
        assert all(inv[g] for g in inv), {g: v for g, v in inv.items() if not v}
        for grupo, items in inv.items():
            for p, _ in items:
                assert borrar(grupo, p, home) is None, (grupo, p)

        assert all(p.exists() for p in a_conservar), [p for p in a_conservar if not p.exists()]
        assert not any(p.exists() for p in a_borrar), [p for p in a_borrar if p.exists()]
        assert (home / "Library/Caches").is_dir()  # se vacía, no se borra
        # Una ruta que no es regenerable nunca se borra aunque se le pase a borrar().
        assert borrar("node_modules", home / "Documents/projects/app", home) is not None
        assert (home / "Documents/projects/app/package.json").exists()
    print("OK")


if __name__ == "__main__":
    main()
