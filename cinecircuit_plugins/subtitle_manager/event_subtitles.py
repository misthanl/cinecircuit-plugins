from typing import Any


def _rank_available(plugin, offered, identity, threshold, seen, rank):
    candidates = []
    for item in offered:
        key = (item.provider, getattr(item, "result_id", "") or getattr(item, "title", ""))
        if key in seen or not item.downloadable or item.score < threshold or not getattr(item, "matched", True):
            continue
        if plugin._identity_conflict(item, identity):
            continue
        seen.add(key)
        candidates.append(item)
    ranked = [(rank(item), item) for item in candidates]
    ranked.sort(key=lambda pair: pair[0], reverse=True)
    return ranked


def _event_attempt_finished(outcome, attempt):
    if attempt.get("saved"):
        outcome.pop("reason", None)
        return True
    return attempt.get("reason") in {"already_exists", "media_path_unavailable"} or (
        not attempt.get("failed") and not attempt.get("skipped")
    )


async def search_and_save_event_subtitle(plugin, context, service, identity, target, requests, threshold, outcome, save_candidates):
    candidate_count = eligible_count = 0
    source_errors: list[dict[str, Any]] = []
    inventory: dict[str, Any] = {}
    deferred = []
    seen: set[tuple[str, str]] = set()

    finished = False

    release = plugin._release_profile(identity.media_path)

    def rank(item):
        return plugin._candidate_rank(item, identity, context.config, release)

    async def attempt_one(item):
        attempt = await save_candidates(
            context, target, [item], downloader=service.download, inventory_cache=inventory
        )
        plugin._merge_event_attempt(outcome, attempt)
        return _event_attempt_finished(outcome, attempt)

    async for report in service.search_sequential(requests):
        candidate_count += len(report.candidates)
        source_errors.extend(plugin._error_dict(item) for item in report.errors)
        ranked = _rank_available(plugin, report.candidates, identity, threshold, seen, rank)
        eligible_count += len(ranked)
        for rating, item in ranked[:3]:
            if rating[0] < 2 and item.score < 90:
                deferred.append((rating, item))
                continue
            if await attempt_one(item):
                finished = True
                break
        if finished:
            break
    if not finished:
        await _try_deferred_subtitles(deferred, attempt_one)
    return plugin._event_outcome(
        identity, outcome, candidate_count, eligible_count, source_errors
    )



async def _try_deferred_subtitles(deferred, attempt_one):
    for _, item in sorted(deferred, key=lambda pair: pair[0], reverse=True):
        if await attempt_one(item):
            break
