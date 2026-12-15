from typing import Any
import re
from time import time
from urllib.parse import urlsplit
from app.modules.plugins.contracts import PluginBase, PluginManifest, PluginJobSpec
from app.modules.plugins.permissions import PluginPermission as P
from .._shared.seeding import (
    complete,
    excluded,
    labels,
    inventory, target_index, statuses,
    key_for,
    payload_for,
    record,
    error_text,
    due,
    queue,
    check_queue,
    statistics,
    notify,
)
from .schema import schema
from .client import IyuuClient


class IyuuAutoSeedPlugin(PluginBase):
    disabled_read_actions = ("statistics",)

    manifest = PluginManifest(
        id="iyuu-autoseed",
        name="IYUU 辅种",
        version="1.0.4",
        entrypoint="plugin:IyuuAutoSeedPlugin",
        description="通过 IYUU 查找其他站点的同源种子，复用已有数据校验做种。",
        icon="mdi-source-branch",
        api_version=2,
        permissions=(
            P.DOWNLOADER_READ,
            P.DOWNLOADER_ADD,
            P.DOWNLOADER_RECHECK,
            P.DOWNLOADER_RESUME,
            P.SITE_READ,
            P.NOTIFICATION_SEND,
        ),
        capabilities=("scheduled_task", "statistics_page", "site_automation"),
        jobs=(PluginJobSpec(name="reseed", interval_seconds=60, timeout_seconds=3600),),
        config_schema=schema(),
        frontend_module="frontend.js",
    )
    client_factory = IyuuClient

    def caches(self, context):
        return [context.state.scoped("iyuu-" + name) for name in ("success", "error", "permanent")]

    async def run(self, context):
        sdk = context.sdk.require("torrents", min_version=1)
        if context.sdk.require("configuration", min_version=1).consume_switch("clearcache"):
            for scope in self.caches(context):
                scope.clear()
        scan = due(context)
        checking = await check_queue(context, sdk) if context.config.get("enabled") or scan else {}
        if not scan:
            return {"status": "idle", "checking": checking}
        result = await self.reseed(context, sdk)
        await notify(context, "IYUU 辅种", result)
        return {**result, "checking": checking}

    def cache_error(self, context, key):
        scope = context.state.scoped("iyuu-error")
        previous = scope.get(key) or {}
        count = int(previous.get("attempts", 0)) + 1
        scope.set_cache(
            key,
            {"attempts": count, "retry_at": time() + min(3600, 60 * 2 ** min(count - 1, 6))},
            prefix="",
            max_entries=10000,
            max_bytes=4 * 1024**2,
            ttl_seconds=86400,
        )

    async def site_map(self, context, sdk, client):
        descriptors = (await sdk.sites())["items"]
        catalog = (await context.sites.supported_catalog())["items"]
        selected = set(context.config.get("sites") or [])
        result = {}

        def host(value):
            return (urlsplit(value).hostname or "").lower().removeprefix("www.")

        by_domain, conflicts = self._local_site_aliases(catalog, descriptors, selected)
        for remote in client.sites:
            domain = host(remote.get("base_url") or "")
            if domain not in by_domain or domain in conflicts:
                continue
            local, aliases = by_domain[domain]
            template = str(remote.get("download_page") or "")
            parsed = urlsplit(template)
            if parsed.netloc:
                template = (parsed.path + "?" + parsed.query) if host(template) in aliases else ""
            result[str(remote["id"])] = {**local, "download_template": template.lstrip("/")}
        return result

    @staticmethod
    def _local_site_aliases(catalog, descriptors, selected):
        by_site: dict[str, set[str]] = {}
        for resource in catalog:
            by_site.setdefault(resource.get("site_id"), set()).update(
                v.lower().removeprefix("www.") for v in resource.get("domains", [])
            )
        by_domain: dict[str, tuple[dict[str, Any], set[str]]] = {}
        conflicts = set()
        for local in descriptors:
            if not local["enabled"] or (selected and local["id"] not in selected):
                continue
            aliases = {local["host"].lower().removeprefix("www.")} | by_site.get(local["id"], set())
            for alias in aliases:
                if alias:
                    if alias in by_domain and by_domain[alias][0]["id"] != local["id"]:
                        conflicts.add(alias)
                    by_domain.setdefault(alias, (local, aliases))
        return by_domain, conflicts


    async def reseed(self, context, sdk):
        config = context.config
        source_ids = config.get("downloaders") or []
        target = config.get("auto_downloader") or ""
        if not isinstance(source_ids, list) or not source_ids:
            raise ValueError("请选择来源下载器")
        if target and target in source_ids:
            raise ValueError("主辅分离下载器不能同时作为来源下载器")
        client = None
        run: dict[str, Any] = {"seen": set(), "indexes": {}}
        result: dict[str, Any] = {
            "status": "completed",
            "added": 0,
            "skipped": 0,
            "failed": 0,
            "matched": 0,
        }
        for source_id in dict.fromkeys(source_ids):
            try:
                tasks = await inventory(sdk, source_id)
            except Exception:
                result["failed"] += 1
                context.logger.warning("来源下载器清单读取失败，跳过本次来源")
                continue
            candidates = [
                t
                for t in tasks
                if complete(t)
                and not excluded(t, config)
                and float(t.get("size") or 0) >= float(config.get("size") or 0) * 1024**3
            ]
            if not candidates:
                continue
            if client is None:
                client = self.client_factory(config.get("token"))
                await client.initialize()
                site_map = await self.site_map(context, sdk, client)
            for offset in range(0, len(candidates), 200):
                batch = candidates[offset : offset + 200]
                await self.process_batch(
                    context, sdk, client, source_id, target, batch, site_map, result, run
                )
        return result

    async def seed_one(self, context, sdk, source, target, site, seed, result, *, index=None, files=None, blocked=None):
        identity = str(seed["info_hash"]).lower()
        key = key_for(target, identity)
        if blocked is None:
            blocked = self.blocked(context, [key])
        if key in blocked:
            result["skipped"] += 1
            return False
        try:
            existing = index.get(identity) if index is not None else await sdk.inspect(target, identity)
            if existing:
                result["skipped"] += 1
                return True
            exported = await self.matched_torrent(sdk, source, site, seed, identity, files)
            receipt = await self.submit_matched(context, sdk, source, target, site, exported)
            config = context.config
            if receipt["status"] == "already_exists":
                record(context, key, "duplicate", payload_for(source), {"receipt": receipt})
                result["skipped"] += 1
                return True
            skip = bool(config.get("skipverify") and receipt.get("kind") == "qbittorrent")
            await queue(
                context,
                sdk,
                key,
                source,
                receipt,
                auto_start=not skip or config.get("auto_start"),
                skip_checking=skip,
            )
            result["added"] += 1
            return True
        except Exception as error:
            current = context.items.get(key)
            if not current or current["status"] not in ("submitted", "checking", "ready", "attention"):
                record(
                    context,
                    key,
                    "failed",
                    payload_for(source),
                    {"error": error_text(error), "target_hash": identity},
                )
            if current and current["status"] in ("submitted", "checking", "ready", "attention"):
                result["failed"] += 1
                return True
            self.cache_error(context, key)
            result["failed"] += 1

    async def handle_api(self, request, context):
        if request.action == "statistics" and request.method == "GET":
            return await statistics(context)
        if request.action == "clear-cache" and request.method == "POST":
            return {"cleared": sum(scope.clear() for scope in self.caches(context))}
        if request.action == "check" and request.method == "POST":
            return await check_queue(context, context.sdk.require("torrents", min_version=1))
        raise KeyError("不支持的插件操作")

    def blocked(self, context, keys):
        # A completed receipt can outlive a removed download. Verify live presence instead.
        active = statuses(context.items, keys)
        blocked = {key for key, status in active.items() if status in {"submitted", "checking", "ready", "attention"}}
        errors = context.state.scoped("iyuu-error")
        read = getattr(errors, "get_many", None)
        for start in range(0, len(keys), 20):
            part = keys[start:start + 20]
            values = read(part) if callable(read) else {key: errors.get(key) for key in part}
            blocked.update(key for key, value in values.items() if value and value.get("retry_at", 0) > time())
        return blocked

    async def process_batch(self, context, sdk, client, source_id, target, batch, site_map, result, run=None):
        by_hash = {t["hash"].lower(): t for t in batch}
        try:
            matches = await client.query(list(by_hash))
        except Exception as error:
            record(
                context,
                "batch-" + key_for(source_id, list(by_hash)),
                "failed",
                {"name": "IYUU 批量查询"},
                {"error": error_text(error)},
            )
            result["failed"] += len(batch)
            return
        if not isinstance(matches, dict):
            result["failed"] += len(batch)
            return
        run = run or {"seen": set(), "indexes": {}}
        target = target or source_id
        candidates = self._matched_candidates(matches, by_hash, site_map, target, result)
        if not candidates:
            return
        blocked = self.blocked(context, list(dict.fromkeys(row[0] for row in candidates if row[0] not in run["seen"])))
        indexes = run["indexes"]
        hashes = [str(seed["info_hash"]).lower() for key, _, _, seed in candidates
                  if key not in blocked and key not in run["seen"]]
        index = indexes.get(target)
        if index is None and hashes:
            try:
                index = await target_index(sdk, target, hashes)
                if len(set(hashes)) > 240:
                    indexes[target] = index
            except Exception:
                index = None
        files: dict[str, Any] = {}
        attempted = set()
        for key, source, site, seed in candidates:
            attempt = (key, source["hash"], site["id"], str(seed.get("torrent_id")))
            if key in run["seen"] or key in blocked or attempt in attempted:
                result["skipped"] += 1
                continue
            attempted.add(attempt)
            if await self.seed_one(context, sdk, source, target, site, seed, result,
                                   index=index, files=files, blocked=blocked):
                run["seen"].add(key)

    @staticmethod
    def _matched_candidates(matches, by_hash, site_map, target, result):
        candidates = []
        for source_hash, group in matches.items():
            source = by_hash.get(str(source_hash).lower())
            if not source or not isinstance(group, dict):
                continue
            targets = group.get("torrent") or []
            targets = targets if isinstance(targets, list) else [targets]
            for seed in targets:
                if not isinstance(seed, dict):
                    continue
                site = site_map.get(str(seed.get("sid")))
                identity = str(seed.get("info_hash") or "").lower()
                if not site or not re.fullmatch(r"[a-f0-9]{40}", identity):
                    continue
                result["matched"] += 1
                candidates.append((key_for(target, identity), source, site, seed))
        return candidates


    async def matched_torrent(self, sdk, source, site, seed, identity, files=None):
        template = str(site.get("download_template") or "").replace("{}", str(seed["torrent_id"]))
        exported = await sdk.site_torrent(
            site["id"],
            str(seed["torrent_id"]),
            expected_hash=identity,
            detail_path=f"details.php?id={seed['torrent_id']}",
            download_path=template,
        )
        # Exact relative paths and sizes are required before a paused submission.
        def paths(rows):
            entries = {}
            for row in rows:
                name = str(row.get("name") or "")
                size = int(row["size"])
                if not name or name in entries or size < 0:
                    raise ValueError("文件清单无效")
                entries[name] = size
            if not entries:
                raise ValueError("文件清单为空")
            return entries

        key = (source["downloader_id"], source["hash"], source["added_on"])
        if files is None:
            files = {}
        if key not in files:
            original = await sdk.inspect(key[0], key[1], added_on=key[2], include_files=True)
            if not original or not complete(original) or original.get("save_path") != source.get("save_path"):
                raise ValueError("来源任务已变化或不再完整")
            files.clear()  # Candidates for one hash are consecutive; retain only one large manifest.
            files[key] = paths(original.get("files", []))
        if files[key] != paths(exported["files"]):
            raise ValueError("候选种子的文件路径或大小与已有数据不一致")
        return exported

    async def submit_matched(self, context, sdk, source, target, site, exported):
        config = context.config
        tags = labels(config.get("labelsafterseed") or "辅种")
        if config.get("addhosttotag"):
            tags.add(site["name"])
        category = (
            (source.get("category") if config.get("auto_category") else "")
            or config.get("categoryafterseed")
            or ""
        )
        receipt = await sdk.submit(
            target,
            exported["torrent_ref"],
            save_path=source["save_path"],
            tags=sorted(tags),
            category=category,
            skip_checking=bool(config.get("skipverify")),
            reuse_save_path=config.get("reuse_save_path", True),
        )
        return receipt
