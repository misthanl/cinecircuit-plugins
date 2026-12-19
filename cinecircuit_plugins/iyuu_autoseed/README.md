# IYUU 辅种

## 支持功能

- 查询同源种子，将匹配的辅种任务提交到下载器。
- 支持独立的目标下载器，以及按站点、体积、排除标签和目录筛选任务。
- 校验队列可在重启后继续处理，临时失败的任务支持重试。

## 使用方法

1. 在 CineCircuit v1.3.5 或更新版本中配置 PT 站点和下载器。
2. 安装并启用插件，填写有效的 IYUU Token，选择来源和目标下载器。
3. 设置辅种筛选规则，按需运行一次或开启默认关闭的自动辅种。

## 注意事项

- 带「刷流」标签的任务会跳过。候选文件的相对路径和大小须与来源一致，两个下载器须能访问同一份文件。
- 默认先校验再启动。qBittorrent 可单独设置是否跳过校验、是否启动。
- Token 由主程序加密保存。插件无需填写站点 Cookie、Passkey 或下载器密码。

## 开发者与项目

- 维护者：misthanl（CineCircuit 插件库）
- [项目源代码与插件文档](https://github.com/misthanl/cinecircuit-plugins/tree/main/cinecircuit_plugins/iyuu_autoseed)
