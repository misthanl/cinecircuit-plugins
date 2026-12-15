import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

from cinecircuit_plugins.auto_signin.plugin import SiteCheckinPlugin


def test_stale_sign_selection_preserves_api_login_without_sign_retry_or_failure():
    sites = SimpleNamespace(
        configurations=AsyncMock(
            return_value={"items": [{"id": "api", "name": "API", "capabilities": ["check"]}]}
        ),
        check=AsyncMock(return_value={"ok": True, "status": "checked"}),
        sign_in=AsyncMock(side_effect=AssertionError("no HTML sign-in")),
    )
    context = SimpleNamespace(
        config={"enabled": True, "sign_sites": ["api"], "login_sites": ["api"],
                "retry_keyword": ".*", "notification_enabled": True},
        sites=sites,
        notifications=SimpleNamespace(send=AsyncMock()),
        items=SimpleNamespace(record=Mock(), list=lambda limit: []),
    )
    plugin = SiteCheckinPlugin()
    result = asyncio.run(plugin.run(context))
    sites.check.assert_awaited_once_with("api")
    sites.sign_in.assert_not_awaited()
    assert result["skipped_count"] == 1 and result["site_count"] == 1
    context.items.record.assert_called_once()
    context.notifications.send.assert_awaited_once()
    inventory = asyncio.run(
        plugin.handle_api(SimpleNamespace(action="inventory", method="GET"), context)
    )
    assert inventory["selected"] == {"sign_sites": [], "login_sites": ["api"]}
    assert context.config["sign_sites"] == ["api"]


def retry_context():
    records = {}

    def record(key, status, **values):
        records[key] = {"status": status, **values}

    return SimpleNamespace(
        config={"sign_sites": ["site"], "retry_keyword": "502"},
        sites=SimpleNamespace(
            configurations=AsyncMock(return_value={"items": [{"id": "site"}]}),
            sign_in=AsyncMock(side_effect=[RuntimeError("HTTP 502"), {"ok": True}]),
            check=AsyncMock(return_value={"ok": True}),
        ),
        jobs=SimpleNamespace(schedule_event=Mock(return_value=True)),
        items=SimpleNamespace(get=records.get, record=record),
        records=records,
    )


def test_manual_site_checks_login_only_even_if_only_sign_was_selected():
    ctx = retry_context()
    ctx.sites.configurations.return_value = {"items": [
        {"id": "site", "capabilities": ["check"], "manual_sign_in_url": "https://piggo.me/calendar"}
    ]}
    asyncio.run(SiteCheckinPlugin().run(ctx))
    ctx.sites.check.assert_awaited_once()
    ctx.sites.sign_in.assert_not_awaited()


def test_removed_selection_cancels_retry():
    ctx = retry_context()
    plugin = SiteCheckinPlugin()
    asyncio.run(plugin.run(ctx))
    ctx.config["sign_sites"] = []
    kind, data = ctx.jobs.schedule_event.call_args.args
    asyncio.run(plugin.on_event(SimpleNamespace(type=kind, data=data), ctx))
    ctx.sites.sign_in.assert_awaited_once()
    assert next(iter(ctx.records.values()))["status"] == "cancelled"


def test_queue_rejection_never_promises_retry():
    ctx = retry_context()
    ctx.jobs.schedule_event.return_value = False
    row = asyncio.run(SiteCheckinPlugin().run(ctx))["results"][0]
    assert "retry_at" not in row and "未入队" in row["message"]


def test_overnight_retry_does_not_repeat_on_daily_run():
    ctx = retry_context()
    plugin = SiteCheckinPlugin()
    asyncio.run(plugin.run(ctx))
    kind, data = ctx.jobs.schedule_event.call_args.args
    data["day"] = "2000-01-01"
    ctx.records["2000-01-01:sign:site"] = ctx.records.popitem()[1]
    asyncio.run(plugin.on_event(SimpleNamespace(type=kind, data=data), ctx))
    assert asyncio.run(plugin.run(ctx))["skipped_count"] == 1
    assert ctx.sites.sign_in.await_count == 2


def test_permanent_errors_never_match_broad_retry_keyword():
    for message in ("HTTP 404", "登录已失效，请更新 Cookie", "HTTP 401", "HTTP 403"):
        assert not SiteCheckinPlugin._retryable({"ok": False, "message": message}, ".*")
