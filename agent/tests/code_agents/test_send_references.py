"""`acp_send` hands files on as references (`resource_link`), never their content."""

import asyncio

from eurus.code_agents import ops


class Core:
    def __init__(self):
        self.calls = []

    async def call(self, op, **args):
        self.calls.append((op, args))
        return {"session": "s", "turnId": args.get("turnId")}


def test_attachments_and_files_go_as_resource_links(tmp_path):
    ops.remember_attachments([{"name": "a.pdf", "path": "/x/a b.pdf"}, {"name": "pasted.png"}])
    core = Core()
    p = {"message": "mira", "attachments": True, "files": ["/x/a b.pdf", "/y/src/"]}
    asyncio.run(ops._call(core, "sendToAcp", p))
    content = core.calls[0][1]["content"]
    assert content[0] == {"type": "text", "text": "mira"}
    assert content[1:] == [  # without a path (pasted, not kept): left out; the same file once
        {"type": "resource_link", "uri": "file:///x/a%20b.pdf", "name": "a.pdf"},
        {"type": "resource_link", "uri": "file:///y/src", "name": "src"},
    ]


def test_plain_text_without_references():
    ops.remember_attachments([{"name": "a.pdf", "path": "/x/a.pdf"}])
    core = Core()
    asyncio.run(ops._call(core, "sendToAcp", {"message": "hola"}))
    assert core.calls[0][1]["content"] == "hola"
