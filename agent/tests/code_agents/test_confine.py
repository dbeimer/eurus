"""The task session's write protection, with a real `/bin/sh` under `sandbox-exec`."""

import shlex
import subprocess

import pytest

from eurus.code_agents.host import confine

pytestmark = pytest.mark.skipif(not confine.available(), reason="needs macOS sandbox-exec")


@pytest.fixture
def tree(tmp_path):
    root = tmp_path / 'con espacios y "comillas"'
    project, worktrees = root / "proyecto", root / "worktrees"
    task = project / "memory" / "tareas" / "t1"
    for d in (project, worktrees / "w", task):
        d.mkdir(parents=True)
    (task / "estado.json").write_text("{}")
    return project, worktrees, task


def sh(tree, script: str) -> bool:
    project, worktrees, task = tree
    profile = confine.wrap(
        {"command": "/bin/sh", "args": ["-c"]}, [str(project), str(worktrees)], [str(task)]
    )
    return subprocess.run([profile["command"], *profile["args"], script]).returncode == 0


def q(path) -> str:
    return shlex.quote(str(path))


def test_only_the_task_folder_is_writable(tree):
    project, worktrees, task = tree
    assert sh(tree, f"echo plan > {q(task / 'plan.md')}")
    assert not sh(tree, f"echo x > {q(project / 'a.py')}")
    assert not sh(tree, f"echo x > {q(worktrees / 'w' / 'a.py')}")
    assert not (project / "a.py").exists()


def test_state_file_and_folders_stay_put(tree):
    project, _, task = tree
    outside = project.parent / "fuera"
    assert not sh(tree, f"echo x > {q(task / 'estado.json')}")
    assert not sh(tree, f"mv {q(task)} {q(outside)}")
    assert not sh(tree, f"mv {q(task.parent)} {q(outside)}")
    assert (task / "estado.json").read_text() == "{}"


def test_a_folder_outside_the_project_cannot_be_moved_away(tmp_path):
    project, task = tmp_path / "p", tmp_path / "fichas" / "x" / "tareas" / "t"
    project.mkdir()
    task.mkdir(parents=True)
    move = f"mv {q(tmp_path / 'fichas')} {q(tmp_path / 'z')}"
    assert not sh((project, tmp_path / "w", task), move)


def test_host_writes_follow_the_same_rules(tree):
    project, _, task = tree
    deny, allow = [str(project)], [str(task)]
    assert confine.writable(str(task / "plan.md"), deny, allow) is True
    assert confine.writable(str(task / "estado.json"), deny, allow) is False
    assert confine.writable(str(project / "a.py"), deny, allow) is False
    assert confine.writable(str(task / ".." / ".." / ".." / "a.py"), deny, allow) is False
    assert confine.writable(str(project.parent / "otra" / "a.py"), deny, allow) is None


def test_no_sandbox_no_session(monkeypatch):
    monkeypatch.setattr(confine, "available", lambda: False)
    with pytest.raises(confine.ConfineError, match="task_confine_unavailable"):
        confine.wrap({"command": "x"}, [], [])
