"""Bounded discovery; each season is checked against its own premiere date."""

from typing import Any
from datetime import date, timedelta

from .config import PLATFORMS


def date_window(config, today):
    return today - timedelta(days=int(config["past_days"])), today + timedelta(
        days=int(config["future_days"])
    )


def query_filters(config, network, today):
    lower, upper = date_window(config, today)
    excluded = [
        genre
        for key, ids in [("animation", [16]), ("documentary", [99]), ("reality", [10764, 10767])]
        if key not in config["include_types"]
        for genre in ids
    ]
    filters = {
        "with_networks": network,
        "air_date.gte": lower.isoformat(),
        "air_date.lte": upper.isoformat(),
        "vote_count.gte": 0,
    }
    if excluded:
        filters["without_genres"] = ",".join(map(str, excluded))
    if config["country"]:
        filters["with_origin_country"] = config["country"]
    return filters


def _rating_rejection(detail, config):
    votes = int(detail.get("vote_count") or 0)
    rating = float(detail.get("rating") or 0)
    if rating > 0 and rating < float(config["min_rating"]):
        return "低于最低评分"
    if votes < int(config["min_votes"]):
        if not config["allow_unrated"]:
            return "评价人数不足"
    elif float(detail.get("rating") or 0) < float(config["min_rating"]):
        return "低于最低评分"
    return ""


def candidates(detail, config, today, platform):
    lower, upper = date_window(config, today)
    if rejection := _rating_rejection(detail, config):
        return [], rejection
    source_id = str(detail.get("tmdb_id") or detail.get("source_id") or "")
    if not source_id.isdigit():
        raise ValueError("TMDB 媒体身份不完整")
    result = []
    for season in detail.get("seasons") or []:
        number = int(season.get("season_number") or 0)
        if number <= 0:
            continue
        try:
            premiere = date.fromisoformat(str(season.get("air_date") or ""))
        except ValueError:
            continue
        modes = config["modes"]
        if not lower <= premiere <= upper or not (
            "popular" in modes or ("new" if number == 1 else "returning") in modes
        ):
            continue
        result.append(
            {
                "title": str(detail.get("title") or ""),
                "source": "tmdb",
                "source_key": "tmdb",
                "source_id": source_id,
                "tmdb_id": source_id,
                "media_type": "tv",
                "year": str(detail.get("year") or ""),
                "season": f"S{number:02d}",
                "total_episode": int(season.get("episode_count") or 0),
                "poster": detail.get("poster") or "",
                "overview": str(detail.get("overview") or "").strip(),
                "subscription_origin": "TMDB",
                "rank_source": {
                    "platform": platform,
                    "board": platform,
                    "release_info": f"S{number:02d} · {premiere}",
                    "media_type": "tv",
                },
            }
        )
    return result, "目标季不在时间范围内或开播日期待补全"


async def platform_pages(context, config, today, network, limit):
    scanned = 0
    for page in range(1, (limit + 19) // 20 + 1):
        response = await context.media.discover(
            {
                "source": "tmdb",
                "media_type": "tv",
                "page": page,
                "count": 20,
                "sort": "popularity.desc",
                "language": config["language"],
                "filters": query_filters(config, network, today),
            }
        )
        status = response.get("source_status") or {}
        if status.get("mode") in {
            "error",
            "unconfigured",
            "disabled",
            "fallback",
            "missing_config",
        }:
            raise RuntimeError("TMDB 数据源不可用，请检查主程序元数据配置")
        rows = (response.get("items") or [])[:limit - scanned]
        scanned += len(rows)
        yield rows
        if scanned >= limit or not response.get("has_more"):
            break


def _merge_platform_rows(rows, label, seen, fresh):
    for row in rows:
        source_id = str(row.get("source_id") or row.get("tmdb_id") or row.get("media_id") or "")
        if not source_id.isdigit():
            continue
        if source_id not in seen:
            seen[source_id] = {"title": row.get("title"), "platforms": []}
            fresh.append(source_id)
        labels = seen[source_id]["platforms"]
        if label not in labels:
            labels.append(label)


async def discover(context, config, today, errors=None):
    seen: dict[str, dict[str, Any]] = {}
    succeeded = False
    streams = [(label, platform_pages(context, config, today, network, int(config[f"{key}_num"])))
               for key, label, network in PLATFORMS if config[f"{key}_enabled"]]
    # Merge the same page across platforms before admission. Fetch another page
    # only when the consumer still needs more candidates.
    while streams:
        active = []
        fresh: list[str] = []
        for label, stream in streams:
            try:
                rows = await anext(stream)
            except StopAsyncIteration:
                continue
            except Exception:
                if errors is not None:
                    errors.append({"title": label, "board": label, "status": "unknown",
                                   "reason": "平台数据读取失败，下次重试"})
                context.logger.warning("%s 平台数据读取失败，下次重试", label)
                continue
            succeeded = True
            active.append((label, stream))
            _merge_platform_rows(rows, label, seen, fresh)
        streams = active
        for source_id in fresh:
            card = seen[source_id]
            yield card, source_id, "、".join(card["platforms"])
    if not succeeded:
        raise RuntimeError("所选平台全部获取失败，请检查 TMDB 配置和网络")
