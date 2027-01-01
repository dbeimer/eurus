import pytest

from eurus.application.doing import doing


@pytest.mark.parametrize(
    ("kind", "title", "path", "phrase"),
    [
        ("read", "Read /a/EuWindow.tsx", "/a/EuWindow.tsx", "Leyendo EuWindow.tsx"),
        ("read", "Read", "", "Leyendo"),
        ("edit", "Edit", "/a/b.py", "Editando b.py"),
        ("delete", "", "/a/b.py", "Borrando b.py"),
        ("move", "", "/a/dir/", "Moviendo dir"),
        ("search", "grep secreto", "/a", "Buscando"),
        ("execute", "rm -rf /tmp/x", "", "Ejecutando un comando"),
        ("fetch", "https://x.y", "", "Consultando la web"),
        ("think", "", "", "Organizando el trabajo"),
        ("other", "mcp__eurus-llm__acp_load_session", "", "Usando acp load session"),
        ("other", "github: list_issues", "", "Usando list issues"),
        ("other", "terminal", "", "Usando terminal"),
        ("other", "Do something long", "", "Usando una herramienta"),
        ("", "", "", "Usando una herramienta"),
    ],
)
def test_doing(kind, title, path, phrase):
    assert doing(kind, title, path) == phrase
