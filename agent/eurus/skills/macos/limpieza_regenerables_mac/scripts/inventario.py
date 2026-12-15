# /// script
# requires-python = ">=3.10"
# dependencies = []
# ///
"""Inventario de carpetas regenerables. Solo lectura: nunca borra nada.

Uso: uv run --script scripts/inventario.py [grupo ...]
"""

import argparse
import os
from pathlib import Path

GB = 1024**3
# nombre: (descripción, cómo se regenera)
GRUPOS = {
    "target": ("Compilaciones Rust de proyectos Tauri", "cargo build (o pnpm tauri dev)"),
    "node_modules": ("Dependencias de Node", "pnpm install"),
    "next": ("Cachés de compilación de Next.js", "next dev / next build"),
    "venv": ("Entornos de Python (menos los de assistant)", "uv sync"),
    "uv": ("Caché de uv", "se regenera sola"),
    "cache_sistema": (
        "Cachés de ~/Library/Caches",
        "se regeneran solas (Playwright: playwright install)",
    ),
    "blender": ("Instaladores de Blender en Descargas", "volver a descargarlo si hace falta"),
}
# No se entra dentro de estas carpetas al buscar (ahorra tiempo y evita anidados).
PODAR = {"node_modules", ".venv", "venv", "target", ".next", ".git"}


def raices(home: Path) -> list[Path]:
    return [r for r in (home / "Documents", home / "development") if r.is_dir()]


def assistant(home: Path) -> Path:
    return home / "Documents/projects/assistant"


def uv_cache(home: Path) -> Path:
    # ponytail: solo UV_CACHE_DIR o la ruta por defecto en macOS;
    # `uv cache dir` si algún día se configura en uv.toml
    return Path(os.environ.get("UV_CACHE_DIR") or home / ".cache/uv")


def grupo_de_proyecto(p: Path, home: Path) -> str | None:
    """Grupo al que pertenece una carpeta de proyecto, o None si no es regenerable con seguridad.

    Se usa al inventariar y otra vez justo antes de borrar.
    """
    if p.is_symlink() or not p.is_dir():
        return None
    padre = p.parent
    if p.name == "target" and padre.name == "src-tauri" and (padre / "Cargo.toml").is_file():
        return "target"
    if p.name == "node_modules" and (padre / "package.json").is_file():
        return "node_modules"
    if p.name == ".next" and (padre / "package.json").is_file():
        return "next"
    if (
        p.name in (".venv", "venv")
        and (p / "pyvenv.cfg").is_file()
        and assistant(home) not in p.parents
    ):
        return "venv"
    return None


def tamano(p: Path) -> int:
    """Bytes ocupados en disco, como du (los enlaces duros cuentan cada vez)."""
    if p.is_symlink() or p.is_file():
        return os.lstat(p).st_blocks * 512
    total = 0
    for raiz, _dirs, archivos in os.walk(p):
        for nombre in archivos:
            try:
                total += os.lstat(os.path.join(raiz, nombre)).st_blocks * 512
            except OSError:
                pass
    return total


def inventario(home: Path, solo: list[str] | None = None) -> dict[str, list[tuple[Path, int]]]:
    """{grupo: [(ruta, bytes), ...]} ordenado de mayor a menor."""
    solo = set(solo or GRUPOS)
    res: dict[str, list[Path]] = {g: [] for g in GRUPOS if g in solo}

    if solo & {"target", "node_modules", "next", "venv"}:
        for raiz in raices(home):
            for dirpath, dirs, _ in os.walk(raiz):
                for d in [d for d in dirs if d in PODAR]:
                    dirs.remove(d)
                    g = grupo_de_proyecto(Path(dirpath) / d, home)
                    if g in res:
                        res[g].append(Path(dirpath) / d)

    if "uv" in res and uv_cache(home).is_dir():
        res["uv"].append(uv_cache(home))
    caches = home / "Library/Caches"
    if "cache_sistema" in res and caches.is_dir():
        res["cache_sistema"] = list(caches.iterdir())
    if "blender" in res:
        res["blender"] = sorted((home / "Downloads").glob("blender-*.dmg"))

    return {g: sorted(((p, tamano(p)) for p in ps), key=lambda x: -x[1]) for g, ps in res.items()}


def corta(p: Path, home: Path) -> str:
    return str(p).replace(str(home), "~", 1)


def mostrar(inv: dict, home: Path) -> int:
    total = 0
    for g, items in inv.items():
        sub = sum(b for _, b in items)
        total += sub
        desc, regen = GRUPOS[g]
        print(f"\n[{g}] {desc}: {sub / GB:.2f} GB. Regenerar: {regen}")
        grandes = [(p, b) for p, b in items if b >= GB // 100]
        for p, b in grandes:
            print(f"  {b / GB:6.2f} GB  {corta(p, home)}")
        if len(items) > len(grandes):
            print(
                f"  ... y {len(items) - len(grandes)} rutas de menos de 0.01 GB (también se borran)"
            )
        if not items:
            print("  (nada)")
    print(f"\nTotal: {total / GB:.2f} GB")
    return total


def leer_grupos(ap: argparse.ArgumentParser, grupos: list[str]) -> list[str]:
    malos = [g for g in grupos if g not in GRUPOS]
    if malos:
        ap.error(f"grupos desconocidos: {', '.join(malos)}. Válidos: {', '.join(GRUPOS)}")
    return grupos


def main() -> None:
    ap = argparse.ArgumentParser(description="Inventario de regenerables (solo lectura).")
    ap.add_argument(
        "grupos", nargs="*", metavar="grupo", help=", ".join(GRUPOS) + " (vacío = todos)"
    )
    home = Path.home()
    mostrar(inventario(home, leer_grupos(ap, ap.parse_args().grupos)), home)


if __name__ == "__main__":
    main()
