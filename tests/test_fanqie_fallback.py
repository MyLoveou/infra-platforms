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


def test_pc_page_cover_uses_embedded_state_not_placeholder():
    html = r"""
    <html><body>
      <h1>新奥特：从捡到一个拐杖星人开始</h1>
      <span class="author-name-text">第五红月</span>
      <div class="page-abstract-content">简介</div>
      <img class="book-cover-img" src="//p1-tt.byteimg.com/origin/novel-static/5cb03bd354145bc7815a5e09d4b15cfc">
      <script>window.__INITIAL_STATE__ = {"page": {"thumbUrl": "https:\u002F\u002Fp9-novel-sign.byteimg.com\u002Fnovel-pic\u002Fp2obef8c03f0dd687395a05167df95e3b7b~tplv-resize:225:300.image?lk3s=191c1ecc&x-expires=1798956404&x-signature=abc%3D"}}</script>
    </body></html>
    """
    client = FakeClient(_response(200, html))
    adapter = FanqieAdapter(client=client)

    book = asyncio.run(adapter.book("7343517555903958041"))

    assert book["detail_available"] is True
    assert book["cover"] == (
        "https://p6-novel.byteimg.com/novel-pic/"
        "p2obef8c03f0dd687395a05167df95e3b7b~tplv-resize:225:300.image"
    )
    assert "5cb03bd354145bc7815a5e09d4b15cfc" not in book["cover"]


def test_search_cache_cover_preferred_over_page_cover():
    html = r"""
    <html><body>
      <h1>书</h1>
      <script>window.__INITIAL_STATE__ = {"page": {"thumbUrl": "https:\u002F\u002Fp6-novel-sign.byteimg.com\u002Fnovel-pic\u002Fpage-cover~tplv-resize:225:300.image?x-expires=1&x-signature=x"}}</script>
    </body></html>
    """
    client = FakeClient(_response(200, html))
    adapter = FanqieAdapter(client=client)
    adapter._remember_search(
        "7",
        {
            "title": "书",
            "thumb_url": "https://p6-tt.bytecdn.cn/novel-pic/search-cover~tplv-shrink:640:0.image",
        },
    )

    book = asyncio.run(adapter.book("7"))

    assert book["cover"] == (
        "https://p6-novel.byteimg.com/novel-pic/search-cover~tplv-shrink:640:0.image"
    )


def test_pc_page_cover_falls_back_to_thumb_uri():
    html = r"""
    <html><body>
      <h1>书</h1>
      <script>window.__INITIAL_STATE__ = {broken};</script>
      <script>"thumbUri":"https:\u002F\u002Fp3-novel-sign.byteimg.com\u002Fnovel-pic\u002Furi-cover~tplv-resize:225:300.image?x-expires=1&x-signature=x"</script>
    </body></html>
    """
    client = FakeClient(_response(200, html))
    adapter = FanqieAdapter(client=client)

    book = asyncio.run(adapter.book("8"))

    assert book["cover"] == (
        "https://p6-novel.byteimg.com/novel-pic/uri-cover~tplv-resize:225:300.image"
    )


def test_novels_book_returns_pc_page_cover():
    html = r"""
    <html><body>
      <h1>凡人修仙传</h1>
      <span class="author-name-text">忘语</span>
      <img class="book-cover-img" src="//p1-tt.byteimg.com/origin/novel-static/5cb03bd354145bc7815a5e09d4b15cfc">
      <script>window.__INITIAL_STATE__ = {"page": {"thumbUrl": "https:\u002F\u002Fp6-novel-sign.byteimg.com\u002Fnovel-pic\u002Fnovels-cover~tplv-resize:225:300.image?x-expires=1&x-signature=x"}}</script>
    </body></html>
    """
    client = FakeClient(_response(200, html))
    adapter = FanqieAdapter(client=client)
    hub = Novels({"fanqie": adapter})

    book = asyncio.run(hub.book("fanqie", "9"))

    assert book["detail_available"] is True
    assert book["detail_source"] == "pc"
    assert book["cover"] == (
        "https://p6-novel.byteimg.com/novel-pic/novels-cover~tplv-resize:225:300.image"
    )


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
