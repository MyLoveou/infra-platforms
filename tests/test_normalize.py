from infra.platforms.normalize import (
    normalize_article,
    normalize_book,
    normalize_chapter,
    normalize_chapters,
    normalize_product,
    normalize_video,
)


def test_normalize_book_keeps_legacy_fields_and_raw():
    raw = {
        "book_id": "1",
        "book_name": "凡人修仙传",
        "author": "忘语",
        "abstract": "简介",
        "cover": "https://cdn.test/1.jpg",
        "word_count": 3200000,
        "status": "ongoing",
        "chapters": [{"chapter_id": "c1", "title": "第一章"}],
    }

    item = normalize_book("fanqie", raw, detail=True)

    assert item["platform"] == "fanqie"
    assert item["kind"] == "book"
    assert item["id"] == "1"
    assert item["title"] == "凡人修仙传"
    assert item["creator"] == "忘语"
    assert item["description"] == "简介"
    assert item["cover"] == "https://cdn.test/1.jpg"
    assert item["tags"] == []
    assert item["stats"]["word_count"] == 3200000
    assert item["stats"]["chapter_count"] == 1
    assert item["stats"]["status"] == "ongoing"
    assert item["book_id"] == "1"
    assert item["book_name"] == "凡人修仙传"
    assert item["author"] == "忘语"
    assert item["word_count"] == 3200000
    assert item["status"] == "ongoing"
    assert item["chapters"][0]["chapter_id"] == "c1"
    assert item["chapters"][0]["raw"]["title"] == "第一章"
    assert item["raw"] == raw


def test_normalize_video():
    raw = {
        "video_id": "v1",
        "title": "演示视频",
        "uploader": "up",
        "desc": "视频简介",
        "pic": "https://cdn.test/v.jpg",
        "duration": 120,
        "play": 1000,
        "like": 20,
        "play_url": "https://cdn.test/v.mp4",
        "tags": ["demo", "test"],
    }

    item = normalize_video("bilibili", raw)

    assert item["kind"] == "video"
    assert item["id"] == "v1"
    assert item["title"] == "演示视频"
    assert item["creator"] == "up"
    assert item["description"] == "视频简介"
    assert item["cover"] == "https://cdn.test/v.jpg"
    assert item["tags"] == ["demo", "test"]
    assert item["stats"]["duration"] == 120
    assert item["stats"]["view_count"] == 1000
    assert item["stats"]["like_count"] == 20
    assert item["play_url"] == "https://cdn.test/v.mp4"
    assert item["raw"] == raw


def test_normalize_product():
    raw = {
        "item_id": "p1",
        "name": "测试商品",
        "shop_name": "测试店铺",
        "price": 9.9,
        "currency": "CNY",
        "stock": 3,
        "sales": 10,
        "categories": ["数码"],
        "url": "https://shop.test/p1",
    }

    item = normalize_product("taobao", raw)

    assert item["kind"] == "product"
    assert item["id"] == "p1"
    assert item["title"] == "测试商品"
    assert item["creator"] == "测试店铺"
    assert item["url"] == "https://shop.test/p1"
    assert item["tags"] == ["数码"]
    assert item["stats"]["price"] == 9.9
    assert item["stats"]["stock"] == 3
    assert item["stats"]["sales"] == 10
    assert item["raw"] == raw


def test_normalize_article():
    raw = {
        "post_id": "a1",
        "title": "测试文章",
        "author": "作者",
        "summary": "摘要",
        "content": "正文",
        "published_at": "2026-01-01",
        "read_count": 5,
        "tags": ["test"],
    }

    item = normalize_article("rss", raw)

    assert item["kind"] == "article"
    assert item["id"] == "a1"
    assert item["title"] == "测试文章"
    assert item["creator"] == "作者"
    assert item["description"] == "摘要"
    assert item["tags"] == ["test"]
    assert item["stats"]["published_at"] == "2026-01-01"
    assert item["stats"]["view_count"] == 5
    assert item["content"] == "正文"
    assert item["summary"] == "摘要"
    assert item["raw"] == raw


def test_normalize_chapter_and_chapters():
    raw = {"id": "c1", "chapter_title": "第一章", "content": "正文", "index": 1}

    chapter = normalize_chapter("qidian", raw)

    assert chapter["chapter_id"] == "c1"
    assert chapter["title"] == "第一章"
    assert chapter["content"] == "正文"
    assert chapter["index"] == 1
    assert chapter["raw"] == raw

    chapters = normalize_chapters("qidian", [raw])
    assert chapters == [chapter]
