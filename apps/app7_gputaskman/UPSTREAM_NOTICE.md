# 上游开源声明 (Upstream Attribution Notice)

本模块 (`apps/app7_gputaskman`) 集成并汉化了以下开源项目：

- **项目名称**：`gputaskman`
- **作者**：Scott Hanselman (`shanselman`)
- **仓库地址**：https://github.com/shanselman/gputaskman
- **上游版本**：`0.5.0` (`main` 分支)
- **开源协议**：MIT License（详见同目录 [LICENSE](LICENSE)）

## 本仓库改动说明
1. 原封保留 `engine/` 中的 Windows 采集、进程解析、GGUF/LLM 模型与 KV 缓存推导、Host 内存/CPU 采样、快照/录制/汇总/对比分析核心引擎，并保持导出 JSON / JSONL 数据结构与上游完全兼容。
2. 新增 `i18n.py` 提供完整的简体中文翻译、Windows 术语解释、中文帮助文档与中文文本报告格式化器。
3. 移除终端 UI 依赖 (`textual` / `rich`)，基于 `PySide6` + `PySide6-Fluent-Widgets` 与 `dm_ui_core.DMModulePage` 重构为 Windows 11 原生 Fluent 图形界面 (`fluent_page.py` / `widgets.py` / `worker.py` / `app.py`) 并集成至 DM 工具箱。
