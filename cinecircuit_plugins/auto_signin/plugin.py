from __future__ import annotations

import asyncio
import re
from datetime import datetime, timedelta, timezone
from typing import Any

from app.modules.plugins.contracts import (
    PluginApiRequest,
    PluginBase,
    PluginContext,
    PluginEvent,
    PluginManifest,
)
from app.modules.plugins.permissions import PluginPermission


class SiteCheckinPlugin(PluginBase):
    """管理站点签到、登录保持与结果记录。"""

    disabled_read_actions = ("inventory",)

    manifest = PluginManifest(
        entrypoint="plugin:SiteCheckinPlugin",
        id="auto-signin",
        name="站点签到助手",
        version="1.0.9",
        description="自动登录并签到指定 PT 站点。",
        icon="mdi-calendar-check-outline",
        permissions=(
            PluginPermission.SITE_READ,
            PluginPermission.SITE_SIGN_IN,
            PluginPermission.NOTIFICATION_SEND,
        ),
        capabilities=(
            "scheduled_task",
            "plugin_page",
            "statistics_page",
            "site_automation",
        ),
        events=("auto-signin.retry",),
        schedule_seconds=24 * 60 * 60,
        frontend_module="frontend.js",
        config_schema={
            "description_display": "hidden",
            "layout": {"columns": 2, "row_gap": 14, "column_gap": 16},
            "empty_cron_random_window": {"start": "08:00", "end": "21:00"},
            "fields": [
                {
                    "key": "enabled",
                    "input_type": "switch",
                    "label": "启用自动签到",
                    "default": True,
                },
                {
                    "key": "cron",
                    "input_type": "cron",
                    "label": "执行周期",
                    "default": "",
                    "placeholder": "5位cron表达式，留空自动",
                    "icon": "mdi-calendar-clock",
                },
                {
                    "key": "notification_enabled",
                    "input_type": "switch",
                    "label": "发送通知",
                    "default": False,
                },
                {
                    "key": "queue_cnt",
                    "input_type": "number",
                    "label": "并发队列数量",
                    "default": 5,
                    "validation": {"minimum": 1, "maximum": 20},
                },
                {
                    "key": "clean",
                    "input_type": "switch",
                    "label": "下次执行前清理本日缓存",
                    "default": False,
                },
                {
                    "key": "retry_keyword",
                    "input_type": "text",
                    "label": "重试关键词",
                    "default": "超时|timeout|连接|connection|503|502",
                    "placeholder": "匹配后 60 分钟重试一次，留空关闭",
                },
                {
                    "key": "login_sites",
                    "input_type": "resource_multi_select",
                    "resource_kind": "site",
                    "required_capabilities": ["check"],
                    "label": "登录站点",
                    "default": [],
                },
                {
                    "key": "sign_sites",
                    "input_type": "resource_multi_select",
                    "resource_kind": "site",
                    "required_capabilities": ["sign_in"],
                    "label": "签到站点",
                    "default": [],
                },
            ],
        },
    )

    async def run(self, context: PluginContext) -> dict[str, Any]:
        return await self._run(context, None)

    async def on_event(self, event: PluginEvent, context: PluginContext) -> dict[str, Any]:
        if event.type not in self.manifest.events or not event.data.get("retry_at"):
            return {}
        return await self._run(context, event.data)

    async def _run(self, context, retry):
        if not bool(context.config.get("enabled", True)):
            return {
                "status": "disabled",
                "site_count": 0,
                "updated_count": 0,
                "results": [],
            }
        site_ids = self._list(context.config.get("sign_sites"))
        login_ids = self._list(context.config.get("login_sites"))
        semaphore = asyncio.Semaphore(min(20, max(1, int(context.config.get("queue_cnt") or 5))))
        try:
            inventory = await context.sites.configurations()
        except (AttributeError, KeyError, RuntimeError, ValueError):
            inventory = {}
        site_names = {
            str(item["id"]): str(item.get("name") or item["id"])
            for item in inventory.get("items", [])
            if item.get("id")
        }
        unavailable = self._unavailable_sign_sites(inventory)
        login_ids = self._login_ids(inventory, login_ids, site_ids)
        enabled = {str(x["id"]) for x in inventory.get("items", []) if x.get("enabled", True)}
        today = datetime.now().astimezone().date().isoformat()
        if retry is None and context.config.get("clean") is True:
            context.items.clear_once("clean", key_prefix=f"{today}:")
            context.config["clean"] = False
        day = retry["day"] if retry else today
        pattern = str(context.config.get("retry_keyword") or "").strip()
        if retry:
            login_ids, site_ids = self._retry_selection(
                context, retry, today, site_names, enabled, unavailable, login_ids, site_ids, pattern
            )
        results, skipped_count = await self._run_selected(
            context, day, retry, inventory, enabled, unavailable, login_ids, site_ids, semaphore, pattern
        )
        return await self._finish_run(context, retry, day, today, site_names, results, skipped_count, pattern)

    async def _finish_run(self, context, retry, day, today, site_names, results, skipped_count, pattern):
        if retry:
            for row in results:
                row["retry_count"] = 1
        else:
            self._schedule_retry(context, day, results, pattern)
        self._record_results(context, day, site_names, results)
        if retry and day != today:
            # A post-midnight operation belongs to the new site's calendar day too.
            self._record_results(context, today, site_names, results)
        for mode in ("login", "sign"):
            await self._notify_site_results(context, [
                row for row in results if row["mode"] == mode
            ])
        return {
            "site_count": len(results),
            "skipped_count": skipped_count,
            "updated_count": sum(1 for row in results if row.get("ok")),
            "results": results,
        }

    def _retry_selection(
        self, context, retry, today, site_names, enabled, unavailable, login_ids, site_ids, pattern
    ):
        day = retry["day"]
        # Only execute the original failed operations still selected by the user.
        selections = {"login": login_ids, "sign": site_ids}
        work: dict[str, list[str]] = {"login": [], "sign": []}
        for mode, site_id in retry["entries"]:
            saved = self._saved(context, day, mode, site_id)
            if saved.get("retry_at") != retry["retry_at"] or saved.get("ok"):
                continue
            if (site_id not in selections[mode] or site_id not in enabled
                    or (mode == "sign" and site_id in unavailable)
                    or not self._retryable(saved, pattern)
                    or (day != today and self._saved(context, today, mode, site_id))):
                row = dict(saved, status="cancelled", message="已取消重试")
                row.pop("retry_at")
                self._record_results(context, day, site_names, [row])
                continue
            if site_id not in work[mode]:
                work[mode].append(site_id)
        return work["login"], work["sign"]

    async def _run_selected(
        self, context, day, retry, inventory, enabled, unavailable, login_ids, site_ids, semaphore, pattern
    ):
        results = []
        skipped_count = 0
        blocked = {}
        for mode, selected_ids in (("login", login_ids), ("sign", site_ids)):
            pending_ids = []
            for site_id in dict.fromkeys(selected_ids):
                if not retry:
                    if (mode == "sign" and site_id in unavailable) or (
                        "items" in inventory and site_id not in enabled
                    ):
                        skipped_count += 1
                        continue
                    saved = self._saved(context, day, mode, site_id)
                    if saved.get("ok") or saved.get("retry_at") or saved.get("retry_count"):
                        skipped_count += 1
                        continue
                pending_ids.append(site_id)
            batch = await asyncio.gather(*(
                self._execute_site(context, semaphore, site_id, mode)
                for site_id in pending_ids if site_id not in blocked
            ))
            if mode == "login":
                blocked = {
                    row["site_id"]: row for row in batch
                    if self._retryable(row, pattern)
                    and re.search(r"\b50[234]\b|超时|timeout|连接|connection", str(row.get("message") or ""), re.I)
                }
            else:
                batch.extend(dict(blocked[key], mode="sign", deferred_by_login=True)
                             for key in pending_ids if key in blocked)
            results.extend(batch)

        return results, skipped_count

    @staticmethod
    def _record_results(context, today, site_names, batch):
        for row in batch:
            row.setdefault("status", "checked" if row.get("ok") else "failed")
            row["site_name"] = site_names.get(str(row["site_id"]), str(row["site_id"]))
            # Keep one result per site, mode and server-local day so the statistics
            # view can render an actual seven-day history matrix.
            context.items.record(
                f"{today}:{row['mode']}:{row['site_id']}",
                "cancelled" if row.get("status") == "cancelled" else
                "pending" if row.get("retry_at") else "signed" if row.get("ok") else "failed",
                payload={
                    "day": today,
                    "site_id": row["site_id"],
                    "site_name": row["site_name"],
                    "mode": row["mode"],
                },
                result=row,
            )

    @staticmethod
    def _saved(context: PluginContext, today: str, mode: str, site_id: str) -> dict:
        getter = getattr(context.items, "get", None)
        saved = getter(f"{today}:{mode}:{site_id}") if callable(getter) else None
        if not isinstance(saved, dict):
            return {}
        return saved.get("result") or {"ok": saved.get("status") == "signed"}

    @staticmethod
    async def _execute_site(
        context: PluginContext,
        semaphore: asyncio.Semaphore,
        site_id: str,
        mode: str,
    ) -> dict[str, Any]:
        async with semaphore:
            try:
                result = await (
                    context.sites.check(site_id)
                    if mode == "login"
                    else context.sites.sign_in(site_id)
                )
            except Exception as error:
                result = {"ok": False, "status": "failed", "message": str(error)}
            return {**result, "site_id": site_id, "mode": mode}

    @staticmethod
    def _retryable(row, pattern):
        if not pattern or row.get("ok") or row.get("status") in ("unsupported", "unauthorized"):
            return False
        message = str(row.get("message") or "")
        if re.search(r"\b40[134]\b|登录已失效|未登录|cookie.*(?:过期|失效)|不支持", message, re.I):
            return False
        try:
            return bool(re.search(pattern, message, re.I))
        except re.error:
            return False

    def _schedule_retry(self, context, day, results, pattern):
        failed = [row for row in results if self._retryable(row, pattern)]
        if not failed:
            return
        due = (datetime.now(timezone.utc) + timedelta(hours=1)).isoformat()
        data = {"day": day, "retry_at": due,
                "entries": [[row["mode"], row["site_id"]] for row in failed]}
        try:
            queued = context.jobs.schedule_event(
                "auto-signin.retry", data, key=f"retry:{due}",
                delay_seconds=3600, survive_restart=True,
            )
        except (AttributeError, RuntimeError, TypeError, ValueError):
            queued = False
        for row in failed:
            if queued:
                row.update(retry_at=due, retry_count=0)
            else:
                row["message"] = f"{row.get('message', '')}（重试未入队）"

    @staticmethod
    def _login_ids(inventory, login_ids, sign_ids):
        manual = {str(x["id"]) for x in inventory.get("items", [])
                  if x.get("manual_sign_in_url") and "check" in x.get("capabilities", [])}
        return list(dict.fromkeys(login_ids + [key for key in sign_ids if key in manual]))

    @staticmethod
    async def _notify_site_results(context: PluginContext, results: list[dict[str, Any]]) -> None:
        if bool(context.config.get("notification_enabled")) and results:
            sign_rows = [row for row in results if row.get("mode") == "sign"]
            login_rows = [row for row in results if row.get("mode") == "login"]
            summaries = []
            if sign_rows:
                executed = [row for row in sign_rows if not row.get("deferred_by_login")]
                summary = f"签到 {sum(1 for row in executed if row.get('ok'))}/{len(executed)}"
                deferred = len(sign_rows) - len(executed)
                summaries.append(f"{summary}（另有 {deferred} 站待登录检查）" if deferred else summary)
            if login_rows:
                summaries.append(
                    f"登录 {sum(1 for row in login_rows if row.get('ok'))}/{len(login_rows)}"
                )
            details = "\n".join(SiteCheckinPlugin._notification_line(row) for row in results)
            await context.notifications.send(
                f"站点任务完成：{'，'.join(summaries)}",
                details,
                notification_type="plugin",
            )

    @staticmethod
    def _notification_line(row: dict[str, Any]) -> str:
        mode = "登录" if row.get("mode") == "login" else "签到"
        if row.get("retry_count"):
            mode += "重试成功" if row.get("ok") else "重试失败"
        fallback = (
            "登录状态正常"
            if row.get("mode") == "login" and row.get("ok")
            else "签到完成"
            if row.get("ok")
            else "执行失败"
        )
        message = str(row.get("message") or fallback)
        if row.get("retry_at"):
            if message in {"登录请求超时", "签到请求超时", "请求超时"}:
                message = "站点请求超时"
            message += "，待重试"
        elif row.get("deferred_by_login"):
            message = f"登录检查未通过（{message}）"
        return f"{mode}｜{row.get('site_name') or row['site_id']}：{message}"

    @staticmethod
    def _unavailable_sign_sites(inventory: dict[str, Any]) -> set[str]:
        # Older hosts may omit capabilities. Respect an explicit capability list.
        return {
            str(item["id"])
            for item in inventory.get("items", [])
            if item.get("id")
            and isinstance(item.get("capabilities"), (list, tuple))
            and "sign_in" not in item["capabilities"]
        }

    async def handle_api(self, request: PluginApiRequest, context: PluginContext) -> dict[str, Any]:
        if request.action == "inventory" and request.method == "GET":
            sites = await context.sites.configurations()
            unavailable = self._unavailable_sign_sites(sites)
            return {
                **sites,
                "config": dict(context.config),
                "selected": {
                    "sign_sites": [
                        key for key in self._list(context.config.get("sign_sites"))
                        if key not in unavailable
                    ],
                    "login_sites": self._login_ids(
                        sites, self._list(context.config.get("login_sites")),
                        self._list(context.config.get("sign_sites")),
                    ),
                },
                "history": context.items.list(1000),
            }
        if request.action == "site" and request.method == "POST":
            site_id = str(request.payload.get("site_id") or "")
            mode = str(request.payload.get("mode") or "sign")
            if not site_id:
                raise ValueError("未选择站点")
            return await (
                context.sites.check(site_id) if mode == "login" else context.sites.sign_in(site_id)
            )
        raise KeyError("自动签到页面操作不存在")

    @staticmethod
    def _list(value: object) -> list[str]:
        if isinstance(value, list):
            return list(dict.fromkeys(str(item).strip() for item in value if str(item).strip()))
        return list(dict.fromkeys(item for item in re.split(r"[\s,，]+", str(value or "")) if item))


Plugin = SiteCheckinPlugin
PLUGIN = SiteCheckinPlugin
