import asyncio
from unittest.mock import AsyncMock, Mock

from cinecircuit_plugins.cast_profile_enricher.plugin import CastProfileEnricherPlugin, _RunState
from cinecircuit_plugins.cast_profile_enricher.quality import generic_role, translations, useful_biography
from cinecircuit_plugins.cast_profile_enricher.maintenance import SourceRequests, Maintenance
from test_cast_profile_enricher_plugin import _context


def test_generic_roles_and_biographies():
    assert generic_role("Plane Passenger") == "plane passenger"
    for value in ["Li Jie", "Zong Zhi Hui", "Zhou Binbin", "John Officer", "顾朝阳"]:
        assert not generic_role(value)
    assert not useful_biography("演员 / 草木人间 结爱·千岁大人的初恋 少帅")
    assert not useful_biography("演员")
    assert useful_biography("1985年出生于河北石家庄，毕业于山西省师范大学。")


def test_ai_off_duplicate_and_failure():
    async def check():
        c, state = _context(), _RunState()
        call = c.media.translate_labels = AsyncMock(return_value={"plane passenger": "飞机乘客"})
        roles = {"plane passenger"}
        assert not await translations(c, state, roles)
        call.assert_not_awaited()
        c.config["translate_roles"] = True
        await asyncio.gather(translations(c, state, roles), translations(c, state, roles))
        call.assert_awaited_once_with(["plane passenger"])
        call.side_effect = RuntimeError()
        await translations(c, state, {"pilot"})
        await translations(c, state, {"nurse"})
        assert call.await_count == 2 and state.translation_unavailable
    asyncio.run(check())


def test_translate_after_source_fallback_and_keep_pinyin():
    c = _context()
    c.config["translate_roles"] = True
    c.media.detail = AsyncMock(return_value={"cast": []})
    c.media.translate_labels = AsyncMock(return_value={"plane passenger": "飞机乘客"})
    page = asyncio.run(c.media_servers.metadata_items("server-1", "library-1", include_types=("Movie","Series")))
    sample = page["items"][0]["people"][0]
    page["items"][0]["people"] = [dict(sample, Id=str(i), Role=role)
                                  for i, role in enumerate(["Plane Passenger", "Li Jie"])]
    c.media_servers.metadata_items = AsyncMock(return_value=page)
    result = asyncio.run(CastProfileEnricherPlugin().run(c))
    assert result["updated_roles"] == 1 and result["unmatched_people"] == 1
    assert result["gaps"][0]["role"] == "Li Jie"
    c.media.translate_labels.assert_awaited_once_with(["plane passenger"])


def test_negative_ttl_and_error():
    c = _context()
    m = Maintenance(c, _RunState())
    m.store, m.cache_ready = Mock(), True
    requests = SourceRequests(c.media, m)
    requests.remember("cache:missing", {"items": []})
    assert m.store.set_cache.call_args.kwargs["ttl_seconds"] == 21600
    requests.remember("cache:error", {"ok": False})
    assert m.store.set_cache.call_count == 1


def test_complete_cast_cache_only_skips_unchanged_scheduled_reads():
    c = _context()
    c.trigger = "scheduled"
    c.config["enabled"] = True
    store = Mock()
    store.scoped.return_value = store
    store.prune_cache.return_value = 0
    rows = {}
    store.get.side_effect = rows.get
    store.set_cache.side_effect = lambda k, v, **kw: rows.update({k: v})
    c.state = store
    page = asyncio.run(c.media_servers.metadata_items("server-1", "library-1", include_types=("Movie","Series")))
    person = page["items"][0]["people"][0]
    person.update(Name="示例演员", Role="医生", PrimaryImageTag="a")
    c.media_servers.metadata_items = AsyncMock(return_value=page)
    read = c.media_servers.item_metadata = AsyncMock(return_value={
        "name": "示例演员", "overview": "现有简介", "has_primary_image": True,
    })
    plugin = CastProfileEnricherPlugin()
    asyncio.run(plugin.run(c))
    assert asyncio.run(plugin.run(c))["cache_hits"] == 1
    read.assert_awaited_once()
    person["PrimaryImageTag"] = "b"
    asyncio.run(plugin.run(c))
    c.trigger = "manual"
    asyncio.run(plugin.run(c))
    assert read.await_count == 3


def test_dual_credit_does_not_recount_actor_when_another_role_changes():
    from cinecircuit_plugins.cast_profile_enricher.removal import role_changes

    previous = [
        {"Id": "1", "Type": "Actor", "Role": "顾朝阳"},
        {"Id": "1", "Type": "Director"},
        {"Id": "2", "Type": "Actor", "Role": "Plane Passenger"},
    ]
    updated = previous[:2] + [dict(previous[2], Role="飞机乘客")]
    assert role_changes(previous, updated) == 1
    assert role_changes(updated, updated) == 0
