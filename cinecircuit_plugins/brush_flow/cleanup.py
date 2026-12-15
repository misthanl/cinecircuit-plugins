"""Only act on verified submission receipts owned by this plugin and rule."""

from __future__ import annotations

from typing import Any
import re
import logging

from .notifications import notify_cleanup, notify_failure, record_cleanup
from .ownership import same_generation
from .deletion_rules import configured, matches, value, promotion_expired
from .task_labels import brush_tagged, tagged_downloads
from . import statistics

logger = logging.getLogger(__name__)


def number(raw: Any) -> float:
    return value(raw) or 0


def eligible(
    rule: dict[str, Any], task: dict[str, Any], payload: dict[str, Any] | None = None
) -> bool:
    if not brush_tagged(task):
        return False
    if tag_set(rule.get("exclude_tags", "CineCircuit,H&R")) & tag_set(task.get("tags")):
        return False
    progress, remaining = value(task.get("progress")), value(task.get("amount_left"))
    if (progress is not None and progress < 100) or (remaining is not None and remaining > 0):
        return (
            rule.get("delete_expired_promotion") is True and promotion_expired(payload or {})
        ) or matches(
            {key: rule.get(key) for key in ("delete_download_hours", "delete_inactive_hours")}, task
        )
    if progress is None:
        return False
    return matches(rule, task)


def tag_set(raw: Any) -> set[str]:
    values = raw if isinstance(raw, (list, tuple, set)) else [raw]
    return {
        tag.strip().casefold()
        for value in values
        for tag in re.split(r"[,，\n]", str(value or ""))
        if tag.strip()
    }


def added_records(context: Any) -> list[dict[str, Any]]:
    records: list[dict[str, Any]] = []
    while True:
        page = context.items.list(500, offset=len(records), status="added")
        records.extend(page)
        if len(page) < 500:
            return records


async def _check_downloads(context: Any, rules: list[dict[str, Any]], snapshot=None) -> dict[str, Any]:
    summary: dict[str, Any] = {
        "status": "completed",
        "checked": 0,
        "paused": 0,
        "deleted": 0,
        "skipped": 0,
        "errors": [],
    }
    rules = [
        rule
        for rule in rules
        if rule.get("cleanup_enabled", context.config.get("cleanup_enabled", False))
    ]
    if not context.config.get("enabled", True) or not rules:
        return {**summary, "status": "disabled"}
    if not callable(getattr(context.downloads, "task", None)):
        return {**summary, "status": "unsupported", "errors": ["请更新主程序以安全检查刷流任务"]}
    active = {str(rule["id"]): rule for rule in rules if rule.get("enabled", True)}
    current = await tagged_downloads(context)
    records = added_records(context)
    if snapshot is not None:
        snapshot.update(tasks=current, records=records)
    await _check_owned_records(context, active, current, records, summary, snapshot is not None)
    return summary


async def _check_missing(context, record, receipt, pair, rule, summary):
    present = getattr(context.downloads, "generation_present", None)
    if not callable(present):
        return
    try:
        if not await present(*pair, added_on=receipt.get("task_added_on")):
            context.items.record(record["item_key"], "missing", payload=record.get("payload"), result=receipt)
            record["status"] = "missing"
    except Exception:
        summary["errors"].append({"task_id": rule["id"], "error": "无法核对任务状态"})


async def _check_owned_records(context, active, current, records, summary, capture_only_if_safe):
    seen: set[tuple[str, str]] = set()
    merge = getattr(statistics.ledger(context), "merge_counters", None)
    counters: dict[str, Any] = {}
    def save_counters():
        if counters and callable(merge):
            try:
                merge(counters)
            except Exception:
                logger.warning("Brush-flow statistics capture failed; cleanup will continue")
            counters.clear()

    for record in records:
        receipt = record.get("result") or {}
        rule = active.get(str(receipt.get("brush_task_id") or ""))
        pair = (str(receipt.get("downloader_id") or ""), str(receipt.get("hash") or ""))
        if not rule or not receipt.get("ownership_verified") or not all(pair) or pair in seen:
            summary["skipped"] += 1
            continue
        candidate = current.get((pair[0], pair[1].casefold()))
        if candidate is None:
            await _check_missing(context, record, receipt, pair, rule, summary)
        if candidate is None or not same_generation(receipt, candidate):
            summary["skipped"] += 1
            continue
        seen.add(pair)
        if not configured(rule):
            continue
        await _check_cleanup_candidate(
            context, record, receipt, rule, pair, summary, candidate, capture_only_if_safe,
            merge, counters, save_counters,
        )
    save_counters()


async def _check_cleanup_candidate(
    context, record, receipt, rule, pair, summary, candidate, capture_only_if_safe,
    merge, counters, save_counters,
):
    try:
        if capture_only_if_safe and not eligible(rule, candidate, record.get("payload") or {}):
            if callable(merge):
                counters[statistics.identity(receipt)] = {
                    "uploaded": statistics.number(candidate.get("uploaded_bytes")),
                    "downloaded": statistics.number(candidate.get("downloaded")),
                }
                if len(counters) >= 20:
                    save_counters()
            else:
                statistics.capture(context, receipt, candidate)
            return
        await check_record(context, record, receipt, rule, pair, summary)
    except Exception as error:
        summary["errors"].append({"task_id": rule["id"], "error": str(error)})
        record_cleanup(summary, rule["id"], "failed")


async def check_record(
    context: Any,
    record: dict[str, Any],
    receipt: dict[str, Any],
    rule: dict[str, Any],
    pair: tuple[str, str],
    summary: dict[str, Any],
) -> None:
    task = await context.downloads.task(*pair, task_added_on=int(receipt.get("task_added_on") or 0))
    summary["checked"] += 1
    key = str(record.get("item_key") or "")
    if not key:
        summary["skipped"] += 1
        return
    if task is None:
        context.items.record(key, "missing", payload=record.get("payload"), result=receipt)
        return
    if (
        str(task.get("hash") or "").casefold() != pair[1].casefold()
        or str(task.get("downloader_id") or "") != pair[0]
        or not same_generation(receipt, task)
    ):
        summary["skipped"] += 1
        return
    try:
        statistics.capture(context, receipt, task)
    except Exception:
        # Keep authorized cleanup running; avoid logging receipt credentials or URLs.
        logger.warning("Brush-flow statistics capture failed; cleanup will continue")
    if not eligible(rule, task, record.get("payload") or {}):
        return
    status = await _apply_cleanup(context, receipt, rule, pair, task)
    context.items.record(key, status, payload=record.get("payload"), result=receipt)
    record["status"] = status
    summary[status] += 1
    if status == "deleted" or not task.get("paused"):
        record_cleanup(summary, rule["id"], status)
    statistics.record_execution(context, rule, cleaned=1, reason="已清理" if status == "deleted" else "已暂停")


async def _apply_cleanup(context, receipt, rule, pair, task):
    guard = getattr(context.downloads, "guarded_brush_action", None)
    if callable(guard):
        status = "deleted" if rule.get("delete_task", False) else "paused"
        if status == "deleted" or not task.get("paused"):
            await guard(*pair, added_on=int(receipt["task_added_on"]), remove=status == "deleted",
                        tags=sorted(tag_set(task.get("tags"))),
                        delete_files=bool(rule.get("allow_delete_files", context.config.get("allow_delete_files", False))))
    elif rule.get("delete_task", False):
        await context.downloads.delete(
            *pair,
            delete_files=bool(
                rule.get("allow_delete_files", context.config.get("allow_delete_files", False))
            ),
        )
        status = "deleted"
    else:
        if not task.get("paused"):
            await context.downloads.pause(*pair)
        status = "paused"
    return status


async def check_downloads(context: Any, rules: list[dict[str, Any]], snapshot=None) -> dict[str, Any]:
    try:
        summary = await _check_downloads(context, rules, snapshot)
    except Exception:
        active = [rule for rule in rules if rule.get("cleanup_enabled", context.config.get("cleanup_enabled", False))]
        await notify_failure(context, active, "清理检查失败")
        raise
    await notify_cleanup(context, rules, summary)
    return summary
