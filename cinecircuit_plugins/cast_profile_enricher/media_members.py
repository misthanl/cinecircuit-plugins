from typing import Any

from .maintenance import digest
from .quality import generic_role, translations


def _known_people(plugin, context, state, server_id, media, people):
    # One bounded lookup per work, never one cache query per cast member.
    maintenance = state.maintenance
    candidates = {
        str(person["Id"]) for person in people
        if person.get("Id") and person.get("PrimaryImageTag")
        and plugin._has_han(person.get("Name"))
        and (str(person.get("Type")).casefold() != "actor" or plugin._has_han(person.get("Role")))
    }
    cache_key = ""
    complete = set()
    if (candidates and maintenance and maintenance.cache_ready
            and getattr(context, "trigger", "") == "scheduled"
            and context.config.get("condition") != "all"):
        cache_key = "cache:complete:" + digest([server_id, media.get("id"), people])
        saved = maintenance.read(cache_key)
        if isinstance(saved, dict) and isinstance(saved.get("ids"), list):
            complete = candidates.intersection(saved["ids"])
    return candidates, cache_key, complete


async def _check_people(plugin, context, state, server_id, media, people, roles, cast, candidates, cache_key, complete):
    verified = set()
    gaps: list[tuple[dict[str, Any], dict[str, Any] | None]] = []
    updated_people = []
    for person in people:
        state.scanned_people += 1
        pid = str(person.get("Id") or "")
        if pid in complete and f"{server_id}:{pid}" not in state.changed_people:
            state.cache_hits += 1
            updated_people.append(person)
            continue
        updated = await plugin._process_person(
            context, state, server_id, media, person, roles, cast, gaps
        )
        if updated is not None:
            updated_people.append(updated)
            if cache_key and pid in candidates and updated == person:
                existing = state.profiles.get(f"{server_id}:{pid}", {}).get("_existing", {})
                if (existing.get("name") == person.get("Name") and existing.get("profile")
                        and plugin._has_han(existing.get("biography"))):
                    verified.add(pid)
    return updated_people, verified, gaps


def _save_verified(context, state, cache_key, complete, verified, previous_failures):
    maintenance = state.maintenance
    if verified and len(verified) <= 500 and not complete and state.failures == previous_failures:
        try:
            maintenance.store.set_cache(
                cache_key, {"ids": sorted(verified)}, prefix="cache:",
                max_entries=1000, max_bytes=8 * 1024 * 1024, ttl_seconds=21600,
            )
        except Exception:
            context.logger.warning("未能缓存完整人物记录")


async def _fill_role_gaps(plugin, context, state, media, gaps):
    if gaps:
        labels = {generic_role(row.get("Role")) for row, _ in gaps} - {""}
        translated = await translations(context, state, labels)
        for row, matched in gaps:
            value = translated.get(generic_role(row.get("Role")))
            if value:
                row["Role"] = value
            else:
                plugin._report_gap(state, media, row, matched)


async def process_media(plugin, context, state, server_id, media):
    state.scanned_media += 1
    people = list(media.get("people") or [])
    original_people = people
    previous_failures = state.failures
    needs_roles = any(
        plugin._want_role(context, p)
        and not plugin._has_han(p.get("Role"))
        and str(p.get("Type") or "").casefold() == "actor"
        for p in people
    )
    roles = await plugin._localized_roles(context, media, state) if needs_roles else {}
    cast = state.casts.get(plugin._media_key(media), [])
    role_people = [plugin._role_only(context, state, p, cast, roles) for p in people]
    if role_people != people and await plugin._write_people(
        context, state, server_id, media, people, role_people
    ):
        people = role_people
    candidates, cache_key, complete = _known_people(plugin, context, state, server_id, media, people)
    updated_people, verified, gaps = await _check_people(plugin, context, state, server_id, media, people, roles, cast, candidates, cache_key, complete)
    _save_verified(context, state, cache_key, complete, verified, previous_failures)
    await _fill_role_gaps(plugin, context, state, media, gaps)
    if updated_people != people:
        if await plugin._write_people(context, state, server_id, media, people, updated_people):
            people = updated_people
    if state.failures == previous_failures and len(original_people) == len(people):
        state.skipped_people += sum(
            before == after
            and f"{server_id}:{after.get('Id') or ''}" not in state.changed_people
            for before, after in zip(original_people, people)
        )
    return plugin._media_role_outcome(context, original_people, people)
