"""Overseas TV discovery and subscription, executed only in the extension worker."""

from datetime import datetime
from typing import Any
from zoneinfo import ZoneInfo

from app.modules.plugins.contracts import (
    PluginApiRequest,
    PluginBase,
    PluginContext,
    PluginManifest,
)
from app.modules.plugins.permissions import PluginPermission
from .config import SCHEMA, normalized
from .discovery import candidates, discover
from .statistics import subscription_history, save_run_snapshot, cumulative_statistics
from .._shared.rank_logging import result_text
from .._shared.rank_statistics import RunCache, processed_batch


class OverseasTVPlugin(PluginBase):
    disabled_read_actions = ("statistics",)

    manifest = PluginManifest(
        entrypoint="plugin:OverseasTVPlugin",
        id="overseas-tv",
        name="TMDB 剧集追踪",
        version="1.0.5",
        description="按播出平台追踪近期新剧与新季，自动创建订阅。",
        icon="mdi-television-classic",
        permissions=(
            PluginPermission.MEDIA_DISCOVER,
            PluginPermission.SUBSCRIPTION_CREATE,
            PluginPermission.MEDIA_SERVER_READ,
        ),
        capabilities=("media_source", "scheduled_task", "rank_history", "statistics_page"),
        frontend_module="frontend.js",
        schedule_seconds=21600,
        config_schema=SCHEMA,
    )

    async def handle_api(self, request: PluginApiRequest, context: PluginContext):
        if request.action != "statistics" or request.method != "GET":
            raise KeyError("页面操作不存在")
        history = subscription_history(
            context.items, page=int(request.query.get("page", "1")), page_size=8
        )
        history["latest_run"] = context.state.get("latest_run_statistics")
        history["cumulative"] = cumulative_statistics(history["latest_run"])
        return history

    async def run(self, context: PluginContext):
        if not getattr(context.media, "supports_catalog_filters", False):
            raise RuntimeError("请更新主程序以支持平台和播出日期筛选")
        config = normalized(context.config)
        actions: list[dict[str, Any]] = []
        save_run_snapshot(context.state, actions, "running")
        try:
            if config["clear"]:
                if context.items.clear_once("clear") is not None:
                    save_run_snapshot(context.state, [], "running", reset=True)
            result = await self._run(context, config, actions)
        except BaseException:
            save_run_snapshot(context.state, actions, "failed")
            raise
        save_run_snapshot(context.state, actions, "completed")
        return result

    async def _cached_season_detail(self, context, details, source_id, today, cache_key):
        detail = details.get(cache_key)
        if detail is None:
            raw = await self._season_detail(context, source_id)
            if str(raw.get("tmdb_id") or raw.get("source_id") or "") != source_id:
                raise ValueError("剧集身份不一致")
            detail = {key: raw.get(key) for key in (
                "tmdb_id", "source_id", "vote_count", "rating", "title", "year", "poster", "overview", "status"
            )}
            detail["seasons"] = [
                {k: season.get(k) for k in ("season_number", "air_date", "episode_count")}
                for season in raw.get("seasons") or []
            ]
            if detail["seasons"] and detail.get("title"):
                future = any(str(s.get("air_date") or "") >= today.isoformat() for s in detail["seasons"])
                ended = str(detail.get("status") or "").casefold() in {"ended", "canceled"}
                details.put(cache_key, detail, 7200 if future else (604800 if ended else 21600))
        if detail.get("_retry"):
            raise ValueError("等待下次重试")
        return detail


    async def _flush_pending(self, context, config, pending, added, actions, sources):
        known = processed_batch(context.items, pending) or set()
        for item_key, (media, card, board) in pending.items():
            board = "、".join(card.get("platforms", [])) or board
            media["rank_source"].update(platform=board, board=board)
            result = ({"status": "skipped", "reason": "already_processed"}
                      if item_key in known else await self._admit(context, config, media, item_key, added))
            added += result.get("status") == "subscribed"
            actions.append({"title": media["title"], "season": media["season"], "board": board, **result})
            sources.append((actions[-1], card))
            log = context.logger.warning if result.get("status") in {"unknown", "not_recognized"} else context.logger.info
            log("%s %s：%s", media["title"], media["season"], result_text(result))
        pending.clear()
        return added

    @staticmethod
    def _backoff_detail(details, cache_key, error):
        if not details.get(cache_key):
            response = getattr(error, "response", None)
            status = getattr(response, "status_code", None) or getattr(error, "status_code", None)
            details.put(cache_key, {"_retry": True}, 3600 if status == 404 else 600)


    @staticmethod
    def _collect_unseen(rows, seen, pending, card, label):
        for media in rows:
            item_key = f"tmdb:tv:{media['source_id']}:{media['season']}"
            if item_key not in seen:
                seen.add(item_key)
                pending[item_key] = (media, card, label)

    async def _run(self, context, config, actions):
        today = datetime.now(ZoneInfo("Asia/Shanghai")).date()
        added = 0
        seen: set[str] = set()
        details = RunCache(context, "season-details-v1")
        pending: dict[str, tuple[dict[str, Any], dict[str, Any], str]] = {}
        sources: list[tuple[dict[str, Any], dict[str, Any]]] = []
        limit = int(config["max_new"])
        async for card, source_id, label in discover(context, config, today, actions):
            cache_key = f"{config['language']}:{source_id}"
            try:
                detail = await self._cached_season_detail(context, details, source_id, today, cache_key)
                rows, reason = candidates(detail, config, today, label)
            except Exception as error:
                self._backoff_detail(details, cache_key, error)
                actions.append(
                    {
                        "title": card.get("title"),
                        "board": label,
                        "status": "unknown",
                        "reason": "identity_lookup_failed",
                    }
                )
                continue
            if not rows:
                actions.append(
                    {
                        "title": detail.get("title"),
                        "board": label,
                        "status": "skipped",
                        "reason": reason,
                    }
                )
            self._collect_unseen(rows, seen, pending, card, label)
            if len(pending) >= min(10, limit - added):
                added = await self._flush_pending(context, config, pending, added, actions, sources)
            if added >= limit:
                break
        if pending:
            added = await self._flush_pending(context, config, pending, added, actions, sources)
        for action, card in sources:
            if card.get("platforms"):
                action["board"] = "、".join(card["platforms"])
        details.flush()
        return {
            "candidate_count": len(actions),
            "updated_count": added,
            "actions": actions,
        }

    @staticmethod
    async def _season_detail(context, source_id):
        return await context.media.detail(
            "tmdb",
            {
                "source_id": source_id,
                "media_type": "tv",
                "include_extensions": False,
                "include_library": False,
                "include_credits": False,
                "include_recommendations": False,
                "include_seasons": True,
            },
        )

    async def _admit(self, context, config, media, item_key, added):
        if added >= int(config["max_new"]):
            return {"status": "skipped", "reason": "达到每轮新增上限，下次重试"}
        try:
            result = await context.subscriptions.create_checked(item_key, media)
            return {key: result[key] for key in ("status", "reason") if key in result}
        except Exception:
            return {"status": "unknown", "reason": "订阅检查失败，下次重试"}
