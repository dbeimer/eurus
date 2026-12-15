import importlib.util

from eurus.application import tool_scripts as T


def test_render_client_is_importable_and_skips_unusable_names(tmp_path):
    source = T.render_client(
        [
            {"name": "web_search", "description": 'Busca "algo"\nen la web'},
            {"name": "class", "description": ""},
            {"name": "mcp-fs.read", "description": "lee"},
            {"name": "list", "description": "choca"},
        ]
    )
    path = tmp_path / "eurus_tools.py"
    path.write_text(source)
    spec = importlib.util.spec_from_file_location("eurus_tools", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    assert module.web_search.__doc__ == 'Busca "algo"\nen la web'
    assert hasattr(module, "mcp_fs_read") and not hasattr(module, "class")
    assert [t["name"] for t in module.list()] == ["web_search", "class", "mcp-fs.read", "list"]


def test_parse_verdict():
    assert T.parse_verdict('{"verdict": "allow", "reason": "ok"}') == ("allow", "ok")
    assert T.parse_verdict('texto {"verdict": "deny", "reason": "x"} fin') == ("deny", "x")
    assert T.parse_verdict('{"verdict": "quizás"}') is None
    assert T.parse_verdict("nada") is None


def test_tools_called_and_reserved():
    code = "import eurus_tools\neurus_tools.web_search(q=1)\nurl = base + '/tools/send_mail'"
    assert T.tools_called(code) == ["send_mail", "web_search"]
    assert T.reserved(code, ["send_mail"], ["*send*"]) == "llama a la tool send_mail"
    assert T.reserved("rm -rf ~/x", [], []) == "usa rm -r/-f"
    assert T.reserved("rm -rf storage/tool_scripts/tmp", [], []) is None
    assert T.reserved("git push", [], []) == "usa git push"
    assert T.reserved("print(1)", ["web_search"], ["*send*"]) is None


def test_slug_and_similar(tmp_path):
    assert T.slug("Comparar precios, ¡rápido!") == "comparar-precios-rapido"
    assert T.slug("???") == "script"
    for purpose in ("buscar precio zapatillas tiendas", "buscar precio zapatillas en tres tiendas"):
        T.append_log(tmp_path, {"purpose": purpose, "date": "d"})
    T.append_log(tmp_path, {"purpose": "resumir correos", "date": "d"})
    found = T.similar(tmp_path, "precio de zapatillas en tiendas")
    assert [f["purpose"] for f in found] == [
        "buscar precio zapatillas tiendas",
        "buscar precio zapatillas en tres tiendas",
    ]
    assert T.similar(tmp_path, "reunión semanal") == []
