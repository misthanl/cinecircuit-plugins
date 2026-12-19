# 插件发布格式

同一插件版本只构建一份 ZIP。在线仓库索引和主程序本地插件库都引用这份 ZIP，插件 ID、版本、清单和 SHA-256 保持一致。

- 把 `README.md` 和 `CHANGELOG.md` 放在 `manifest.json` 同一层，文件采用 UTF-8 编码，每份最多 256 KiB。两份文档随 ZIP 发布，供离线查看。
- 在 GitHub 的 `plugins.json` 为每个插件声明 `documentation.readme` 和 `documentation.changelog`。路径相对于同一 GitHub 仓库同一分支或提交的索引文件，例如 `cinecircuit_plugins/example/README.md` 和 `cinecircuit_plugins/example/CHANGELOG.md`。使用相对路径，按需直接读取 Markdown。添加仓库只记录索引地址，查看文档和检查更新只读取索引及文档，确认安装或更新后才下载 ZIP。
- `README.md` 用于「关于」。按顺序写「支持功能」「使用方法」「注意事项」「开发者与项目」，使用二级标题。可按需增加面向用户的专题说明。
- `CHANGELOG.md` 用于「更新记录」。文件标题之后直接列出版本，最新版本在前。正式版本使用 `## vX.Y.Z - YYYY-MM-DD`，按实际变更使用三级标题「新增」「优化」「修复」「升级提示」。每条变更使用列表项。
- 发布时核对 GitHub 直接提供的两份 Markdown 与 ZIP 内的文档逐字节一致，在线仓库和本地插件库收录的 ZIP 的 SHA-256 一致。从插件库分别验证本地来源和在线来源的「关于」与「更新记录」，并验证已安装旧版本能查看新版与历史记录。
