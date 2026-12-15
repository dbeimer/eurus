import json
from types import SimpleNamespace

import pytest

from eurus.adapters.livekit.reading_pdf import PdfSource
from eurus.tools.reading_tool import ReadingError, sentences

PAGES = {
    1: "Primera página. La implemen- tación sigue en la",
    2: "",  # image-only page
    3: "página tres. Fin del documento.",
}


class Viewer:
    """Fake client: answers readContentText and records updateContent."""

    def __init__(self, pages=PAGES, visible=1, open_=True):
        self.pages, self.visible, self.open, self.calls = pages, visible, open_, []
        self.local_participant = SimpleNamespace(perform_rpc=self.rpc)

    async def rpc(self, *, destination_identity, method, payload, response_timeout):
        data = json.loads(payload)
        self.calls.append((method, data))
        if method == "updateContent":
            return json.dumps({"ok": True, "success": True})
        if not self.open:
            return json.dumps({"ok": False, "code": "not_open"})
        page = data.get("page") or self.visible
        base = {"windowId": "w1", "page": page, "pageCount": len(self.pages)}
        if not self.pages[page]:
            return json.dumps({"ok": False, "code": "no_text", **base})
        return json.dumps({"ok": True, "text": self.pages[page], **base})


@pytest.mark.asyncio
async def test_pages_load_in_order_and_a_sentence_across_pages_is_read_once():
    viewer = Viewer()
    source = await PdfSource.open(viewer, "desktop", "/docs/informe.pdf")
    assert (source.name, source.size, source.done) == ("informe.pdf", "3 pages", False)
    while not source.done:
        await source.more()
    asked = [data.get("page") for method, data in viewer.calls if method == "readContentText"]
    assert asked == [None, 2, 3]  # visible page first, then onwards; page 2 has no text
    spoken = [source.spoken(s).strip() for _, s in sentences(source.text)]
    assert spoken == [
        "Primera página.",
        "La implementación sigue en la\npágina tres.",
        "Fin del documento.",
    ]
    assert source.percent(0) == 0 and source.percent(len(source.text) - 1) == 67


@pytest.mark.asyncio
async def test_follow_highlights_the_part_on_the_page_where_the_sentence_starts():
    viewer = Viewer()
    source = await PdfSource.open(viewer, "desktop", "/docs/informe.pdf", page=1)
    while not source.done:
        await source.more()
    for offset, sentence in sentences(source.text):
        await source.follow(offset, sentence)
    marks = [data for method, data in viewer.calls if method == "updateContent"]
    assert marks == [
        {"windowId": "w1", "page": 1, "highlight": "Primera página."},
        # Raw viewer text (hyphen kept) and only the part on page 1.
        {"windowId": "w1", "page": 1, "highlight": "La implemen- tación sigue en la"},
        {"windowId": "w1", "page": 3, "highlight": "Fin del documento."},
    ]


@pytest.mark.asyncio
async def test_open_rejections_are_legible():
    with pytest.raises(ReadingError, match="not open in the viewer"):
        await PdfSource.open(Viewer(open_=False), "desktop", "/docs/informe.pdf")
    with pytest.raises(ReadingError, match="page 2 has no readable text"):
        await PdfSource.open(Viewer(visible=2), "desktop", "/docs/informe.pdf")

    class Gone:
        local_participant = SimpleNamespace(perform_rpc=None)

    with pytest.raises(ReadingError, match="did not answer"):
        await PdfSource.open(Gone(), "desktop", "/docs/informe.pdf")


@pytest.mark.asyncio
async def test_viewer_closed_mid_reading_raises_for_the_reader_to_report():
    viewer = Viewer()
    source = await PdfSource.open(viewer, "desktop", "/docs/informe.pdf")
    viewer.open = False
    with pytest.raises(ReadingError, match="stopped giving text"):
        await source.more()
