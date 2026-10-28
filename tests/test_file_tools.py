import pytest

from app.tools import file_tools


@pytest.fixture(autouse=True)
def isolated_workspace(tmp_path, monkeypatch):
    monkeypatch.setattr(file_tools, "WORKSPACE", tmp_path.resolve())


def test_write_read_list_roundtrip(tmp_path):
    file_tools.write_file("demo", "src/main.py", "print('hi')")
    file_tools.write_file("demo", "tests/test_main.py", "def test_ok():\n    assert True")

    assert file_tools.read_file("demo", "src/main.py") == "print('hi')"
    assert file_tools.list_files("demo") == ["src/main.py", "tests/test_main.py"]


def test_read_missing_file_returns_empty():
    assert file_tools.read_file("demo", "nope.py") == ""


def test_path_traversal_blocked():
    with pytest.raises(ValueError):
        file_tools.write_file("demo", "../../evil.py", "x")
    with pytest.raises(ValueError):
        file_tools.write_file("demo", "/etc/passwd", "x")


def test_project_name_sanitized(tmp_path):
    root = file_tools.get_project_root("../etc/passwd")
    assert root.resolve().is_relative_to(tmp_path.resolve())


def test_get_all_files_content_caps_size():
    file_tools.write_file("demo", "big.py", "x" * 10000)
    file_tools.write_file("demo", "other.py", "y" * 10000)
    out = file_tools.get_all_files_content("demo", max_chars=5000)
    assert len(out) <= 5000 + 3100
    assert "--- FILE: big.py ---" in out


def test_binary_files_are_skipped(tmp_path):
    file_tools.write_file("demo", "src/app.py", "print(1)")
    root = tmp_path / "demo"
    root.mkdir(exist_ok=True)
    (root / "data.db").write_bytes(bytes(range(256)) * 8)
    out = file_tools.get_all_files_content("demo")
    assert "--- FILE: src/app.py ---" in out
    assert "data.db" not in out


def test_read_file_tolerates_invalid_utf8(tmp_path):
    file_tools.write_file("demo", "notes.txt", "ok")
    root = tmp_path / "demo"
    root.mkdir(exist_ok=True)
    (root / "weird.txt").write_bytes(b"valid \xaa\xab text")
    assert "valid" in file_tools.read_file("demo", "weird.txt")


def test_list_files_skips_cache_dirs(tmp_path):
    file_tools.write_file("demo", "tests/test_x.py", "x")
    pyc = tmp_path / "demo" / "tests" / "__pycache__"
    pyc.mkdir(parents=True)
    (pyc / "test_x.pyc").write_bytes(b"\x00abc")
    assert file_tools.list_files("demo") == ["tests/test_x.py"]


def test_sibling_prefix_traversal_blocked():
    # "/ws/demo-evil" must not pass a naive "/ws/demo" prefix check
    with pytest.raises(ValueError):
        file_tools.write_file("demo", "../demo-evil/x.py", "x")


def test_read_only_lookup_does_not_create_project(tmp_path):
    assert not (tmp_path / "ghost").exists()
    assert file_tools.list_files("ghost") == []
    file_tools.get_project_root("ghost", create=False)
    assert not (tmp_path / "ghost").exists()
