"""Eurus' agent cursors for Cua Driver (the desktop MCP): white and greys only, glass style.

  ai.eurus.cursor.glass   a glass diamond: never reads as the system arrow
  ai.eurus.cursor.arrow   Cua's own arrow shape with the same glass style

Each is translucent grey glass with a white edge, a thin dark rim so it shows on light
backgrounds, and a glow of stacked faint strokes (profile v2 has no blur) breathing on a 3 s
loop. Cua paints only `idle` for custom themes; the other eleven actions must exist, so they
share its artwork.

    python3 build_eurus_theme.py                 # writes the .lottie sources here
    cua-driver cursor-theme build eurus-glass.lottie --output eurus-glass.cua-theme
    cua-driver cursor-theme install eurus-glass.cua-theme
"""

from pathlib import Path
from zipfile import ZipFile

from build_default_theme import (
    CANVAS,
    CURSOR_PATH,
    FPS,
    HOTSPOT,
    WHITE,
    animated,
    encoded_json,
    fill,
    lottie,
    points,
    shape_layer,
    static,
    stroke,
    write_entry,
)

FRAMES = 90  # breathing loop
BLACK = [0, 0, 0, 1]
GREY = [0.5, 0.5, 0.5, 1]
C, R = 64, 32  # diamond centre (its hotspot) and half diagonal
ACTIONS = [
    "idle", "observe", "click", "drag", "scroll", "text",
    "key", "navigate", "app", "transfer", "record", "system",
]


def diamond(r: float):
    return points([(C, C - r), (C + r, C), (C, C + r), (C - r, C)], closed=True, name="Diamond")


def glass(shape, frames: int, extras=()):
    """Glow, dark rim, grey glass, `extras`, white edge: bottom to top."""
    breathe = animated([(0, 70), (frames // 2, 100), (frames, 70)]) if frames > 1 else static(85)
    layers = []
    for width, opacity in [(30, 1.6), (24, 2.2), (18, 3.0), (13, 4.2), (9, 6.0)]:
        layers.append(([shape, stroke(WHITE, width, opacity)], breathe))
    layers += [([shape, stroke(BLACK, 6, 60)], None), ([shape, fill(GREY, 38)], None)]
    layers += [(e, None) for e in extras]
    layers.append(([shape, stroke(WHITE, 2.5)], None))
    return [shape_layer(i, f"L{i}", s, frames, opacity=o) for i, (s, o) in enumerate(layers, 1)]


def diamond_layers(frames: int):
    sheen = [points([(C, C - R), (C + R, C), (C - R, C)], closed=True), fill(WHITE, 16)]
    core = [diamond(4), fill(WHITE), stroke(BLACK, 1.5, 55)]
    return glass(diamond(R), frames, extras=[sheen]) + [
        shape_layer(99, "Core", core, frames)
    ]


def arrow_layers(frames: int):
    return glass(CURSOR_PATH, frames)


THEMES = {
    "eurus-glass": ("ai.eurus.cursor.glass", "Eurus Glass", diamond_layers, (C, C)),
    "eurus-arrow": ("ai.eurus.cursor.arrow", "Eurus Glass Arrow", arrow_layers, HOTSPOT),
}


def build(name: str, out_dir: Path) -> Path:
    theme_id, title, layers, hotspot = THEMES[name]
    anims = {
        f"action_{a}": lottie(f"action_{a}", n, layers(n))
        for a in ACTIONS
        for n in [FRAMES if a == "idle" else 1]
    }
    theme = {
        "schema": "cua.cursor-theme/2",
        "id": theme_id,
        "name": title,
        "version": "1.1.0",
        "author": "Eurus",
        "license": "MIT",
        "compatibility": {"profile": "cua-driver-actions-v2", "semantics": 2},
        "canvas": {"width": CANVAS, "height": CANVAS, "fps": FPS},
        "hotspot": {"x": hotspot[0], "y": hotspot[1]},
        "actions": {a: {"animation": f"action_{a}", "still_frame": 0} for a in ACTIONS},
    }
    manifest = {
        "version": "2",
        "generator": "Eurus cursor generator",
        "animations": [{"id": k, "name": k} for k in anims],
    }
    path = out_dir / f"{name}.lottie"
    with ZipFile(path, "w") as z:
        write_entry(z, "manifest.json", encoded_json(manifest))
        write_entry(z, "cua/theme.json", encoded_json(theme))
        for k, v in anims.items():
            write_entry(z, f"a/{k}.json", encoded_json(v))
    return path


if __name__ == "__main__":
    for name in THEMES:
        print(build(name, Path(__file__).parent))
