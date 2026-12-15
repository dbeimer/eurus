# /// script
# requires-python = ">=3.10"
# dependencies = []
# ///
"""Diagnóstico de espacio en disco. Solo lectura: nunca borra nada."""

import argparse
import heapq
import os
import shutil
from pathlib import Path

GB = 1024**3
N_TOP = 20
CARPETAS = ["~/Downloads", "~/Desktop", "~/Documents", "~/Library/Caches", "~/.Trash"]


def tamano(ruta: Path, top: list | None = None) -> tuple[int, bool]:
    """Bytes ocupados en disco (como du) y si hubo subcarpetas ilegibles.

    Si se pasa `top`, mantiene en él un min-heap de (bytes, ruta) con los N_TOP mayores.
    """
    errores = []
    total = 0
    for raiz, _dirs, archivos in os.walk(ruta, onerror=errores.append):
        for nombre in archivos:
            archivo = os.path.join(raiz, nombre)
            try:
                b = os.lstat(archivo).st_blocks * 512
            except OSError:
                continue
            total += b
            if top is not None:
                (heapq.heappush if len(top) < N_TOP else heapq.heappushpop)(top, (b, archivo))
    if errores and errores[0].filename == str(ruta):
        raise errores[0]
    return total, bool(errores)


def main() -> None:
    p = argparse.ArgumentParser(description="Diagnóstico de espacio (solo lectura).")
    p.add_argument("--archivos", action="store_true", help="listar los archivos más pesados")
    top = [] if p.parse_args().archivos else None
    uso = shutil.disk_usage("/")
    print(f"Disco: {uso.free / GB:.1f} GB libres de {uso.total / GB:.1f} GB")
    filas, avisos = [], []
    for c in CARPETAS:
        ruta = Path(c).expanduser()
        if not ruta.is_dir():
            avisos.append(f"{c}: no existe")
            continue
        try:
            bytes_, parcial = tamano(ruta, top)
        except OSError:
            avisos.append(f"{c}: no se puede leer (permiso denegado)")
            continue
        filas.append((bytes_, c + (" (parcial)" if parcial else "")))
    for bytes_, c in sorted(filas, reverse=True):
        print(f"{c}: {bytes_ / GB:.2f} GB")
    for a in avisos:
        print(a)
    if top is not None:
        print(f"\nLos {N_TOP} archivos más pesados:")
        for b, archivo in sorted(top, reverse=True):
            print(f"{b / GB:.2f} GB  {archivo.replace(str(Path.home()), '~', 1)}")


if __name__ == "__main__":
    main()
