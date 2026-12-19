# 插件开发指南

本指南的最低兼容主程序版本为 **CineCircuit v1.6.0**。Python 插件使用 `api_version: 2`。如果插件需要本指南之外的能力，请核对目标宿主，再在插件的「关于」中注明最低主程序版本和限制。[SDK v2 参考](reference.md)列出了公开能力和权限。

## 创建最小插件

新建一个独立目录，在其中放入以下文件。将目录内容打包，使 `manifest.json` 位于 ZIP 根目录，或与其他文件一同放在 ZIP 的唯一顶层目录内。

```text
manifest.json
plugin.py
README.md
CHANGELOG.md
```

这个示例定时检查主程序中配置的下载器。只读取下载器列表，只需声明并由管理员授予 `downloader:read`。

```json
{
  "id": "downloader-inventory-example",
  "name": "下载器清单示例",
  "version": "1.0.0",
  "api_version": 2,
  "entrypoint": "plugin:Plugin",
  "permissions": ["downloader:read"],
  "jobs": [
    {"name": "refresh", "interval_seconds": 1800, "timeout_seconds": 30}
  ]
}
```

将下列代码保存为 `plugin.py`。可在安装后的运行记录中查看返回的下载器数量。

```python
import json
from pathlib import Path

from app.modules.plugins import PluginBase, PluginContext, PluginManifest


class Plugin(PluginBase):
    manifest = PluginManifest.from_dict(
        json.loads(Path(__file__).with_name("manifest.json").read_text(encoding="utf-8"))
    )

    async def run(self, context: PluginContext) -> dict:
        downloads = context.sdk.require("downloads")
        configured = await downloads.configurations()
        return {"downloader_count": len(configured.get("items") or [])}
```

- 插件 ID 使用 2–128 个小写字母、数字、点、下划线或连字符，首字符为小写字母或数字。升级沿用相同 ID，插件版本按发布流程维护。
- `entrypoint` 采用 `模块:类名` 格式。入口类继承 `PluginBase`，运行时清单与安装清单保持一致。官方插件的构建器可从入口类生成清单。
- 默认 `run_job(job, context)` 调用 `run(context)`。声明多个作业时，实现 `run_job` 并按 `job.name` 分派。周期任务的 `interval_seconds` 最小为 60 秒，事件任务在 `events` 中列出订阅事件，可用 `manual: false` 关闭该作业的手动入口。

## 配置、权限和生命周期

- 用 `config_schema.fields` 声明表单字段，插件从 `context.config` 读取自己的配置。资源选择使用 `resource_select` 或 `resource_multi_select`。字段上的 `required_capabilities` 是对所选资源能力的筛选，例如下载器资源支持 `add`。
- 密钥字段设置 `secret: true`。常规配置响应会脱敏。插件自己的日志、运行结果和页面响应也应保持脱敏。
- 在清单的 `permissions` 中只声明实际使用的权限。管理员在启用前确认信任和权限，写入、删除、删除文件及公开 HTTP 分别授权。升级引入新权限时，提示管理员重新核对授权。
- 可实现 `on_lifecycle(event, context, previous_version="")` 处理 `install`、`enable`、`disable`、`upgrade` 和 `uninstall`。将持久状态放入插件专用的 SDK 状态空间。重复处理同一事件时，应能识别已经完成的操作。
- 已安装插件的 Python 代码由扩展服务执行。第三方插件仍属于管理员信任的代码，前端模块也在应用同源环境执行。插件业务通过公开 Gateway 访问宿主数据，避免直接访问宿主数据库、队列或进程内部对象。

## 扩展前端

清单可用 `frontend_module` 声明 ZIP 内的相对 JS 路径，例如 `ui/frontend.js`。前端入口导出 `install(sdk)`，通过宿主 SDK 注册页面、编辑器或插件卡片的统计入口。前端 SDK 版本为 2，其版本号和后端能力版本分别判断。

- 独立页面使用 `sdk.registerPage(...)`，插件统计弹窗使用 `sdk.registerContribution(...)` 和 `plugin.statistics` 插槽。
- 插件配置节的编辑器使用 `sdk.registerEditor(...)`，`domain` 为 `plugin`，`key` 为 `<插件ID>:<配置节ID>`。没有注册编辑器的配置节继续由宿主表单渲染。
- 用 `sdk.request("/plugins/<插件ID>/api/<操作>")` 调用插件的 `handle_api(request, context)`。读写权限由宿主根据已安装插件授予的权限检查。
- 停用后默认拒绝页面操作。只需展示历史快照时，可通过 `disabled_read_actions` 显式允许指定 GET 动作，避免在停用状态触发运行、提交任务或写入。

参见[前端 SDK 类型](../../sdk/index.d.ts)和[表单布局约定](../../sdk/FORM_PRESENTATION.md)。

## 安装、验证和发布

1. 打包后在测试实例的「插件库」中离线安装。确认权限并启用，再检查手动运行、定时触发和运行日志。
2. 用目标最低版本复测插件的正常操作和权限不足分支。发布升级前，用旧版安装验证配置保留、权限变化以及新功能的兼容处理。
3. 维护 `README.md` 使用说明和 `CHANGELOG.md` 版本记录。发布前核对两份文档在包内存在，并同步 GitHub 文档路径。[插件发布格式](../plugin-release-format.md)
4. 在线仓库使用 `plugins.json` 列出 `manifest`、GitHub HTTPS 的 `package_url`、`sha256` 和可供直接读取的 `documentation`。仓库清单与 ZIP 中的清单应一致，可参考[仓库索引](../../plugins.json)。

宿主接受最大 25 MiB 的 ZIP、最多 500 个文件、单文件最大 10 MiB、解压总量最大 100 MiB。文件路径使用相对路径，避免 `..`、反斜杠和符号链接。官方插件的构建和测试命令见[仓库 README](../../README.md#开发环境)。
