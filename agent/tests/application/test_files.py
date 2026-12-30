from eurus.application.files import locked, write_atomic


def test_a_write_replaces_the_file_whole_and_keeps_its_line_endings(tmp_path):
    path = tmp_path / "nueva/estado.json"
    write_atomic(path, "uno\r\n")
    write_atomic(path, "dos\r\n")
    assert path.read_bytes() == b"dos\r\n"
    assert [p.name for p in path.parent.iterdir()] == ["estado.json"]


def test_the_lock_creates_its_folder(tmp_path):
    with locked(tmp_path / "nueva/.lock"):
        assert (tmp_path / "nueva/.lock").exists()
