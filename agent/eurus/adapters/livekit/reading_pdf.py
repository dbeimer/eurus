"""Reading source for a PDF open in the client viewer: page text by RPC, highlight to follow.

`readContentText` is an internal RPC, absent from the capability manifest, so the model cannot
call it as a tool: the page text goes from the viewer straight to the reader.
"""

import json
import re
from pathlib import Path

from eurus.tools.reading_tool import ReadingError, Source

RPC_TIMEOUT = 20
_HYPHEN = re.compile(r"(?<=\w)-\s+(?=[a-záéíóúüñ])")  # a word split at a line end


class PdfSource(Source):
    def __init__(self, room, identity: str, path: str):
        super().__init__(Path(path).name, "")
        self.room, self.identity, self.path = room, identity, path
        self.done = False
        self.window = None
        self.page_count = 0
        self.next_page = None
        self.pages: list[tuple[int, int, int]] = []  # (start offset, end offset, page number)

    @classmethod
    async def open(cls, room, identity: str, path: str, page: int | None = None):
        """Load the first page: the visible one, or `page`. Raises a ReadingError to say aloud."""
        source = cls(room, identity, path)
        result = await source._page(page)
        code = result.get("code")
        if code == "not_open":
            raise ReadingError(
                "the PDF is not open in the viewer: open it with client_content_show first"
            )
        if code == "page_out_of_range":
            raise ReadingError(f"page out of range: the PDF has {result.get('pageCount')} pages")
        if code == "no_text":
            raise ReadingError(
                f"page {result.get('page')} has no readable text (a scanned page cannot be "
                "read aloud)"
            )
        if not result.get("ok"):
            raise ReadingError(f"the viewer could not give the page text ({code})")
        source.window, source.page_count = result["windowId"], result["pageCount"]
        source._add(result)
        return source

    async def _rpc(self, method: str, payload: dict) -> dict:
        try:
            raw = await self.room.local_participant.perform_rpc(
                destination_identity=self.identity,
                method=method,
                payload=json.dumps(payload, ensure_ascii=False),
                response_timeout=RPC_TIMEOUT,
            )
        except Exception as exc:
            raise ReadingError(f"the viewer did not answer ({type(exc).__name__})") from None
        return json.loads(raw)

    async def _page(self, page: int | None) -> dict:
        payload = {"path": self.path, **({"page": page} if page else {})}
        return await self._rpc("readContentText", payload)

    def _add(self, result: dict) -> None:
        start = len(self.text) + 1 if self.text else 0
        # A page break is not a sentence break: a sentence that crosses pages is read whole.
        self.text += ("\n" if self.text else "") + result["text"]
        self.pages.append((start, len(self.text), result["page"]))
        self.next_page = result["page"] + 1
        self.done = self.next_page > self.page_count

    async def more(self) -> None:
        result = await self._page(self.next_page)
        if result.get("ok"):
            self._add(result)
        elif result.get("code") == "no_text":  # an image-only page is skipped
            self.next_page += 1
            self.done = self.next_page > self.page_count
        else:
            raise ReadingError(f"the viewer stopped giving text ({result.get('code')})")

    @property
    def size(self) -> str:
        return f"{self.page_count} pages"

    def _at(self, offset: int) -> tuple[int, int, int]:
        return next((p for p in reversed(self.pages) if p[0] <= offset), self.pages[0])

    def percent(self, offset: int) -> int:
        return round(100 * (self._at(offset)[2] - 1) / max(1, self.page_count))

    def spoken(self, sentence: str) -> str:
        return _HYPHEN.sub("", sentence)

    async def follow(self, offset: int, sentence: str) -> None:
        """Mark what is being read. A sentence that crosses pages is marked where it starts."""
        _, end, page = self._at(offset)
        quote = self.text[offset : min(offset + len(sentence), end)].strip()
        if quote:
            await self._rpc(
                "updateContent", {"windowId": self.window, "page": page, "highlight": quote}
            )
