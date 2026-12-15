"""A rotating cloud of white particles, projected into Unicode braille cells."""

import math
from functools import lru_cache

from rich.color import Color
from rich.style import Style
from rich.text import Text

DOTS = ((1, 8), (2, 16), (4, 32), (64, 128))


@lru_cache(maxsize=16)
def surface(count: int) -> tuple[tuple[float, float, float], ...]:
    points = []
    golden_angle = math.pi * (3 - math.sqrt(5))
    for index in range(count):
        y = 1 - 2 * (index + 0.5) / count
        radius = math.sqrt(1 - y * y)
        angle = index * golden_angle
        points.append((radius * math.cos(angle), y, radius * math.sin(angle)))
    return tuple(points)


@lru_cache(maxsize=16)
def interior(count: int) -> tuple[tuple[float, float, float], ...]:
    """Fixed-order points inside the sphere; any prefix is evenly spread (Kronecker sequence)."""
    points = []
    for index in range(count):
        y = 1 - 2 * ((0.5 + index * 0.6180339887) % 1)
        ring = math.sqrt(1 - y * y)
        angle = math.tau * ((index * 0.7548776662) % 1)
        depth = 0.9 * ((index * 0.5698402910) % 1) ** (1 / 3)
        points.append((depth * ring * math.cos(angle), depth * y, depth * ring * math.sin(angle)))
    return tuple(points)


def render_particles(
    *,
    now: float,
    rows: int = 7,
    state: str = "idle",
    muted: bool = False,
    input_level: float = 0.0,
    output_level: float = 0.0,
    context: float = 0.0,
) -> Text:
    width = rows * 2 + 5
    pixel_width, pixel_height = width * 2, rows * 4
    quiet = state in {"closed", "error"} or (muted and state != "speaking")
    thinking = state in {"thinking", "connecting", "initializing"}
    level = output_level if state == "speaking" else input_level if state == "listening" else 0.0
    level = max(0.0, min(1.0, level)) if not quiet else 0.0
    clock = 0.0 if quiet else now
    angle = clock * (0.72 if thinking else 0.22)
    cos_a, sin_a = math.cos(angle), math.sin(angle)
    tilt = 0.45 + (0.15 * math.sin(clock * 0.8) if thinking else 0.0)
    cos_t, sin_t = math.cos(tilt), math.sin(tilt)
    breath = 0.0 if quiet else 0.025 * math.sin(clock * math.tau / 4.2)
    scale = 1 + breath + 0.16 * level
    radius = rows * 1.43
    masks = [[0] * width for _ in range(rows)]
    shades = [[0] * width for _ in range(rows)]
    # A live session waits in "listening", so repose includes a silent microphone.
    dune_strength = (
        max(0.0, 1.0 - level * 1.8) if not quiet and state in {"idle", "listening"} else 0.0
    )

    count = max(60, min(810, rows * rows * 5 // 2))
    # Context only adds dimmer inner points; the shell below is untouched.
    inner = round(max(0.0, min(1.0, context)) * count // 2)
    cloud = [(p, 1.0) for p in surface(count)] + [(p, 0.55) for p in interior(inner)]
    for index, ((x, y, z), dim) in enumerate(cloud):
        # Spatial phase makes neighboring particles form coherent traveling dunes,
        # rather than each point jittering independently. Taper toward the poles.
        dune = (
            dune_strength
            * (0.35 + 0.65 * (1 - y * y))
            * (
                0.085 * math.sin(7 * y + 2 * x - clock * 0.85)
                + 0.030 * math.sin(4 * x - 2 * z + clock * 0.55)
            )
        )
        x, y, z = x * (1 + dune), y * (1 + dune), z * (1 + dune)
        x, z = x * cos_a + z * sin_a, z * cos_a - x * sin_a
        y, z = y * cos_t - z * sin_t, y * sin_t + z * cos_t
        ripple = 1 + 0.045 * level * math.sin(index * 0.7 - clock * 5)
        # A slight perspective and depth brightness suggest a sphere, not a disk.
        perspective = 1 + z * 0.08
        px = round((pixel_width - 1) / 2 + x * radius * 1.20 * scale * ripple * perspective)
        py = round((pixel_height - 1) / 2 + y * radius * scale * ripple * perspective)
        if not (0 <= px < pixel_width and 0 <= py < pixel_height):
            continue
        column, row = px // 2, py // 4
        masks[row][column] |= DOTS[py % 4][px % 2]
        gray = min(255, round((95 + 160 * (z + 1) / 2) * dim * (0.4 if quiet else 1.0)))
        shades[row][column] = max(shades[row][column], gray)

    result = Text()
    for row in range(rows):
        for column in range(width):
            mask = masks[row][column]
            if mask:
                gray = shades[row][column]
                result.append(
                    chr(0x2800 + mask), style=Style(color=Color.from_rgb(gray, gray, gray))
                )
            else:
                result.append(" ")
        if row < rows - 1:
            result.append("\n")
    return result
