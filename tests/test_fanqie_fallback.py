import asyncio

import httpx

from infra.platforms.fanqie.api import FanqieAdapter
from infra.platforms.novels import Novels


class FakeClient:
    def __init__(self, response: httpx.Response) -> None:
        self.response = response
        self.calls = 0

    async def get(self, url: str, **kwargs) -> httpx.Response:
        self.calls += 1
        return self.response


def _response(status: int, text: str = "") -> httpx.Response:
    request = httpx.Request("GET", "https://fanqienovel.com/page/1")
    return httpx.Response(status, text=text, request=request)


def test_book_404_uses_search_fallback_and_caches():
    client = FakeClient(_response(404))
    adapter = FanqieAdapter(client=client)
    adapter._remember_search(
        "1",
        {
            "title": "<em>凡人修仙传</em>",
            "author": "忘语",
            "abstract": "简介",
            "thumb_url": "//example-tt.bytecdn.cn/cover.jpg",
            "word_number": 3200000,
        },
    )

    first = asyncio.run(adapter.book("1"))
    second = asyncio.run(adapter.book("1"))

    assert first["book_name"] == "凡人修仙传"
    assert first["author"] == "忘语"
    assert first["intro"] == "简介"
    assert first["word_count"] == 3200000
    assert first["detail_available"] is False
    assert first["detail_source"] == "search"
    assert first["detail_error"] == "pc_page_not_found"
    assert first["cover"] == "https://example-novel.byteimg.com/cover.jpg"
    assert second["detail_available"] is False
    assert client.calls == 1


def test_empty_pc_page_is_marked_unavailable():
    client = FakeClient(_response(200, "<html><body></body></html>"))
    adapter = FanqieAdapter(client=client)

    first = asyncio.run(adapter.book("2"))
    second = asyncio.run(adapter.book("2"))

    assert first["detail_available"] is False
    assert first["detail_source"] == "empty"
    assert first["detail_error"] == "pc_page_empty"
    assert second["detail_available"] is False
    assert client.calls == 1


def test_successful_pc_page_is_marked_available():
    html = """
    <html><body>
      <h1>凡人修仙传</h1>
      <span class="author-name-text">忘语</span>
      <div class="page-abstract-content">简介</div>
      <div class="chapter"><div><a href="/reader/123">第一章</a></div></div>
      <script>{"wordNumber": 3200000, "creationStatus": 1}</script>
    </body></html>
    """
    client = FakeClient(_response(200, html))
    adapter = FanqieAdapter(client=client)

    book = asyncio.run(adapter.book("3"))

    assert book["detail_available"] is True
    assert book["detail_source"] == "pc"
    assert book["book_name"] == "凡人修仙传"
    assert len(book["chapters"]) == 1


def test_novels_book_preserves_detail_status():
    client = FakeClient(_response(404))
    adapter = FanqieAdapter(client=client)
    adapter._remember_search(
        "1",
        {
            "title": "凡人修仙传",
            "author": "忘语",
            "abstract": "简介",
            "word_number": 3200000,
        },
    )
    hub = Novels({"fanqie": adapter})

    book = asyncio.run(hub.book("fanqie", "1"))

    assert book["kind"] == "book"
    assert book["book_name"] == "凡人修仙传"
    assert book["detail_available"] is False
    assert book["detail_source"] == "search"
    assert book["detail_error"] == "pc_page_not_found"
