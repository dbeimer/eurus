import base64
import io

import pytest
from PIL import Image

from eurus.tools.files_tool import FileError, encode_image, load_image, resolve_allowed

OPTS = {"max_file_mb": 20, "max_image_side": 100}


def _opts(root, **extra):
    return {"roots": [str(root)], **OPTS, **extra}


def _save(path, fmt, size=(40, 20), mode="RGB"):
    Image.new(mode, size, "red").save(path, fmt)
    return path


def test_resolve_allowed_accepts_file_under_root(tmp_path):
    file = _save(tmp_path / "a.png", "PNG")
    assert resolve_allowed(str(file), [str(tmp_path)]) == file.resolve()


def test_resolve_allowed_rejects_unsafe_paths_without_opening(tmp_path, monkeypatch):
    outside = tmp_path / "outside"
    root = tmp_path / "root"
    outside.mkdir()
    root.mkdir()
    secret = _save(outside / "s.png", "PNG")
    (root / "link.png").symlink_to(secret)
    (root / "dir").mkdir()
    monkeypatch.setattr("builtins.open", lambda *a, **k: pytest.fail("opened a file"))
    for bad in (secret, root / "link.png", root / "dir", root / "missing.png"):
        with pytest.raises(FileError):
            resolve_allowed(str(bad), [str(root)])


def test_load_image_png_and_webp(tmp_path):
    for name, fmt in (("a.png", "PNG"), ("b.webp", "WEBP")):
        got = load_image(str(_save(tmp_path / name, fmt)), _opts(tmp_path))
        assert (got.name, got.width, got.height, got.resized) == (name, 40, 20, False)
        assert got.data_url.startswith("data:image/jpeg;base64,")


def test_load_image_keeps_alpha_as_png(tmp_path):
    got = load_image(str(_save(tmp_path / "a.png", "PNG", mode="RGBA")), _opts(tmp_path))
    assert got.data_url.startswith("data:image/png;base64,")


def test_load_image_downsizes_and_reports_original_size(tmp_path):
    got = load_image(str(_save(tmp_path / "big.png", "PNG", size=(400, 200))), _opts(tmp_path))
    assert (got.width, got.height, got.resized) == (400, 200, True)
    raw = base64.b64decode(got.data_url.split(",", 1)[1])
    assert Image.open(io.BytesIO(raw)).size == (100, 50)


def test_load_image_rejects_non_images(tmp_path):
    fake = tmp_path / "fake.png"
    fake.write_text("not an image")
    pdf = tmp_path / "doc.pdf"
    pdf.write_bytes(b"%PDF-1.4\n%%EOF\n")
    for bad in (fake, pdf):
        with pytest.raises(FileError, match="image"):
            load_image(str(bad), _opts(tmp_path))


def test_load_image_rejects_oversized_file_and_unsupported_format(tmp_path):
    png = _save(tmp_path / "a.png", "PNG")
    with pytest.raises(FileError, match="larger"):
        load_image(str(png), _opts(tmp_path, max_file_mb=0.00001))
    bmp = _save(tmp_path / "a.bmp", "BMP")
    with pytest.raises(FileError, match="supported"):
        load_image(str(bmp), _opts(tmp_path))


def test_load_image_reports_decompression_bomb(tmp_path, monkeypatch):
    png = _save(tmp_path / "a.png", "PNG", size=(50, 50))
    monkeypatch.setattr(Image, "MAX_IMAGE_PIXELS", 10)
    with pytest.raises(FileError, match="pixels"):
        load_image(str(png), _opts(tmp_path))


def test_encode_image_from_dropped_bytes():
    buffer = io.BytesIO()
    Image.new("RGB", (400, 200), "red").save(buffer, "PNG")
    got = encode_image(buffer.getvalue(), "captura.png", 100)
    assert (got.name, got.width, got.height, got.resized) == ("captura.png", 400, 200, True)
    raw = base64.b64decode(got.data_url.split(",", 1)[1])
    assert Image.open(io.BytesIO(raw)).size == (100, 50)
    with pytest.raises(FileError):
        encode_image(b"not an image", "x.png", 100)
