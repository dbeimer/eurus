"""Local image loading for `look_at_screen(path=...)`.

Pure functions: no configuration is read here, the caller passes `files_options`.
"""

import base64
import io
from dataclasses import dataclass
from pathlib import Path

from PIL import Image, UnidentifiedImageError

IMAGE_FORMATS = {"PNG", "JPEG", "WEBP", "GIF"}


class FileError(ValueError):
    """A path that cannot be looked at; the message is safe to read back to the user."""


@dataclass(frozen=True)
class LoadedImage:
    name: str
    data_url: str
    width: int
    height: int
    resized: bool


def _require_under_roots(target: Path, roots: list[str]) -> None:
    if not any(target.is_relative_to(Path(root).expanduser().resolve()) for root in roots):
        raise FileError("path is outside the allowed folders")


def resolve_allowed(path: str, roots: list[str]) -> Path:
    """Resolve symlinks and require a regular file under an allowed root, before opening it."""
    target = Path(path).expanduser().resolve()
    _require_under_roots(target, roots)
    if not target.is_file():
        raise FileError("path is not a file")
    return target


def resolve_allowed_new(path: str, roots: list[str]) -> Path:
    """Like `resolve_allowed` for a file to create: it may not exist, its folder must."""
    target = Path(path).expanduser().resolve()
    _require_under_roots(target, roots)
    if target.is_dir():
        raise FileError("destination is a folder")
    if not target.parent.is_dir():
        raise FileError("destination folder does not exist")
    return target


def load_image(path: str, opts: dict) -> LoadedImage:
    """Validate an image under the allowed roots and return it as a downscaled data URL."""
    target = resolve_allowed(path, opts["roots"])
    if target.stat().st_size > opts["max_file_mb"] * 1024 * 1024:
        raise FileError(f"file is larger than {opts['max_file_mb']} MB")
    return encode_image(target, target.name, opts["max_image_side"])


def encode_image(source: Path | bytes, name: str, side: int) -> LoadedImage:
    """An image file or its bytes as a data URL, downscaled to `side`; FileError if invalid."""
    if isinstance(source, bytes):
        source = io.BytesIO(source)
    try:
        with Image.open(source) as probe:
            probe.verify()
        if isinstance(source, io.BytesIO):
            source.seek(0)
        with Image.open(source) as image:
            if image.format not in IMAGE_FORMATS:
                raise FileError("not a supported image (PNG, JPEG, WebP or GIF)")
            image.load()
            width, height = image.size
            resized = max(width, height) > side
            if resized:
                image.thumbnail((side, side))
            has_alpha = "A" in image.getbands() or "transparency" in image.info
            fmt, mime = ("PNG", "image/png") if has_alpha else ("JPEG", "image/jpeg")
            image = image.convert("RGBA" if has_alpha else "RGB")
            buffer = io.BytesIO()
            image.save(buffer, fmt)
    except FileError:
        raise
    except Image.DecompressionBombError:
        raise FileError("image has too many pixels") from None
    except (UnidentifiedImageError, OSError, SyntaxError, ValueError):
        raise FileError("not a valid image") from None
    data = base64.b64encode(buffer.getvalue()).decode()
    return LoadedImage(name, f"data:{mime};base64,{data}", width, height, resized)
