<div align="center">

<img src="common/assets/app_icon.png" alt="DM-Toolbox Logo" width="96" height="96">

# DM-Toolbox (DM工具箱)

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="common/assets/preview_main_dark.png">
  <source media="(prefers-color-scheme: light)" srcset="common/assets/preview_main_light.png">
  <img alt="DM-Toolbox" src="common/assets/preview_main.png">
</picture>

**一站式全能硬件深度定制、游戏多帧生成补丁、Auto HDR 画质增强、DLSS 5 神经重构与 HDR 图像工作台**

[![Platform](https://img.shields.io/badge/Platform-Windows%2010%20%2F%2011-blue.svg)](https://microsoft.com)
[![Python](https://img.shields.io/badge/Python-3.14+-green.svg)](https://python.org)
[![Qt](https://img.shields.io/badge/GUI-PySide6%20%2F%20Fluent%20Design%20(Win11)-orange.svg)](https://www.qt.io)
[![Release](https://img.shields.io/badge/Release-v4.3.0-brightgreen.svg)](https://github.com/Iridescent10-art/DM-Toolbox/releases)

</div>

---

## 🌟 核心功能一览

`DM-Toolbox` v4.0 全面重构为 **Windows 11 原生 `FluentWindow` 单窗体一体化架构（基于 `PySide6-Fluent-Widgets` + `common/dm_ui_core.py`）**：
- **Win11 原生 Mica / 4K 预置毛玻璃质感与统一弹窗引擎 (`DMMessageBoxBase` / `DMGlassDialog`)**：主启动器、全部 6 个模块页及弹窗采用壁纸背景透传与深浅色自适应高对比度毛玻璃蒙版，标题栏交互提示自动避让系统控制按钮；
- **全平台 DPI 与跨页主题实时同步**：统一启用 `PassThrough` 高 DPI 缩放策略与 `SegmentedWidget` 双向同步，日间 / 夜间模式与壁纸模糊/遮罩设置跨页面实时生效；
- **多镜像并发测速与侧边栏更新徽章 (`app_updater.py`)**：内置并发节点测速徽章与一键增量/完整包更新选择，侧边导航实时展示待更新提示徽章。

### 1. 🛠️ 全硬件配置大师 (`app1_hardware`)
- **原生 Fluent 模块页 (`DMModulePage`)**：完整迁移为流畅直观的多分段式 Win11 卡片界面，支持游戏客户端检测与长型号悬浮提示。
- **板块单独设置即时生效**：支持对 **CPU 处理器、独立显卡、主板 BIOS、内存 DDR5、硬盘存储** 每个板块进行**单独设置与即时生效**，无需全盘重写，并支持一键备份与无损还原官方硬件配置。
- **全层级驱动模拟覆盖**：穿透覆盖 DirectX Adapter GUID、`Control\Video`、`Enum\PCI` 硬件总线、Windows Class 注册表、BIOS 及 WMI 查询。

<div align="center">

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="common/assets/preview_hardware_dark.png">
  <source media="(prefers-color-scheme: light)" srcset="common/assets/preview_hardware_light.png">
  <img alt="全硬件配置大师" src="common/assets/preview_hardware.png">
</picture>

</div>

### 2. ⚡ DLSS 多帧生成补丁 (`app2_mfg`)

<div align="center">

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="common/assets/preview_mfg_dark.png">
  <source media="(prefers-color-scheme: light)" srcset="common/assets/preview_mfg_light.png">
  <img alt="DLSS 多帧生成补丁" src="common/assets/preview_mfg.png">
</picture>

</div>

- **DLSS Swapper 风格 2:3 海报墙与双注入详情弹窗**：统一整合游戏扫描、拖拽添加（`.exe` / 主目录 / `.lnk`）与双栏详情弹窗；注入/还原全部异步后台执行并带进度条反馈与异常自动回滚保护。
- **四核心插帧架构 (20/30 系原生首选 · 40/50 系原生解锁 · 全显卡跨卡转译 · ReShade 插件)**：
  - **🔥 模式 C (`dlssg_for_sm86` 原生插帧 · `0.4.3-bugfix2` · RTX 20/30 系首选推荐)**：专为 NVIDIA Turing / Ampere 深度研发的原生 DLSS-G 插帧核心！不挂钩 `IDXGISwapChain::Present`，天生具备与 DLSS 5（ReShade 6.9.1）零冲突共存基因，出厂默认 Model C / 3X~4X 低开销调优，严格三件套安全注入。
  - **模式 A (`dashdogy / MFG-Unlocker` · `v1.8.2`)**：原生支持 NVIDIA RTX 40 / 50 全系列显卡与独立 `XeMFG`（收拢于 `RTXMFG-XeSS/`），支持 2X / 3X / 4X / 6X / Dynamic 倍率（`Backspace` 呼出菜单）。
  - **模式 B (`OptiScaler` 跨架构转译 · `nightly-20261229`)**：将游戏内原生 DLSS 桥接至 Intel XeFG / AMD FSR 3.1，支持全显卡架构，并在详情弹窗与预设弹窗支持独立快捷键热读写（默认 `Insert`）。
  - **模式 D (`MFGAdaUnlock-RenoDX` · `2.1.1`)**：通过 `renodx-mfgunlock.addon64` 与 ReShade 底座共享 `dxgi.dll`，在共存状态下实现顺畅的多帧解锁协同。
- **重构 Fluent 2 双栏参数预设弹窗 (`OptiScalerPresetDialog`) & 一键云端全量同步**：
  - 全透明毛玻璃卡片 + 双栏紧凑表单，支持四引擎模式实时切换、INI 正反向双向监听同步，以及多通道组件一键检查与并发测速同步。

> [!WARNING]
> **反作弊与多人联机安全须知 (Anti-Cheat Warning)**：
> 多帧生成与跨架构转译补丁通过向游戏根目录植入代理动态库（如 `dxgi.dll`、`version.dll`、`winmm.dll` 等）来拦截图形 API 并调度插帧管线。**严禁在任何配备在线反作弊系统（如 EAC、BattlEye、Vanguard、Ricochet、ACE、VAC 等）的多人联机或竞技网游中使用！** 反作弊程序极易将 DLL 注入与函数拦截识别为未授权第三方外挂，可能导致账号被封禁。本项目仅供单机离线游戏与图形技术研究交流，**若在反作弊环境中使用造成封号，所有后果由使用者自行承担！**

### 3. 🌈 Windows Auto HDR 管理器 (`app3_autohdr`)
- **强制全局高动态范围**：解决部分 DirectX 11/12 游戏因未获微软认证而无法开启 Auto HDR 的问题。
- **自动游戏检测与配置**：智能识别系统中已安装的兼容游戏，一键配置 10-bit / 8-bit 高精度颜色映射。

### 4. 🔍 全架构超分与插帧水印指示器 (`app4_dlss`) (v1.2.0 重构升级)
- **4 大独立分项与一键总控**：
  1. `🟢 NVIDIA DLSS 官方超分水印`：注册表底层 `ShowDlssIndicator=1024`，左下角显示 DLSS 版本、渲染分辨率与 Preset 档位；
  2. `🔵 OptiScaler 性能叠加`：写入游戏 `OptiScaler.ini` 的 `[Menu] ShowFps`，在屏幕左上角显示当前超分引擎、渲染→输出分辨率与实时帧率；
  3. `⚡ 帧生成 Full 叠加`：将 OptiScaler 叠加升级为 `FpsOverlayType=4`，显示实时/插帧后双 FPS、FG 管线与 Reflex 延迟，用双 FPS 比值即可判断 2X / 3X / 4X；
  4. `📊 ReShade 帧率监控`：写入游戏 `ReShade.ini` 的 `[OVERLAY] ShowFPS / ShowFrameTime`（需已安装 ReShade 底座）。
- **全架构超分与插帧刷新率速查指南**：包含 2X (120Hz~144Hz)、3X (165Hz~180Hz)、4X~6X (240Hz~360Hz) 刷新率匹配防撕裂最佳实践。

### 5. 🖼️ JXR HDR 内置原生工作台 (`app5_jxr`)
- **内置 Fluent 转换工作台 (`apps/app5_jxr/fluent_page.py` & `engine.py`)**：通过 `ctypes` 直接调用内置 `JxrNative.dll` 原生动态库在工具箱内部完成高性能转换，无需再启动独立外部窗口。
- 把 Windows HDR 截图（JPEG XR / `.jxr`）批量转换为 **Ultra HDR JPEG** 或 **SDR PNG**，支持拖拽文件/文件夹、3:2 紧凑双栏布局、High-DPI `PassThrough` 与后台并发队列。
- 支持 `libultrahdr` / `ACES` / `BT.2446` 三种 Tone Mapping、JPEG 质量 60–100、峰值亮度自动/预设/自定义、EXIF/XMP 元数据透传。

### 6. 🧠 DLSS 5 神经重构注入器 (`app6_dlss5`)

<div align="center">

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="common/assets/preview_dlss5_dark.png">
  <source media="(prefers-color-scheme: light)" srcset="common/assets/preview_dlss5_light.png">
  <img alt="DLSS 5 神经重构注入器" src="common/assets/preview_dlss5.png">
</picture>

</div>

- **三底座自由切换与 5 通道云端更新**：
  - **模式 A = SF PLUS `4.2.0`** 原生底座（`renodx-dlss.addon64` + `ShortFusePlus-Panel.addon64` + `nvngx_dlssnr.dll` + `nvngx_dlssnr_real.dll`）；
  - **模式 B = DLSS5 NR `v15.6.84`** 扩展底座（`dlss5-nr.addon64` + `dlss5-nr.addon32` + `dlss5-nr-host` 宿主）；
  - **模式 C = GITC Uplift `2.1.0`** 全 API 底座（`gitc-uplift.addon64` / `.addon32` + `gitc-uplift-helper64.exe`）。
  - 云端同步页全面扩展为 5 大独立更新通道（3 套底座 + RTX 50 / RTX 20·30·40 双架构 `nvngx_dlssnr.dll` `310.9.16`），支持一键全量更新与本地导入。
- **纯 Python PE 图形接口探针 + 代理槽位隔离 (`graphics_probe.py`)**：
  - 通过纯 Python `struct` 解析游戏 `.exe` PE 头（64 位 / 32 位）与静态/延迟导入表，自动识别 **DXGI (DX12/11/10)、DirectX 9、DirectX 8、DirectDraw、OpenGL、Vulkan**；
  - 严格隔离 ReShade 与 OptiScaler 代理白名单（ReShade 严禁选用 `winmm.dll` / `version.dll` 防 `0xC0000139` 闪退），更换代理重装自动清理旧代理 DLL 杜绝双代理冲突，并内置 `?` 速查浮窗提示排查顺序。
- **ReShade + OptiScaler 面板快捷键免重装直改 (`INI` 热读写)**：
  - 详情弹窗内提供独立胶囊单选行，保留原配置与注释实时写回 `ReShade.ini` (`[INPUT] KeyOverlay=<VK>,0,0,0`) 与 `OptiScaler.ini` (`[Menu] ShortcutKey=<VK>`)，未注入前保存偏好，打开弹窗自动反向回显生效键位。
- **架构自适应运行库与与多帧生成平滑共存**：自动匹配 RTX 20/30/40 与 RTX 50 `nvngx_dlssnr.dll` 运行库；完善《极限竞速：地平线 6》等游戏的双注入共存保护与无损还原自愈引擎。

### 7. 📊 GPU 任务管理器 (`app7_gputaskman`)
- **汉化集成自开源项目 [`shanselman/gputaskman`](https://github.com/shanselman/gputaskman) (MIT License)**：基于 PySide6-Fluent-Widgets 原生重构，在工具箱内提供完整的 Windows 多卡显存与进程诊断面板。
- **多显卡实时遥测与 60 秒趋势图**：融合 DXGI、Windows WDDM (PDH)、NVIDIA NVML 与 AMD ADL/SMI，实时监控 GPU 占用、核心/显存/视频频率、温度、功耗、PCIe 带宽及降频状态。
- **进程级显存拆解与本地 LLM 透视**：展示每个进程的专用显存、共享系统内存 (RAM)、分页估算、3D/复制/视频引擎负载；自动识别 GGUF 模型权重、KV 缓存占用及 Ollama / llama.cpp / LM Studio / vLLM / Foundry Local 本地推理服务速率。
- **快照导出、连续录制与 A/B 对比**：支持导出兼容上游格式的 JSON 快照与中文 TXT 报告、后台录制 `.jsonl` 时序数据并生成中文汇总、前后一键 Diff 对比与双录制 A/B 对比。

### 8. 🎛️ 显卡显存分配助手 (`app8_gpupref`)
- **双显卡显存分流与实时诊断**：复用 `gputaskman` 的 DXGI / WDDM 引擎并结合 `IDXGIFactory6::EnumAdapterByGpuPreference` 精确区分高性能独显与节能核显，自动过滤虚拟显示器 (`ROOT\DISPLAY\*`)，实时诊断每个进程实际运行的显卡与独显/核显显存占用。
- **WDDM 混合输出精准识别 & AI / 游戏防误伤**：准确区分已迁移至核显的 `核显渲染 (混合输出)` 与真正滞留独显的 `待重启生效` 进程；自动识别并保护本地 AI / CUDA / LLM 引擎、3D 游戏及 Windows 核心进程，一键省显存时自动跳过保护。
- **全来源扫描、UWP 支持与情景预设**：内置常见高显存日常软件库 + 开始菜单 `.lnk` 扫描 + 微软商店 UWP/MSIX 应用 AUMID 管理 + 安全一键重启软件生效；读写 `HKCU\Software\Microsoft\DirectX\UserGpuPreferences` 无损保留 `AutoHDREnable` 等键值，支持「AI / 游戏满血省显存」与基准快照一键回滚。
- **独立开源仓库**：[Iridescent10-art/GPU-VRAM-Helper](https://github.com/Iridescent10-art/GPU-VRAM-Helper)（MIT License）。

---

## 💾 存储规范与绿色便携架构

程序遵循现代 Windows 绿色应用设计标准，**程序本体文件与用户持久化数据彻底解耦**：
- **配置文件持久化**：统一存储于 `%APPDATA%/ToolboxMaster/config/{app_name}/`
- **临时缓存与下载**：统一存储于 `%APPDATA%/ToolboxMaster/cache/{app_name}/`
- **一键出厂重置**：主页内置“🧹 还原与清理”功能，可一键关闭运行进程、清空缓存并毫秒级还原至 `defaults/` 出厂初始配置。

---

## 📦 安装与下载

### 方式一：下载 Windows 独立安装包 (推荐)
直接在 [Releases 页面](https://github.com/Iridescent10-art/DM-Toolbox/releases) 按需选择以下两个版本之一：
- **`DM-BOX.exe`（完整版 · 开箱即用）**：内置全部功能模块与双架构 DLSS 5 神经重构模型（RTX 20/30/40 与 RTX 50 `nvngx_dlssnr.dll`，约占 517 MB），安装后无需联网即可直接注入 DLSS 5。
- **`DM-BOX-Lite.exe`（精简版 · 轻量下载）**：不含两个大型 DLSS 5 神经重构模型运行库，安装包大幅瘦身；如使用 DLSS 5 模块，只需在「DLSS 5 神经重构 → 云端更新」中点击对应显卡架构的 **「检查」→「应用/下载」** 即可按需在线获取（增量更新也会自动跳过模型包）。
- **零环境依赖 & 极速启动**：两个版本均内置专属优化版绿色 Python 3.14 运行时，默认安装至 `C:\Program Files\DMBOX`，安装后由原生编译的 `DMBOX.exe` 直接拉起并自带管理员授权。

### 方式二：从源码运行与二次开发
1. 克隆本仓库：
   ```bash
   git clone https://github.com/Iridescent10-art/DM-Toolbox.git
   cd DM-Toolbox
   ```
2. 安装依赖库：
   ```bash
   pip install PySide6 PySide6-Fluent-Widgets pillow pefile psutil nvidia-ml-py
   ```
3. 启动工具箱：
   - 双击根目录下的 `一键启动DM工具箱.bat`，或在终端执行：
     ```bash
     python launcher/main.py
     ```

---

## 🔨 本地构建安装包

如果您修改了代码并希望重新制作安装包：
直接双击根目录下的 **`一键打包制作安装包.bat`**（或执行 `python build_installer.py`），即可自动调用 Inno Setup 编译器在 `dist_setup/` 下同时生成：
- `dist_setup/DM-BOX.exe`（完整版，内置双架构 DLSS 5 模型）
- `dist_setup/DM-BOX-Lite.exe`（精简版，排除 `apps/app6_dlss5/assets/runtimes/*.dll`，支持按需在线下载）
- `dist_setup/update-manifest.json` 与 `dist_setup/DM-BOX-*.zip`（供应用内增量热更新上传的清单与分片包）

也可通过参数单独构建某一个版本：`python build_installer.py --variant full` 或 `python build_installer.py --variant lite`。

---

## 🙏 致谢开源项目 (Acknowledgments & Open Source Credits)

DM-Toolbox 的诞生与演进离不开全球开源社区与图形学极客们的无私奉献。在此特别向本项目所引用、集成或借鉴的上游优秀开源项目及核心作者表达崇高的敬意与诚挚的感谢：

- **[dlssg_for_sm86](https://github.com/sdli1995/dlssg_for_sm86)** (by sdli1995) - 极其优秀的专为 Turing / Ampere (RTX 20/30 系列) 显卡打造的原生 DLSS-G 插帧移植核心，通过高能效 SM75/SM86 本地加速内核与 FG Lite 架构，为老卡赋予官方级原生插帧新生。
- **[OptiScaler](https://github.com/cdozdil/OptiScaler)** (by cdozdil) - 卓越的跨显卡架构超分辨率与帧生成转译框架，为全卡畅玩提供底层驱动级可能。
- **[MFG-Unlocker](https://github.com/dashdogy)** (by dashdogy) - 极具创新的 DLSS 多帧生成解除与链式代理核心。
- **[RenoDX](https://github.com/clshortfuse/renodx)** (by clshortfuse / mavismmg) - 深度光流调度与高级帧生成优化插件。
- **[ReShade](https://reshade.me/)** (by Crosire & ReShade Community) - 行业标准的通用后期处理着色器底层底座。
- **[Intel® XeSS / XeFG](https://github.com/intel/xess)** - 高品质 AI 超分与帧生成 SDK。
- **[AMD FidelityFX™ SDK](https://github.com/GPUOpen-LibrariesAndSDKs/FidelityFX-SDK)** - 开放的 FSR 空间放大与帧生成套件。
- **[GITC-Uplift](https://github.com/ghostinthecamera/GITC-Uplift)** (by ghostinthecamera) - 支持多图形 API 的神经网络超分/重构插件架构与实用助手组件。
- **[gputaskman](https://github.com/shanselman/gputaskman)** (by Scott Hanselman, MIT License) - 卓越的跨平台 GPU 任务管理器与本地 LLM 显存/KV 缓存剖析引擎（已汉化并原生重构集成于 App 7）。
- **[Qt / PySide6](https://www.qt.io)** & **PySide6-Fluent-Widgets** - 现代 Windows 11 原生 Fluent Design GUI 设计系统与无边框组件底座。

---

## 🚫 严禁倒卖与开源声明 (Anti-Resale & License Notice)

> [!CAUTION]
> **本项目完全免费、纯开源发布，严禁任何形式的倒卖、付费售卖、捆绑收费或商业谋利！**

1. **完全免费**：DM-Toolbox 是一款公益开源工具箱，官方发布的源码、安装包及所有功能模块**永久免费**提供给广大玩家个人学习、技术研究与测试使用。
2. **严禁倒卖**：严禁任何个人或组织将本项目（包括源码、编译成品、衍生打包或内置组件）在各电商平台（淘宝、闲鱼、拼多多等）、社交平台、自媒体平台进行**任何形式的明码标价售卖、付费入群、赞助获取、捆绑收费**！
3. **谨防受骗**：凡是以“独家内部版”、“防封付费定制”、“独家加速器”、“永久激活版”等名目向您收取任何费用的，**均为未经授权的侵权倒卖行为，请广大玩家切勿受骗并积极举报！**
4. **技术学习声明**：本工具箱仅供个人计算机图形优化、画质增强、多屏校准与硬件测试学习交流之用。请在法律法规与游戏最终用户许可协议允许的范围内合理使用。
5. **反作弊与封禁免责声明**：本工具箱所集成的多帧生成、DLL 代理及渲染注入技术仅面向单人单机游戏与图形测试。任何在线联机或配备反作弊保护的游戏均可能因 DLL 拦截触发安全封禁，使用者须自行辨别并承担全部风险与责任，本项目及开发者不对任何账号封停、数据损失或连带责任负责。
