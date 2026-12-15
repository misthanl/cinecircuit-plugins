"""Plugin-owned transfer observations and execution history, using SDK gateways."""

from typing import Any

from hashlib import sha256
from math import isfinite
from time import time
from uuid import uuid4

from app.modules.plugins.contracts import PluginStateConflict

from .ownership import same_generation
from .task_labels import brush_tagged, tagged_downloads


def number(value):
    try:
        result = float(value)
        return result if isfinite(result) and result >= 0 else None
    except (TypeError, ValueError):
        return None


def identity(receipt):
    values = [
        receipt.get(key) for key in ("downloader_id", "hash", "task_added_on", "ownership_tag")
    ]
    return sha256(str(values).encode()).hexdigest()


def ledger(context):
    state = getattr(context, "state", None)
    return state.scoped("brush-transfer-observations") if state is not None else None


def capture(context, receipt, task):
    """Keep high-water counters per verified torrent generation, before cleanup."""
    scope = ledger(context)
    values = {
        "uploaded": number(task.get("uploaded_bytes")),
        "downloaded": number(task.get("downloaded")),
    }
    if scope is None:
        return values
    key = identity(receipt)
    for _ in range(3):
        record = scope.get_record(key) if callable(getattr(scope, "get_record", None)) else None
        previous = (record["value"] if record else
                    {} if callable(getattr(scope, "get_record", None)) else scope.get(key, {})) or {}
        merged = {
            field: max(filter(lambda v: v is not None, [previous.get(field), value]), default=None)
            for field, value in values.items()
        }
        if merged == previous:
            return merged
        try:
            options = (
                {"expected_version": record["version"] if record else 0}
                if callable(getattr(scope, "get_record", None))
                else {}
            )
            scope.set(key, merged, **options)
            return merged
        except PluginStateConflict:
            continue
    raise ValueError("统计快照写入冲突，请稍后重试")


def record_execution(
    context, task, *, added=0, matched=0, skipped=0, failed=0, cleaned=0, reason="成功"
):
    if not callable(getattr(context.items, "record", None)):
        return
    context.items.record(
        f"brush-execution:{uuid4().hex}",
        "execution",
        payload={
            "task_id": str(task["id"]),
            "name": task.get("name") or "未命名刷流任务",
            "site_id": task.get("site_id", ""),
        },
        result={
            "timestamp": time(),
            "added": added,
            "matched": matched,
            "skipped": skipped,
            "failed": failed,
            "cleaned": cleaned,
            "reason": reason,
        },
    )


def records(context):
    rows: list[dict[str, Any]] = []
    read = getattr(context.items, "active_page", None)
    if callable(read):
        while True:
            page = read(["added", "paused", "deleted", "missing"], rows[-1]["id"] if rows else 0)
            rows.extend(page)
            if len(page) < 500:
                return rows
    for status in ("added", "paused", "deleted", "missing"):
        offset = 0
        while True:
            page = context.items.list(500, offset=offset, status=status)
            rows.extend(page)
            if len(page) < 500:
                break
            offset += len(page)
    return rows


def _task_row(task):
    return {
        "id": task["id"],
        "name": task.get("name") or "未命名刷流任务",
        "site_id": task.get("site_id", ""),
        "downloader_id": task.get("downloader_id", ""),
        "enabled": task.get("enabled", True),
        "seeding_limit_gib": task.get("seeding_limit_gib", 0),
        "cron": task.get("cron", ""),
        "interval_minutes": task.get("interval_minutes", 10),
        "download_count": 0,
        "seed_count": 0,
        "upload_speed": 0,
        "download_speed": 0,
        "size": 0,
        "uploaded": 0,
        "downloaded": 0,
        "available": True,
        "history_complete": True,
    }


def _add_counters(row, counters):
    for key in ("uploaded", "downloaded"):
        value = counters.get(key)
        if value is None:
            row["history_complete"] = False
        else:
            row[key] += value


def _live(row, task):
    complete = number(task.get("progress"))
    if not task.get("paused") and complete is not None:
        row["seed_count" if complete >= 100 else "download_count"] += 1
    for key in ("upload_speed", "download_speed", "size"):
        value = number(task.get(key))
        if value is None:
            row["available"] = False
        else:
            row[key] += value


def _verified(receipt, task):
    return (
        str(task.get("hash", "")).casefold() == str(receipt.get("hash", "")).casefold()
        and brush_tagged(task)
        and task.get("downloader_id") == receipt.get("downloader_id")
        and same_generation(receipt, task)
    )


async def _observe(context, record, row, current, saved=None):
    receipt = record["result"]
    scope = ledger(context)
    counters = saved
    if record.get("status") in {"added", "paused"}:
        try:
            task = current.get((str(receipt["downloader_id"]), str(receipt["hash"]).casefold()))
            if task is not None and _verified(receipt, task):
                if not getattr(scope, "merge_counters", None) or saved is None:
                    counters = capture(context, receipt, task)
                _live(row, task)
        except Exception:
            row["available"] = False
    if counters is None:
        counters = scope.get(identity(receipt), {}) if scope is not None else {}
    _add_counters(row, counters or {})


def _read_counters(group, current, scope, read, rows):
    merge = getattr(scope, "merge_counters", None)
    updates = {}
    keys = []
    for item in group:
        receipt = item.get("result") or {}
        key = identity(receipt)
        task = current.get((str(receipt.get("downloader_id")), str(receipt.get("hash")).casefold()))
        if (callable(merge) and item.get("status") in {"added", "paused"} and task
                and receipt.get("ownership_verified") and _verified(receipt, task)):
            updates[key] = {"uploaded": number(task.get("uploaded_bytes")), "downloaded": number(task.get("downloaded"))}
        else:
            keys.append(key)
    counters = read(keys) if keys else {}
    if updates:
        persisted = None
        if callable(merge):
            try:
                persisted = merge(updates)
            except Exception:
                pass
        if persisted is None:
            persisted = read(list(updates))
            for item_row in rows.values():
                item_row["available"] = False
        counters.update(persisted)
    return counters


async def build_statistics(context, tasks, *, live=True):
    available = live
    try:
        current = await tagged_downloads(context) if live else {}
    except Exception:
        current, available = {}, False
    rows = {str(task["id"]): _task_row(task) for task in tasks}
    if not available:
        for row in rows.values():
            row["available"] = False
    seen = set()
    history = [
        {**(r.get("payload") or {}), **(r.get("result") or {}), "id": r.get("item_key", "")}
        for r in context.items.list(200, status="execution")
    ]
    scope = ledger(context)
    read = getattr(scope, "get_many", None)
    history_rows = records(context)
    counters: dict[str, Any] = {}
    for i, record in enumerate(history_rows):
        if i % 20 == 0 and callable(read):
            counters = _read_counters(history_rows[i:i + 20], current, scope, read, rows)
        receipt = record.get("result") or {}
        task_id = str(receipt.get("brush_task_id") or "")
        if not receipt.get("ownership_verified") or not all(
            receipt.get(k) for k in ("hash", "downloader_id", "task_added_on")
        ):
            continue
        key = identity(receipt)
        if key in seen:
            continue
        seen.add(key)
        if task_id not in rows:
            rows[task_id] = _task_row(
                {
                    "id": task_id,
                    "name": receipt.get("brush_task_name") or "已移除任务",
                    "enabled": False,
                    "site_id": receipt.get("brush_site_id", ""),
                }
            )
            rows[task_id]["removed"] = True
        await _observe(context, record, rows[task_id], current, counters.get(key, {}) if callable(read) else None)
    return {
        "tasks": list(rows.values()),
        "history": sorted(history, key=lambda row: row.get("timestamp", 0), reverse=True)[:200],
        "updated_at": time(),
        "enabled": live and context.config.get("enabled", True),
    }
