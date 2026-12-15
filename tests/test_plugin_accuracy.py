import asyncio
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

from cinecircuit_plugins.cast_profile_enricher.plugin import CastProfileEnricherPlugin
from cinecircuit_plugins.media_cover_generator.plugin import LibraryArtworkPlugin
from cinecircuit_plugins.douban_wish import feed


def test_cast_names_require_unambiguous_identity():
    plugin = CastProfileEnricherPlugin()
    cast = [{"name": "同名", "source_id": key} for key in ("1", "2")]
    assert not asyncio.run(plugin._matching_cast(None, "同名", {}, cast, None, None))
    assert asyncio.run(plugin._matching_cast(None, "同名", {}, cast, None, None, "2")) == cast[1]
    assert not plugin._compatible({"birthday": "1991"}, {"birthday": "1990"})


def test_cover_dedup_stops_after_limit():
    fetch = AsyncMock(side_effect=[b"a", b"a", b"b"])
    context = SimpleNamespace(media_servers=SimpleNamespace(item_image=fetch), logger=Mock())
    items = [{"id": key, "has_primary": True} for key in "112345"]
    images = asyncio.run(LibraryArtworkPlugin()._download_images(context, "s", items, ("Primary",), 2))
    assert images == [b"a", b"b"]
    assert [call.args[1] for call in fetch.await_args_list] == ["1", "2", "3"]


def test_feed_not_modified_still_expires_old_rows(monkeypatch):
    client = AsyncMock()
    client.__aenter__.return_value.get.return_value = SimpleNamespace(status_code=304)
    factory = Mock(return_value=client)
    monkeypatch.setattr(feed, "http_client", factory)
    rows = [{"published": "2000-01-01T00:00:00Z"}, {"published": datetime.now(timezone.utc).isoformat(), "id": "2"}]
    cache = SimpleNamespace(get=lambda key: {"etag": "v1", "rows": rows})
    assert asyncio.run(feed.read_user("123", 10, proxy=False, cache=cache)) == [{"id": "2"}]
    assert factory.call_args.kwargs["headers"]["If-None-Match"] == "v1"
    assert feed.explicit_season("剧名 S02", "第2季") == "S02"
    assert feed.explicit_season("剧名 S02", "第三季") == "ambiguous"


def test_cover_skips_only_with_intact_output_and_matching_image_tag(tmp_path):
    from cinecircuit_plugins.media_cover_generator.generation import ArtworkGenerationRun
    plugin = LibraryArtworkPlugin()
    library = {"id": "1", "name": "Films"}
    row = {"id": "m", "has_primary": True, "primary_tag": "v1"}
    listing = {"library_id": "1", "total": 1, "items": [row]}
    servers = SimpleNamespace(library_items=AsyncMock(return_value=listing), item_image=AsyncMock(side_effect=OSError()))
    previous = {}
    ctx = SimpleNamespace(config={"source_limit": 1}, media_servers=servers, items={"key": previous}, logger=Mock())
    run = ArtworkGenerationRun(plugin, ctx)
    run.server_id = "server"
    output = tmp_path / "cover.jpg"
    output.write_bytes(b"abc")
    previous.update(status="updated", result={"source_signature": run._source_signature(library, listing),
                                              "output_path": str(output), "bytes": 3, "source_images": 1})
    assert asyncio.run(run._generate_library(library, "key"))["status"] == "unchanged"
    servers.item_image.assert_not_awaited()
    row["primary_tag"] = "v2"
    import pytest
    with pytest.raises(ValueError, match="保留上次封面"):
        asyncio.run(run._generate_library(library, "key"))
    assert output.read_bytes() == b"abc"
    assert "_cover_failed" not in row
    row["primary_tag"] = "v1"
    output.unlink()
    with pytest.raises(ValueError, match="保留上次封面"):
        asyncio.run(run._generate_library(library, "key"))
    assert servers.item_image.await_count == 2
