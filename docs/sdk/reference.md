# 插件 SDK v2 参考

本文最低兼容主程序版本为 **CineCircuit v1.6.0**，已对照 v1.6.0 和 v1.6.1 的发布源码核实。表中版本是本文给出的最低兼容要求。宿主版本、清单中的 `api_version: 2`、以及各能力的整数版本是三个不同的版本号。

## 获取能力

```python
downloads = context.sdk.require("downloads", min_version=2)
configured = await downloads.configurations()

if context.sdk.has("configuration"):
    configuration = context.sdk.require("configuration")
```

- `require(name, min_version=...)` 校验运行时能力和入口权限。缺少该能力、版本过低或未获授权时会抛出异常。
- `optional(name, min_version=...)` 返回可用入口或 `None`。可选功能应处理能力缺失或未授权，必要功能在运行时给出清晰的错误。
- `catalog()` 返回当前宿主提供的能力、版本、入口权限和可用状态。入口权限通过后，具体方法还会检查该操作的权限。

## 能力与权限

将表中实际需要的权限写入清单的 `permissions`，并由管理员授予。表中的「无额外权限」仍要求插件通过正常安装、信任和启用校验。

| SDK 能力或入口 | 本文最低主程序版本 | 能力版本 | 入口权限和附加权限 |
| --- | --- | --- | --- |
| `resources` 资源目录 | v1.6.0 | 1 | 查询权限按资源种类检查，见下表 |
| `state` 插件私有状态 | v1.6.0 | 1 | 无额外权限，仅当前插件 |
| `jobs` 作业上下文 | v1.6.0 | 1 | 无额外权限，由清单声明作业 |
| `configuration` 一次性配置开关 | v1.6.0 | 1 | 无额外权限，仅可消费自己的已声明开关 |
| `sites` 站点和资源提交 | v1.6.0 | 5 | `site:read`。站点检查、签到加 `site:sign_in`，资源提交到下载器加 `downloader:add` |
| `downloads` 下载任务 | v1.6.0 | 2 | `downloader:read`。添加、暂停、恢复分别加 `downloader:add`、`downloader:pause`、`downloader:resume`。仅删除任务用 `downloader:delete_task`，连同数据文件删除用 `downloader:delete_files` |
| `torrents` 种子清单和操作 | v1.6.0 | 1 | `downloader:read`。导出加 `downloader:export_torrent`，提交加 `downloader:add`，校验加 `downloader:recheck`，恢复和移除分别加 `downloader:resume`、`downloader:delete_task`。读取站点种子另需 `site:read` |
| `media` 媒体发现、搜索和识别辅助 | v1.6.0 | 1 | `media:discover`。使用 `assist_identity` 时还需用户开启对应 AI 场景并配置模型 |
| `media_servers` 媒体服务器 | v1.6.0 | 1 | `media_server:read`。刷新、写入图片、写入元数据分别加 `media_server:refresh`、`media_server:write_images`、`media_server:write_metadata` |
| `media_files` 已记录媒体和媒体文件 | v1.6.0 | 1 | `media_files:read`。读取已记录媒体目录和详情另需 `organizer:history`，写入外挂字幕另需 `media_files:write_sidecar` |
| `subscription_catalog` 和 `subscriptions` | v1.6.0 | 1 | 查询摘要使用 `subscription_catalog` 和 `subscription:read`。创建使用 `subscriptions` 和 `subscription:create`，预检另需 `media:discover` 和 `media_server:read` |
| `storage` 存储 | v1.6.0 | 2 | `storage:read`。复制加 `storage:copy`，读取内容的校验或中转另需 `storage:read_content`，清空回收站另需 `storage:clear_recycle_bin` |
| `notifications` 发送插件通知 | v1.6.0 | 1 | `notification:send`，且插件通知开关和渠道类型筛选均允许 |
| `workflows` 整理、同步和刮削 | v1.6.0 | 1 | 按工作流种类和操作检查，见[工作流](#工作流) |
| `handle_public_api` 公开 HTTP | v1.6.0 | — | `http:public`，且安装已启用、已信任、权限已授予 |

### 资源目录

用 `await context.resources.list(kind)` 读取资源页。通过 `ResourceQuery` 可指定搜索词、能力筛选、`parent_id`、`cursor` 和 `limit`。读取 `next_cursor` 获取下一页。返回项包含 `kind`、`id`、`label`、`capabilities` 和 `metadata`。凭据不会出现在资源元数据里。

| 资源种类 | 所需权限 |
| --- | --- |
| `site` | `site:read` |
| `downloader` | `downloader:read` |
| `media_server` | `media_server:read` |
| `storage`、`storage_directory` | `storage:read`。查询目录时可将存储 ID 用作 `parent_id` |
| `notification_channel` | `notification:send` |

站点资源可以先用 `sites.feed(site_id)` 或 `sites.latest(site_id)` 获取，再用 `sites.dispatch(site_id, resource_id, downloader_id)` 提交。资源 ID 应当作不透明标识。宿主在内部将下载请求交给已配置的下载器。

### 状态与配置

`context.state.scoped("namespace")` 返回当前插件的状态空间。通过 `get` 和 `set` 读写 JSON 值，可设置 `ttl_seconds`。条件更新用 `expected_version`，并从 `get_record` 读取当前版本。每项最多 256 KiB，每个插件最多 10,000 项。

`context.sdk.require("configuration").consume_switch(key)` 原子消费本插件声明的布尔开关。开关为真时，将其设为假并返回 `True`。需要实现「保存后执行一次」时，用返回值判断是否执行。

### 工作流

`context.workflows` 提供 `resources`、`preview`、`submit`、`status`、`history`。异步提交返回任务标识和状态，由宿主队列执行。

| 工作流种类 | 权限前缀 |
| --- | --- |
| `organize` | `organizer` |
| `sync` | `sync` |
| `scrape` | `scrape` |

权限后缀按动作区分。读取资源和任务状态需 `:read`，预演需 `:preview`，普通提交需 `:submit`，历史需 `:history`。整理提交中的移动和删除分别使用 `organizer:move`、`organizer:delete`，全量同步使用 `sync:full`。v1.6.0 至 v1.6.1 的这三个宿主工作流对整任务取消返回不支持。

`context.organizer.history(query="", limit=100)` 是另一项整理历史读取操作，需要 `organizer:history`。已记录本地媒体列表 `context.media_files.recorded_catalog(query="", limit=100, offset=0)` 和详情 `recorded_detail(media_path)` 同时需要 `media_files:read` 与 `organizer:history`，仅访问宿主已记录且获授权的媒体输出。

### 插件通知

声明并获取 `notification:send` 后，调用 `await context.notifications.send(title, text)`。消息归入「插件」类型，渠道需要勾选接收该类型。按 `results` 检查每个渠道的投递结果。

- 通知开关可声明为顶层 `notification_enabled`，字段类型为 `switch`。开关未打开时，发送返回 `skipped: true`。
- 集合型任务可在 `config_schema` 声明 `"notification_control": {"collection": "tasks", "field": "notification_enabled"}`。宿主检查集合中是否存在启用且允许通知的任务。插件在发送时仍需核对本次任务自己的通知开关。

### 公开 HTTP

只有需要接收外部回调的插件才声明 `http:public`。实现 `handle_public_api(request, context)`，使用 `app.modules.plugins.contracts.PluginHttpResponse` 返回状态码、响应头和响应体。入口为 `/plugin-public/<插件ID>/<操作>`，支持 GET、POST、OPTIONS。

由插件验证外部客户端身份、校验输入，并按用途限定操作和返回内容。公开回调不应返回配置密钥或私有数据。

最新开发中的 SDK 能力会在对应主程序正式发布并核对权限之后更新到这里。使用示例见[插件开发指南](development.md)。

## 订阅和整理决策、消息命令（API v2）

宿主在已启用、可信且获得权限的插件中分发声明的决策点。决策在独立的插件扩展进程执行，超时、异常或插件忙时按宿主规则继续，保留此前已收到的有效决策。没有声明这些能力的旧插件可继续使用原清单。

清单示例：

```json
{
  "api_version": 2,
  "permissions": [
    "subscription:policy",
    "organizer:policy",
    "notification:command",
    "subscription:toggle"
  ],
  "required_capabilities": {
    "subscription_hooks": 1,
    "organizer_hooks": 1,
    "notification_commands": 1
  },
  "hooks": [
    "plugin.before_resource_select",
    "plugin.before_resource_submit",
    "plugin.before_resource_download",
    "plugin.subscribe_completion_check",
    "plugin.before_transfer"
  ],
  "commands": [
    {"name": "subscribe_toggle", "description": "切换订阅启停", "category": "订阅"}
  ]
}
```

插件只声明实际使用的钩子和权限。清单未声明的钩子不会调用。钩子收到局部业务快照和 `PluginInteractionContext`，其中包含插件 ID 与自身配置。返回空字典表示同意继续。配置快照可在同一次调用内直接读取，宿主每次调用批量加载目标插件的配置和授权。

| 钩子 | 输入 | 可返回的决策 |
| --- | --- | --- |
| `plugin.before_resource_select` | `subscription`、`missing_episodes`、`candidates`（每批至多 128 条，含稳定资源 key） | `exclude` 为本批 key 数组，`serialize_upgrade` 为 true 时串行提交同一洗版订阅，`deleted_cooldown_seconds` 为 1～86400 时暂时过滤该订阅近期明确删除的获取资源 |
| `plugin.before_resource_submit` | `subscription`、`resource`（含 key、标题、季信息、可用的 info_hash、user_specified） | `cancel: true`、`reason`，跳过当前候选 |
| `plugin.before_resource_download` | 同上 | 同上，在开始外部提交前执行，可阻止一次下载或转存 |
| `plugin.subscribe_completion_check` | `subscription`、`availability`、`tmdb`（可用时包含播出状态与最近、下次播出集的信息） | `cancel: true`、`reason`、`retry_after_seconds`（上限一天，默认 300 秒），保留活动订阅，按既有 5 分钟调度复查 |
| `plugin.before_transfer` | `kind`、`source`、`destination`、`media`（含订阅归属）、`existing`（已读取的云端同名目标快照，可为空） | `cancel: true`、`reason`；`preserve_replacement: true` 请求宿主在满足原覆盖策略时先保留旧云盘普通文件，待新目标校验成功再清理 |

订阅策略钩子针对自动订阅执行。宿主继续执行作品身份、缺集、配置路由和任务去重校验。整理决策适用于有有效订阅关联的自动整理。本地整理已有暂存、校验及回滚流程。远端保留替换仅在目标文件 ID 可确认时执行，失败时尝试恢复旧目标；遇到状态不明确时保留暂存件供核对。插件无需也无法通过钩子传递任意待删除路径。下载前可以阻止提交，旧媒体清理由整理覆盖事务处理。

命令示例：

```python
from app.modules.plugins import PluginBase, PluginInteractionContext

class Plugin(PluginBase):
    # manifest 与 run 按 API v2 约定实现
    async def on_hook(self, name, payload, context: PluginInteractionContext):
        if name == "plugin.subscribe_completion_check" and context.config.get("observe"):
            return {"cancel": True, "reason": "等待播出状态稳定", "retry_after_seconds": 21600}
        return {}

    async def handle_command(self, name, args, actor, context: PluginInteractionContext):
        if name == "subscribe_toggle":
            return {"subscription": {"mode": "toggle", "keyword": args.strip()}}
        return {"text": "未知命令"}
```

命令在 Telegram 或微信已绑定的消息发送者上下文执行。返回 `text` 可正常回复，持有 `subscription:toggle` 权限时允许返回 `subscription`，其中 mode 可取 pause、resume、toggle，keyword 是现有订阅名称或 ID。宿主按发送者权限解析并更新订阅，匹配多项时回复选择列表。命令重名时拒绝执行。已有内置命令名称保留，建议使用 `/subscribe_pause` 与 `/subscribe_resume` 进行明确的启停。

## 下载归属与整理结果

申请 `downloader:read` 后，可使用 `downloads` 能力第 3 版的 `list_tasks(offset=0, limit=100, include_completed=False, include_total=False, subscription_only=False)`。每页最多 200 条。按需设置 `include_total=True` 获取匹配任务总数，部分下载器读取失败时 `total` 为 `null`，通过 `errors` 查看原因。`subscription_only=True` 按已记录的订阅归属查询，独立于下载器的标签。设置 `include_completed=True` 可包含仍在下载器中的已完成任务。

任务字段包含 `subscription_id`、`subscription_acquisition_id`、`source_key`、`source_id`、`season`、`episode`、`season_episode` 和 `source_kind`（`subscription`、`manual`、`unknown`）。归属必须有对应的宿主记录，旧任务缺失有效记录时为 `unknown`。需要长期追踪整理结果时，使用具有 `organizer:history` 权限的 `organizer.history(info_hash=..., downloader_id=..., subscription_id=..., since=..., before_id=..., limit=100)`，其中 `since` 为 Unix 秒，`next_before_id` 为下一页游标，0 表示已读完。成功的整理记录包含其 `id`、源下载器、info hash 与订阅关联。

两种下载器都返回规范化的 `hash`、`downloader_id`、`progress`（百分比）、`added_on`、`completed_on`、`paused`、`errored`、`tags`、`size` 与传输速率。qBittorrent 的 `state` 是原始状态名称，提供 `category` 和 `content_path`；Transmission 的 `state` 是数字状态的字符串表示，`category` 为空，标签合并为逗号分隔字符串。判断下载状态应优先使用宿主规范化的布尔字段与进度。

插件可声明 `download.added`、`download.paused`、`download.resumed`、`download.deleted` 事件，新增归属字段与任务列表一致。宿主产生整理完成事件时同时附带可用的 `organizer_history_id`、`info_hash` 和订阅关联，文件级记录可通过历史接口确认。

## 订阅来源缓存与集数刷新

具有 `subscription:cache_read` 权限的插件，可获取 `subscription_cache` 能力第 1 版。`cache_candidates(source_kind, source_id, offset=0, limit=100)` 读取来源快照中的候选，返回 `saved_at`（Unix 秒）、`ttl_seconds`（默认七天）、`total` 与 `items`。条目包含 `key`、`title`、`subtitle`、`category`、`site_name`、`publish_time`、`season`、`source_instance_id`、`resource_kind`、`media_type`；登录凭据及下载链接不会返回。过期快照返回空条目。`cache_summary(sources=[{"source_kind": "pt", "source_id": "..."}])` 一次读取最多 64 个来源的摘要。省略 `sources` 即按 `offset`、`limit` 分页读取全部缓存来源的摘要，`next_offset` 为 `null` 时读完。成功更新来源缓存时可监听 `plugin.subscription_cache.refreshed`。

自动集数修复可声明 `plugin.subscribe_episodes_refresh`（`subscription_hooks` 第 2 版，权限 `subscription:policy`）。钩子接收 `subscription`、`current_total_episode`、`metadata_total_episode` 和 `scene`。建议增加集数时返回以下格式，宿主会使用现存来源快照重新校验作品、明确的季和集，拒绝无证据的扩大操作。

```json
{"total_episode": 16, "episode_evidence": [{"source_kind": "pt", "source_id": "site-id", "key": "resource-key"}]}
```

手动设定总集数的订阅保留其配置。保存集数变化后可监听 `subscribe.episodes_refreshed`（`subscription:read`），事件包含订阅 ID、前后总集数、媒体来源、季和 `scene`，其中 `manual_edit` 表示手动修改，`metadata_refresh` 表示元数据修复。

## 插件通知模板

`notifications` 能力第 3 版允许插件的 API v2 清单声明 `notice_templates`，每项含 `name`、`label`、`title`、`text` 和自定义 `variables`。拥有 `notification:send` 权限的插件通过 `send(title, text, notice_type=..., template_vars=..., mediainfo=..., torrentinfo=..., meta=..., extra_fields=..., diagnostic=..., link=..., rich_text=True)` 使用已声明的模板。用户可在通知模板设置中编辑，模板使用宿主原有的受限 Jinja 语法。富文本支持常见的加粗、斜体、下划线、删除线、代码与换行标记，其余内容转义。宿主提供普通文本回退，Telegram 按渠道字数限制分段。订阅详情链接可使用 `/subscriptions?focus=<订阅ID>`，配置公网地址后可从外部通知直接打开。插件通知渠道收到的消息可选含 `structured`（`notice_type`、`fields`）及 `rich_text`。

## 静态资源与插件状态

清单中的 `frontend_assets` 是随 `frontend_module` 一起发布的相对路径数组，最多 256 项。支持 JS、CSS、字体和常见图片资源，单文件最多 16 MiB，总计最多 64 MiB。前端入口可用相对 URL 加载同一版本的资源；禁止路径越界和访问未声明文件。前端资源的版本 URL 由宿主生成，适用于静态公开内容。

`state` 第 2 版沿用插件 ID、namespace、TTL 与版本机制。`set_json(key, value, ttl_seconds=0, expected_version=None)` 支持单项最多 2 MiB 的 JSON，大项总量最多 64 MiB。`get_many(keys, max_bytes=...)` 最多 200 项且合计最多 5 MiB，`delete_prefix(prefix, limit=200)` 每次最多删除 500 项，`usage()` 提供插件的条目数和字节数。现有 `set` 保留 256 KiB 单项限制。

`configuration` 第 2 版的 `consume_switch(key)` 原子消费自身清单声明的一次性开关，成功后同步更新本次执行的 `context.config`，重复消费返回 `False`。
