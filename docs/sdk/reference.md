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
