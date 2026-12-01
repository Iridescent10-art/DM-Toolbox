# DM-Toolbox Win11 Fluent UI 全量重构规范 (`AGENT_UI_REFACTOR.md`)

本文件记录 DM-Toolbox 升级为 Windows 11 原生 Fluent Design 风格（“窗口合一、代码分离”单主窗体 + 左侧导航栏架构）的硬性规范与分阶段验收标准。

---

## 一、核心红线（绝对不可违反）

1. **禁止修改原生引导器**：严禁修改 `DMBOX.cs`、`DMBOX.exe`、`DMBOX.manifest`。
2. **禁止破坏任何业务逻辑**：
   - 硬件全层级驱动模拟（`app1_hardware`）
   - DLL 代理槽位隔离（`dxgi.dll` 归属 DLSS 5，多帧生成避让至 `version.dll` / `winmm.dll`）
   - 模式 B 自动回退恢复
   - `QFileSystemWatcher` 双向实时同步（400ms 防抖与抑制自循环）
   - RHI 智能测速更新
   - PE 依赖自愈引擎
   - 离线挂钩模式控制台
   - `%APPDATA%/ToolboxMaster/` 存储规范
3. **依赖红线**：仅安装 `PySide6-Fluent-Widgets` 基础版（`pip install PySide6-Fluent-Widgets`），严禁安装 `[full]` 版本（避免拉入 `scipy`/`colorthief` 破坏 Python 3.14 绿色运行时或导致体积暴涨）。
4. **目录隔离**：保持 `apps/appX_*/` 分离式目录结构，不将业务代码揉进单个文件。

---

## 二、硬性视觉规范（Anti-Slop 铁律）

1. **禁止手写卡片/按钮/边框/标题栏 QSS**：所有控件强制使用 `qfluentwidgets` 原生组件：
   - 窗口与容器：`FluentWindow`、`SmoothScrollArea`、`SimpleCardWidget`、`HeaderCardWidget`、`ElevatedCardWidget`
   - 设置卡片：`SettingCardGroup`、`PushSettingCard`、`SwitchSettingCard`、`ComboBoxSettingCard`、`PrimaryPushSettingCard`、`ExpandGroupSettingCard`
   - 交互控件：`PrimaryPushButton`、`PushButton`、`TransparentToolButton`、`SwitchButton`、`ComboBox`、`LineEdit`、`SearchLineEdit`、`Pivot` / `SegmentedWidget`、`TableWidget`
   - 反馈与排版：`InfoBar`、`MessageBox`、`StateToolTip`、`InfoBadge`、`TitleLabel`、`SubtitleLabel`、`BodyLabel`、`CaptionLabel`
2. **默认移除二次元背景大图**：主窗口默认启用 Win11 原生 Mica 材质（`setMicaEffectEnabled(True)`，Win10 自动优雅降级为 Fluent 纯色深/浅底），严禁在卡片后铺设高噪音图片。
3. **单强调色克制配色与主题同步**：
   - 全局仅通过 `setThemeColor()` 设置 1 个主强调色（沿用 `app5_jxr` 的浅绿色系，例如 `#2EC27E`，优先复用仓库中现有颜色常量）。
   - 删除卡片上花哨的彩色渐变状态胶囊，统一改用 Fluent 原生 `InfoBadge` 或 `CaptionLabel`。
   - 深/浅/跟随系统主题统一通过 `setTheme()` 控制，切换时同步写入 `app5_jxr` 的 `settings.json`，严禁在控件中残留硬编码前景/背景色导致明暗切换后出现白底白字或黑底黑字。
4. **统一留白与透明滚动区**：
   - 页面边距统一 `(36, 20, 36, 36)`，区块间距 `16~24px`，卡片内边距 `16~20px`，控件间距 `8~12px`。
   - 所有 `SmoothScrollArea` 及其内部容器必须启用透明背景（`enableTransparentBackground()`），杜绝深灰/纯白内框色块。
   - 每个页面顶部统一使用标准页头组件 `DMPageHeader`：左侧 `TitleLabel` + 一行 `CaptionLabel`，右侧最多放 1~2 个页面级高频操作按钮。
5. **原生窗口行为**：由 `FluentWindow` 原生接管 Win11 圆角、原生缩放边框与 Snap Layouts 分屏菜单，新窗口不再使用旧的手写 `DMSizeGrip` 和重复的 DWM 裁剪补丁。

---

## 三、左侧导航栏与各页面布局规范

主窗体 `launcher/main.py` 继承 `FluentWindow`，左侧 `NavigationInterface` 结构如下：

### 顶部主导航区（TOP）
1. **概览主页 (`home_page`)** — `FIF.HOME`
   - 展示物理 CPU/GPU 检测摘要、各模块当前状态快览与简洁功能卡片（点击直接 `switchTo` 对应侧边栏页面，不弹旧窗口）。
2. **DLSS 多帧生成 (`mfg_page`)** -> `app2_mfg` — `FIF.SPEED_HIGH`
   - 保留完整游戏库选择/管理、三核心架构（模式 C / 模式 A / 模式 B）与智能优选、显卡自适应模型矩阵（Model M / K 等）、ReShade/DLSS 5 避让锁、RHI 测速同步及 `QFileSystemWatcher` 双向同步；用 `Pivot`/`SegmentedWidget` + `SettingCardGroup` 清晰组织。
3. **DLSS 5 神经重构 (`dlss5_page`)** -> `app6_dlss5` — `FIF.DEVELOPER_TOOLS`
   - 保留与 `app2_mfg` 的游戏库共享及状态联动、双底座切换（SF PLUS / DLSS5 NR Dev）、离线挂钩模式控制台、显存与面部重构预设、PE 依赖自愈及无损还原。
4. **全硬件配置大师 (`hardware_page`)** -> `app1_hardware` — `FIF.ROBOT`
   - 用页面内 `Pivot`/`SegmentedWidget` 分隔「总览 / CPU / GPU / 主板 BIOS / 内存 / 硬盘」等板块，完整保留每板块单独即时生效入口、长型号不裁切显示与悬浮 `ToolTip`、以及一键保存/无损还原。
5. **Auto HDR 管理器 (`autohdr_page`)** -> `app3_autohdr` — `FIF.BRIGHTNESS`
   - 使用 `SearchLineEdit` + Fluent 列表/表格与 `SwitchSettingCard`/`ComboBox` 管理已检测游戏及 10-bit/8-bit Auto HDR 配置。
6. **超分与插帧指示器 (`indicator_page`)** -> `app4_dlss` — `FIF.VIEW`
   - 使用 `SettingCardGroup` + `SwitchSettingCard` 重排 4 大独立分项开关与一键总控，并附上干净的刷新率速查指南卡片。
7. **JXR HDR 转换器 (`jxr_page`)** -> `app5_jxr` — `FIF.PHOTO`
   - 保留外部独立进程 `JxrConverter.exe` 启动方式与原始图标，设计为极简 Fluent 落地页：支持拖拽 `.jxr` 文件/文件夹直接传参启动、一键打开程序、显示同步后的主题状态。

### 底部固定区（BOTTOM）
- **明暗主题快捷切换按钮**（直接切换 Dark/Light，不占用路由页）。
- **数据与设置 (`settings_page`)** — `FIF.SETTING`
  - 收拢原主页顶栏与底栏所有全局功能：缓存占用统计与「打开数据中心」（`%APPDATA%/ToolboxMaster/`）、智能测速优选与「检查更新」、「还原与清理」（先统一调用已加载页面 `cleanup()` 释放句柄与监听，再清缓存并从 `defaults/` 还原）、外观设置（跟随系统/浅色/深色）、关于与开源致谢/反作弊免责声明。

---

## 四、分离式页面架构约束

在 `dm_ui_core.py` 中实现 `DMModulePage(SmoothScrollArea)` 统一基类与 `DMPageHeader`：
- 强制接收唯一 `page_id` 并调用 `setObjectName(page_id)`。
- 实现懒加载生命周期：`ensure_initialized()`、`init_ui()`、`init_data()`、`on_page_entered()`、`on_page_left()`、`cleanup()`。
- 主窗体启动时仅构造轻量壳，在 `stackedWidget.currentChanged` 切入时才触发 `on_page_entered()`，保证秒开。
- 耗时 I/O、硬件探针、磁盘扫描、注入/还原、GitHub 节点测速必须放在后台线程（`QThread`/`QRunnable`），主线程仅通过信号更新 `StateToolTip` / `InfoBar`。
- 每个模块仍保留独立的 `if __name__ == "__main__":` 调试入口（用极简 `FluentWindow` 包裹运行）。

---

## 五、分阶段推进记录

- **Phase 0**：检查 Python 环境及 `build_installer.py`，安装 `PySide6-Fluent-Widgets` 基础版，同步打包脚本依赖配置，确认兼容后提交。
- **Phase 1**：重构 `dm_ui_core.py` 与主壳 `launcher/main.py`，完成完整侧边栏框架、`home_page` 与 `settings_page`，验证可正常启动后提交。
- **Phase 2**：完整迁移 `app4_dlss`、`app3_autohdr` 和 `app5_jxr` 为 `DMModulePage` 并接入侧边栏，提交。
- **Phase 3**：完整迁移 `app1_hardware`、`app2_mfg`、`app6_dlss5` 为 `DMModulePage` 并接入侧边栏，核对双模块联动与 `QFileSystemWatcher` 释放逻辑，提交。
- **Phase 4**：全仓库硬编码颜色/QSS 审计、运行 `tests/` 全部 `pytest` 测试并修复回归、执行 `QT_QPA_PLATFORM=offscreen` 全 8 页无头 UI 冒烟测试、最终核查 `build_installer.py` / `一键打包制作安装包.bat`，提交并汇总报告。
