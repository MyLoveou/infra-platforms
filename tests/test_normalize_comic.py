"""漫画元数据归一化测试。"""

from infra.platforms.normalize import KIND_COMIC, normalize_comic


def test_normalize_comic_ehentai_style():
    raw = {
        "gid": 2231376,
        "title": "Sample Gallery",
        "title_jpn": "サンプル",
        "category": "Doujinshi",
        "uploader": "someone",
        "posted": 1653702810,
        "filecount": "329",
        "rating": "4.68",
        "thumb": "https://ehgt.org/t/1.jpg",
        "tags": ["parody:original", "artist:gentsuki", "female:pantyhose"],
        "parody": ["original"],
        "language": "japanese",
        "source_domain": "e-hentai.org",
    }

    item = normalize_comic("ehentai", raw)

    assert item["kind"] == KIND_COMIC
    assert item["platform"] == "ehentai"
    assert item["id"] == "2231376"
    assert item["title"] == "Sample Gallery"
    assert item["creator"] == "someone"
    assert item["cover"] == "https://ehgt.org/t/1.jpg"
    assert item["stats"]["pages"] == "329"
    assert item["stats"]["rating"] == "4.68"
    assert item["stats"]["updated_at"] == 1653702810
    assert item["tags"] == ["parody:original", "artist:gentsuki", "female:pantyhose"]
    assert item["extra"]["category"] == "Doujinshi"
    assert item["extra"]["parody"] == ["original"]
    assert item["raw"] == raw


def test_normalize_comic_jm_style_keeps_chapters_and_nsfw():
    raw = {
        "album_id": "123456",
        "name": "作品名",
        "author": ["作者A"],
        "description": "简介",
        "likes": "12",
        "total_views": "3456",
        "page_count": 42,
        "update_date": "2025-01-02",
        "works": ["作品"],
        "actors": [],
        "series": [],
        "nsfw": True,
        "chapters": [{"photo_id": "999", "index": 1, "title": "第1話"}],
    }

    item = normalize_comic("jm", raw)

    assert item["id"] == "123456"
    assert item["title"] == "作品名"
    assert item["creator"] == "作者A"
    assert item["stats"]["pages"] == 42
    assert item["stats"]["likes"] == "12"
    assert item["stats"]["views"] == "3456"
    assert item["nsfw"] is True
    assert item["chapters"][0]["chapter_id"] == "999"
    assert item["chapters"][0]["title"] == "第1話"
    assert item["extra"]["works"] == ["作品"]


def test_normalize_comic_omits_empty_extra_and_raw():
    item = normalize_comic("mangadex", {"id": "abc", "title": "T"}, include_raw=False)

    assert item["id"] == "abc"
    assert item["tags"] == []
    assert item["extra"] == {}
    assert "raw" not in item
