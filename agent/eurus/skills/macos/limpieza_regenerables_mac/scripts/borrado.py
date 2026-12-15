# /// script
# requires-python = ">=3.12"
# dependencies = []
# ///
"""Borra SOLO los grupos regenerables aprobados, tras confirmación.

Uso: uv run --script scripts/borrado.py grupo [grupo ...] [--confirmado]

Recalcula el inventario (no acepta rutas sueltas) y vuelve a validar cada ruta justo
antes de borrarla. Nunca toca código, package.json, lockfiles, configuración ni los
entornos de Python del proyecto assistant.
"""

import argparse
import os
import shutil
import sys
from pathlib import Path

from inventario import GB, GRUPOS, grupo_de_proyecto, inventario, leer_grupos, mostrar, uv_cache


def permitido(grupo: str, p: Path, home: Path) -> bool:
    """Última comprobación antes de borrar `p`."""
    if p.is_symlink() and grupo != "cache_sistema":
        return False
    if grupo in ("target", "node_modules", "next", "venv"):
        return grupo_de_proyecto(p, home) == grupo
    if grupo == "uv":
        return p == uv_cache(home) and p.name == "uv"
    if grupo == "cache_sistema":
        return p.parent == home / "Library/Caches"
    if grupo == "blender":
        return (
            p.parent == home / "Downloads" and p.name.startswith("blender-") and p.suffix == ".dmg"
        )
    return False


def borrar(grupo: str, p: Path, home: Path) -> str | None:
    """Borra `p`; devuelve un aviso si no se pudo (o no se debía)."""
    if not permitido(grupo, p, home):
        return f"omitido (no pasa la validación): {p}"
    try:
        if p.is_dir() and not p.is_symlink():
            # ponytail: rmtree directo para uv; `uv cache clean` espera al lock
            # que tiene el propio `uv run`
            errores: list[str] = []
            shutil.rmtree(p, onexc=lambda _f, ruta, _e: errores.append(ruta))
            return f"parcial ({len(errores)} elementos protegidos): {p}" if errores else None
        os.unlink(p)
    except OSError as e:
        return f"error en {p}: {e}"
    return None


def main() -> None:
    ap = argparse.ArgumentParser(description="Borrado de regenerables aprobados.")
    ap.add_argument("grupos", nargs="+", metavar="grupo", help=", ".join(GRUPOS))
    ap.add_argument(
        "--confirmado",
        action="store_true",
        help="no preguntar; usar solo si el usuario ya dijo que sí a estos grupos",
    )
    args = ap.parse_args()
    grupos = leer_grupos(ap, args.grupos)
    home = Path.home()

    inv = inventario(home, grupos)
    if not mostrar(inv, home):
        print("Nada que borrar.")
        return
    if not args.confirmado:
        try:
            ok = (
                input(f"\n¿Borrar todo lo anterior ({', '.join(grupos)})? Escribe 'si': ")
                .strip()
                .lower()
            )
        except EOFError:
            ok = ""
        if ok not in ("si", "sí"):
            print("Cancelado. No se borró nada.")
            sys.exit(1)

    antes = shutil.disk_usage("/").free
    for grupo, items in inv.items():
        for p, _ in items:
            aviso = borrar(grupo, p, home)
            if aviso:
                print(aviso)
    liberado = shutil.disk_usage("/").free - antes
    print(
        f"\nLiberado: {liberado / GB:.2f} GB. "
        f"Libre ahora: {shutil.disk_usage('/').free / GB:.1f} GB"
    )


if __name__ == "__main__":
    main()
