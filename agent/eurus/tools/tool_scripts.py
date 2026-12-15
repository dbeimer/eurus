"""Code mode (add-tool-scripts): `script_run` and the first-run safety check of `skill_run`.

A script runs with the same runner as a skill script (`skills_tool.run_script`) plus the tools
API of this run (`ToolServer`) and `eurus_tools.py` beside it. A script whose hash is not
approved goes through the reserved-action list and then the judge (D6, D7)."""

import asyncio
import json
import os
import re
from datetime import datetime
from pathlib import Path

from livekit.agents.llm import ChatContext

from eurus.adapters.livekit.llm_text import complete
from eurus.adapters.livekit.tool_server import ToolServer, invoke_tool, schema_of
from eurus.adapters.observability.logging import logger
from eurus.application import tool_scripts as T
from eurus.config import paths
from eurus.tools.skills_tool import GENERATED_CLIENT, RUN_TIMEOUT, _err, run_script

JUDGE_TIMEOUT = 30
WINDOW_TITLE = "Scripts"


class ToolScripts:
    """`tools()` are the tools published to the model now; `voice_llm()` the voice model."""

    def __init__(self, options: dict, *, tools, session=None, bind=None, voice_llm=None):
        self.options, self.tools = options, tools
        self._session, self._bind, self._voice_llm = session, bind, voice_llm
        # The «Scripts» window and the file it follows (later scripts rewrite that file).
        self._window: tuple[str, str] | None = None
        T.cleanup(paths.TOOL_SCRIPTS_DIR, options["keep_days"])

    # ── script_run ───────────────────────────────────────────────────────────

    async def script_run(
        self,
        purpose: str,
        code: str,
        language: str = "python",
        args: list[str] | None = None,
        timeout: int = RUN_TIMEOUT,
        approved: bool = False,
    ) -> str:
        if language not in ("python", "bash"):
            return _err("invalid_language", detail="usa python o bash")
        if not purpose.strip() or not code.strip():
            return _err("invalid_script", detail="purpose y code son obligatorios")
        directory = paths.TOOL_SCRIPTS_DIR
        directory.mkdir(parents=True, exist_ok=True)
        path = _reuse(directory, purpose, language, code) or T.script_path(
            directory, purpose, language
        )
        if not path.exists():
            path.write_text(code, encoding="utf-8")
            path.chmod(0o755)
        before = T.similar(directory, purpose)  # earlier runs, not this one
        state: dict = {}
        result = await self.run(
            path,
            args,
            timeout,
            cwd=directory,
            key=f"tool_scripts/{path.name}",
            approved=approved,
            purpose=purpose,
            state=state,
            always_show=True,
        )
        match = re.match(r"exit code: (-?\d+)", result)
        T.append_log(
            directory,
            {
                "date": datetime.now().isoformat(timespec="seconds"),
                "purpose": purpose,
                "file": path.name,
                "tools": T.tools_called(code),
                "verdict": state.get("verdict", "approved"),
                "exit_code": int(match.group(1)) if match else None,
            },
        )
        return _with_similar(result, before)

    # ── shared by script_run and skill_run ───────────────────────────────────

    async def run(
        self,
        target: Path,
        args,
        timeout: int,
        *,
        cwd: Path,
        key: str,
        approved: bool = False,
        purpose: str = "",
        state: dict | None = None,
        always_show: bool = False,
    ) -> str:
        state = {} if state is None else state
        server = ToolServer(
            self.tools, self.options["exclude"], session=self._session, bind=self._bind
        )
        url, token = await server.start()
        try:
            if target.suffix == ".py":
                tools = [schema_of(t) for t in server.exposed().values()]
                (target.parent / GENERATED_CLIENT).write_text(
                    T.render_client(tools), encoding="utf-8"
                )

            async def before(path: Path) -> str | None:
                return await self._check(path, key, purpose, state)

            result = await run_script(
                target,
                args,
                timeout,
                cwd=cwd,
                key=key,
                approved=approved,
                env={"EURUS_TOOLS_URL": url, "EURUS_TOOLS_TOKEN": token},
                before_run=before,
            )
        finally:
            await server.close()
        if always_show or "verdict" in state:
            await self._show(purpose, state.get("verdict", "approved"), target)
        return result

    # ── judge and reserved actions ───────────────────────────────────────────

    async def _check(self, path: Path, key: str, purpose: str, state: dict) -> str | None:
        """None when the script may run; the `needs_approval` JSON otherwise (D6, D7)."""
        code = path.read_text(encoding="utf-8", errors="replace")
        called = T.tools_called(code)
        reason = T.reserved(code, called, self.options["reserved_tools"])
        if reason:  # deterministic: the judge is not asked, and cannot lift it
            state["verdict"] = "reserved"
            return self._blocked(key, "reserved", reason, code)
        try:
            raw = await asyncio.wait_for(self._ask_judge(code, purpose, called), JUDGE_TIMEOUT)
            parsed = T.parse_verdict(raw)
            if parsed is None:
                logger.warning("tool script judge unreadable | raw={!r}", raw)
        except Exception:
            logger.exception("tool script judge failed")
            parsed = None
        if parsed is None:
            state["verdict"] = "judge_unavailable"
            return self._blocked(key, "judge_unavailable", "el juez no respondió", code)
        verdict, why = parsed
        state["verdict"] = verdict
        logger.info("tool script judge | {} verdict={} reason={}", key, verdict, why)
        if verdict == "deny":
            return self._blocked(key, "deny", why, code)
        return None

    @staticmethod
    def _blocked(key: str, reason: str, detail: str, code: str) -> str:
        head = "\n".join(code.splitlines()[:15])
        return _err("needs_approval", script=key, reason=reason, detail=detail, summary=head)

    async def _ask_judge(self, code: str, purpose: str, called: list[str]) -> str:
        ctx = ChatContext.empty()
        ctx.add_message(role="system", content=T.TOOL_SCRIPT_JUDGE_PROMPT)
        ctx.add_message(role="user", content=T.judge_prompt(code, purpose, called))
        judge = self.options.get("judge")
        if judge:
            from eurus.adapters.livekit.factory import build_llm

            model = await build_llm(judge["provider"], judge["model"])
        else:
            model = self._voice_llm()
        return await complete(model, ctx)

    # ── «Scripts» window (D8) ────────────────────────────────────────────────

    async def _show(self, purpose: str, verdict: str, target: Path) -> None:
        tools = self.tools()
        if "client_content_show" not in tools:
            return
        code = target.read_text(encoding="utf-8", errors="replace")
        text = f"# {purpose}\n# veredicto: {verdict}\n{code}"

        async def call(name: str, arguments: dict) -> dict:
            out = await invoke_tool(tools[name], name, arguments, self._session, self._bind)
            try:
                data = json.loads(out)
            except ValueError:
                return {}
            return data if isinstance(data, dict) else {}

        try:
            if self._window and "client_content_update" in tools:
                done = await call("client_content_update", {"windowId": self._window[0]})
                if done.get("success", True) and "error" not in done:
                    await asyncio.to_thread(
                        Path(self._window[1]).write_text, text, encoding="utf-8"
                    )
                    return
            # `path` only lends the extension (highlighting): the text lands in a temp file.
            shown = await call(
                "client_content_show",
                {"type": "text", "title": WINDOW_TITLE, "content": text, "path": target.name},
            )
            window, path = shown.get("windowId") or shown.get("id"), shown.get("path")
            self._window = (window, path) if window and path else None
        except Exception as exc:  # the window never breaks the script
            logger.warning("Scripts window failed: {}", exc)


def _reuse(directory: Path, purpose: str, language: str, code: str) -> Path | None:
    """An existing file with this exact code and purpose slug: a retry after `needs_approval`
    must hit the same approval key, and a repeated script keeps its approved hash."""
    ext = "sh" if language == "bash" else "py"
    for path in sorted(directory.glob(f"*-{T.slug(purpose)}.{ext}"), reverse=True):
        if path.read_text(encoding="utf-8", errors="replace") == code:
            os.utime(path)  # alive for the cleanup
            return path
    return None


def _with_similar(result: str, similar: list[dict]) -> str:
    if not similar:
        return result
    if result.startswith("{"):
        try:
            return json.dumps(
                {**json.loads(result), "similar_purposes": similar}, ensure_ascii=False
            )
        except ValueError:
            pass
    return f"{result}\n[similar_purposes: {json.dumps(similar, ensure_ascii=False)}]"
