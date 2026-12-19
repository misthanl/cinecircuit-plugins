# 转移做种

## 支持功能

- 在 qBittorrent 和 Transmission 下载器之间转移做种任务。
- 按标签、分类和目录筛选，支持路径映射、预览和定期执行。
- 目标任务校验完成后可按配置启动。重启后可继续检查待校验任务。

## 使用方法

1. 在 CineCircuit v1.3.5 或更新版本中安装插件，配置不同的源和目标下载器。
2. 设置筛选规则和目录映射。每行填写一组「源目录#目标目录」，例如 `/downloads#/media`。留空时沿用原路径。
3. 预览转移结果，确认后手动执行。需要定时转移时再启用默认关闭的自动任务。

## 注意事项

- 两个下载器须能访问同一份文件。源下载器无法导出种子时，主程序须能读取源种子目录。
- 带「刷流」标签的任务会跳过。跳过校验仅适用于 qBittorrent。
- 删除源任务须等待目标确认完整，操作会保留数据文件。目标已有重复任务时按独立开关处理。

## 开发者与项目

- 维护者：misthanl（CineCircuit 插件库）
- [项目源代码与插件文档](https://github.com/misthanl/cinecircuit-plugins/tree/main/cinecircuit_plugins/torrent_transfer)
