# -*- coding: utf-8 -*-
"""
智能程序发现、AI/游戏防误伤分类、UWP/MSIX 应用扫描与开始菜单扫描。

核心能力：
1. 结合 gputaskman 的 procinfo（运行时 DLL & 类型）+ 路径/进程特征，将程序分为：
   - `everyday`：日常高显存软件（浏览器、聊天、Electron、办公、播放器、Steam 界面等）-> 推荐迁往核显
   - `uwp`：微软商店 / MSIX 应用（通过 GetApplicationUserModelId + AppxManifest 识别 AUMID）
   - `ai`：本地 AI / LLM / 扩散模型推理引擎（Basalt、ComfyUI、Ollama、llama.cpp、PyTorch CUDA 等）-> 自动保护
   - `game`：3D 游戏与游戏引擎 / 反作弊 -> 自动保护
   - `system`：Windows 核心系统与桌面合成进程（dwm、csrss、explorer 等）-> 禁止自动重启 / 保护
2. 进程级「实际显卡 vs 注册表偏好」交叉诊断：标出“正在占用独显的日常软件”与“已配置待重启生效”条目。
3. 发现本机已安装推荐软件 + 开始菜单 `.lnk` 应用 + 已安装 UWP/MSIX 商店应用。
"""

from __future__ import annotations

import ctypes
import os
import re
import sys
import xml.etree.ElementTree as ET
from ctypes import wintypes
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Tuple

import psutil

from .gpu_probe import RawProcGpuUsage
from .registry_prefs import (
    PREF_DGPU,
    PREF_IGPU,
    lookup_pref,
    lookup_raw,
    normalize_identifier,
)

if sys.platform == "win32":
    import winreg
else:  # pragma: no cover
    winreg = None  # type: ignore

# 绝对不可重启或批量改写的 Windows 核心系统进程
CRITICAL_SYSTEM_EXES = {
    "system", "registry", "smss.exe", "csrss.exe", "wininit.exe",
    "services.exe", "lsass.exe", "winlogon.exe", "dwm.exe", "fontdrvhost.exe",
    "svchost.exe", "sihost.exe", "taskhostw.exe", "explorer.exe",
    "searchhost.exe", "startmenuexperiencehost.exe", "shellexperiencehost.exe",
    "shellhost.exe", "textinputhost.exe", "applicationframehost.exe",
    "runtimebroker.exe", "taskmgr.exe", "systemsettings.exe", "ctfmon.exe",
    "lockapp.exe", "securityhealthsystray.exe", "conhost.exe", "audiodg.exe",
    "nvidia overlay.exe", "nvcontainer.exe", "nvdisplay.container.exe",
    "amdrsserv.exe", "amdrssrcext.exe", "radeonsoftware.exe",
}

# AI / 本地大模型 / 绘画推理进程关键字（强保护，防止误设核显）
AI_EXE_KEYWORDS = (
    "basalt", "llama-server", "llama-cli", "ollama", "lmstudio", "lm studio",
    "koboldcpp", "comfy", "vllm", "sglang", "text-generation", "stable-diffusion",
    "forge", "whisper", "tabbyapi", "exllamav2", "tensorrt",
)

AI_RUNTIMES = {
    "CUDA", "cuDNN", "PyTorch", "TensorRT", "llama.cpp",
    "whisper.cpp", "ggml", "HIP", "ONNX RT", "DirectML",
}

# 游戏目录 / 游戏启动器 / 反作弊特征（自动保护，但放行 steamwebhelper.exe 等纯界面）
GAME_PATH_MARKERS = (
    "\\steamapps\\common\\",
    "\\epic games\\",
    "\\riot games\\",
    "\\battle.net\\",
    "\\ubisoft game launcher\\games\\",
    "\\wegameapps\\",
    "\\xboxgames\\",
    "\\ea games\\",
    "\\origin games\\",
    "\\mihoyo\\",
    "\\hoyoverse\\",
    "\\wuthering waves\\",
    "\\engine\\binaries\\win64",
)

GAME_EXE_ALLOWLIST_UI = {
    "steamwebhelper.exe",
    "steam.exe",
    "epicgameslauncher.exe",
    "epicwebhelper.exe",
    "heyboxchat.exe",
    "wegame.exe",
}

# 日常高显存软件可执行文件名（已知安全迁往核显）
EVERYDAY_EXE_NAMES = {
    "chrome.exe", "msedge.exe", "msedgewebview2.exe", "firefox.exe", "brave.exe",
    "opera.exe", "vivaldi.exe", "arc.exe", "360chrome.exe", "quark.exe",
    "weixin.exe", "wechat.exe", "wechatappex.exe", "qq.exe", "tim.exe",
    "discord.exe", "telegram.exe", "feishu.exe", "lark.exe", "dingtalk.exe",
    "dingtalklauncher.exe", "wxwork.exe", "slack.exe", "teams.exe", "ms-teams.exe",
    "antigravity.exe", "code.exe", "cursor.exe", "windsurf.exe", "trae.exe",
    "cherry studio.exe", "notion.exe", "obsidian.exe", "typora.exe",
    "steamwebhelper.exe", "cloudmusic.exe", "qqmusic.exe", "spotify.exe",
    "bilibili.exe", "potplayermini64.exe", "mpv.exe", "vlc.exe",
    "hyperconnect.exe", "fancontrol.exe", "clash verge.exe", "mihomo-party.exe",
    "chatgpt.exe", "codex.exe", "armourycrate.exe", "widgetboard.exe",
    "wps.exe", "winword.exe", "excel.exe", "powerpnt.exe", "onenote.exe",
    "baidunetdisk.exe", "aliyundrive.exe", "quarkclouddrive.exe",
    "everything.exe", "utools.exe", "snipaste.exe", "pixpin.exe",
    "wallpaper32.exe", "wallpaper64.exe",
}

# 推荐走核显的日常软件预设目录（支持通配符与自动从运行进程兜底）
RECOMMENDED_APP_SPECS: List[Tuple[str, str, str, List[str]]] = [
    (
        "Google Chrome",
        "浏览器",
        "常驻吃 300~800 MB 显存，迁核显收益最高",
        [
            r"%LOCALAPPDATA%\Google\Chrome\Application\chrome.exe",
            r"%PROGRAMFILES%\Google\Chrome\Application\chrome.exe",
            r"%PROGRAMFILES(X86)%\Google\Chrome\Application\chrome.exe",
        ],
    ),
    (
        "Microsoft Edge",
        "浏览器",
        "浏览器渲染进程迁往核显",
        [
            r"%PROGRAMFILES(X86)%\Microsoft\Edge\Application\msedge.exe",
            r"%PROGRAMFILES%\Microsoft\Edge\Application\msedge.exe",
        ],
    ),
    (
        "Edge WebView2",
        "系统组件",
        "大量软件内置网页渲染内核（合计常占 300+ MB）",
        [
            r"%PROGRAMFILES(X86)%\Microsoft\EdgeWebView\Application\*\msedgewebview2.exe",
        ],
    ),
    (
        "微信 (Weixin / WeChat)",
        "社交聊天",
        "聊天窗口及内置小程序渲染走核显",
        [
            r"%PROGRAMFILES%\Tencent\Weixin\Weixin.exe",
            r"%PROGRAMFILES(X86)%\Tencent\WeChat\WeChat.exe",
            r"%PROGRAMFILES%\Tencent\WeChat\WeChat.exe",
        ],
    ),
    (
        "微信小程序引擎 (WeChatAppEx)",
        "社交聊天",
        "微信内置小程序与网页内核，单独绑定核显",
        [
            r"%APPDATA%\Tencent\WeChat\XPlugin\Plugins\RadiumWMPF\*\extracted\runtime\WeChatAppEx.exe",
            r"%APPDATA%\Tencent\xwechat\radium\WMPF\*\WeChatAppEx.exe",
            r"%PROGRAMFILES%\Tencent\Weixin\*\WeChatAppEx.exe",
        ],
    ),
    (
        "QQ (QQNT)",
        "社交聊天",
        "Electron 架构聊天客户端，迁核显省 150~400 MB",
        [
            r"%PROGRAMFILES%\Tencent\QQNT\QQ.exe",
            r"%PROGRAMFILES(X86)%\Tencent\QQNT\QQ.exe",
        ],
    ),
    (
        "Antigravity",
        "开发工具",
        "AI 编程 IDE 界面走核显，留出独显跑本地模型",
        [
            r"%LOCALAPPDATA%\Programs\antigravity\Antigravity.exe",
        ],
    ),
    (
        "VS Code",
        "开发工具",
        "Electron 编辑器界面走核显",
        [
            r"%LOCALAPPDATA%\Programs\Microsoft VS Code\Code.exe",
            r"%PROGRAMFILES%\Microsoft VS Code\Code.exe",
        ],
    ),
    (
        "Cursor",
        "开发工具",
        "Electron 编辑器界面走核显",
        [
            r"%LOCALAPPDATA%\Programs\cursor\Cursor.exe",
        ],
    ),
    (
        "Steam 客户端界面",
        "游戏平台 UI",
        "仅商店/好友网页界面走核显，游戏本体仍走独显",
        [
            r"C:\game\steam\bin\cef\cef.win64\steamwebhelper.exe",
            r"%PROGRAMFILES(X86)%\Steam\bin\cef\cef.win64\steamwebhelper.exe",
            r"D:\Steam\bin\cef\cef.win64\steamwebhelper.exe",
            r"E:\Steam\bin\cef\cef.win64\steamwebhelper.exe",
        ],
    ),
    (
        "Discord",
        "社交聊天",
        "语音与聊天界面走核显",
        [
            r"%LOCALAPPDATA%\Discord\app-*\Discord.exe",
        ],
    ),
    (
        "小米互传 (HyperConnect)",
        "后台互联",
        "常驻吃 100~200 MB 显存，迁核显无感",
        [
            r"%PROGRAMFILES%\MI\HyperConnect\*\hyperConnect.exe",
        ],
    ),
    (
        "飞书 (Feishu)",
        "办公协同",
        "办公客户端界面走核显",
        [
            r"%LOCALAPPDATA%\Feishu\Feishu.exe",
        ],
    ),
    (
        "钉钉 (DingTalk)",
        "办公协同",
        "办公客户端界面走核显",
        [
            r"%PROGRAMFILES(X86)%\DingDing\DingtalkLauncher.exe",
            r"%PROGRAMFILES%\DingDing\DingtalkLauncher.exe",
        ],
    ),
    (
        "网易云音乐",
        "影音媒体",
        "播放器界面走核显",
        [
            r"%PROGRAMFILES(X86)%\Netease\CloudMusic\cloudmusic.exe",
            r"%PROGRAMFILES%\Netease\CloudMusic\cloudmusic.exe",
        ],
    ),
    (
        "哔哩哔哩桌面端",
        "影音媒体",
        "视频硬解与界面走核显（省独显显存）",
        [
            r"%LOCALAPPDATA%\Programs\bilibili\哔哩哔哩.exe",
            r"%PROGRAMFILES%\bilibili\哔哩哔哩.exe",
        ],
    ),
    (
        "Cherry Studio",
        "AI 客户端 UI",
        "仅前端聊天界面走核显，不影响后端本地推理",
        [
            r"%LOCALAPPDATA%\Programs\Cherry Studio\Cherry Studio.exe",
        ],
    ),
    (
        "FanControl",
        "系统工具",
        "风扇控制界面常占 100~280 MB 独显，迁核显无影响",
        [
            r"C:\Program Files\FanControl\FanControl.exe",
            r"C:\FanControl\FanControl.exe",
        ],
    ),
]


# =========================================================================
# Win32 AUMID 查询（针对运行中的 UWP / MSIX 商店应用）
# =========================================================================

def get_process_aumid(pid: int) -> str:
    """读取运行中进程的 UWP/MSIX ApplicationUserModelId（非商店应用返回空串）。"""
    if sys.platform != "win32" or pid <= 4:
        return ""
    try:
        k32 = ctypes.WinDLL("kernel32")
        PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
        handle = k32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, int(pid))
        if not handle:
            return ""
        try:
            k32.GetApplicationUserModelId.argtypes = [
                wintypes.HANDLE, ctypes.POINTER(wintypes.UINT), wintypes.LPWSTR,
            ]
            k32.GetApplicationUserModelId.restype = wintypes.LONG
            length = wintypes.UINT(260)
            buf = ctypes.create_unicode_buffer(260)
            res = k32.GetApplicationUserModelId(handle, ctypes.byref(length), buf)
            if res == 0 and buf.value:
                return buf.value
        finally:
            k32.CloseHandle(handle)
    except Exception:
        pass
    return ""


# =========================================================================
# 智能分类与防误伤判定
# =========================================================================

CATEGORY_LABELS = {
    "everyday": "日常软件",
    "browser": "浏览器",
    "uwp": "商店应用",
    "ai": "AI / 推理",
    "game": "3D / 游戏",
    "system": "系统核心",
    "other": "其他应用",
}


def classify_process(
    name: str,
    exe_path: str,
    *,
    gputaskman_kind: str = "",
    runtimes: Sequence[str] = (),
    cmdline: Sequence[str] = (),
    aumid: str = "",
) -> Tuple[str, bool, str]:
    """
    返回 (category, is_protected, reason)。
    - is_protected=True 表示一键迁往核显时必须自动跳过，避免误伤 AI 推理、游戏或系统核心。
    """
    exe_low = (name or Path(exe_path).name if exe_path else name).lower()
    if exe_low and not exe_low.endswith(".exe"):
        exe_low += ".exe"
    path_low = (exe_path or "").lower().replace("/", "\\")
    cmd_low = " ".join(cmdline).lower() if cmdline else ""
    rt_set = set(runtimes or ())

    # 1. Windows 核心系统进程
    sys_root = os.environ.get("SystemRoot", r"C:\Windows").lower()
    if exe_low in CRITICAL_SYSTEM_EXES or gputaskman_kind in ("compositor", "kernel"):
        return "system", True, "系统核心/驱动组件，不可自动迁往核显"
    if path_low.startswith(sys_root + "\\system32\\") or path_low.startswith(sys_root + "\\syswow64\\"):
        return "system", True, "Windows 系统目录进程"
    if aumid and ("runtimebroker" in aumid.lower() or "shellexperiencehost" in aumid.lower() or "client.cbs" in aumid.lower()):
        return "system", True, "Windows 系统壳层组件"

    # 2. 本地 AI / LLM / CUDA 计算进程（最高优先级保护，高于 everyday！）
    if gputaskman_kind in ("LLM", "decision", "decision?", "embedding", "speech", "diffusion", "AI"):
        return "ai", True, f"检测到 AI 推理任务 ({gputaskman_kind})，已自动保护"
    if any(k in exe_low or k in path_low or k in cmd_low for k in AI_EXE_KEYWORDS):
        # 放行纯前端 AI 客户端如 Cherry Studio / Antigravity / Codex
        if exe_low not in ("cherry studio.exe", "antigravity.exe", "chatgpt.exe", "codex.exe"):
            return "ai", True, "本地 AI / 模型推理引擎，已自动保护"
    if rt_set & AI_RUNTIMES:
        # 浏览器可能加载 DirectML/ONNX，不要误判成 AI 引擎
        if exe_low not in EVERYDAY_EXE_NAMES:
            hit = ", ".join(sorted(rt_set & AI_RUNTIMES)[:2])
            return "ai", True, f"加载了计算加速库 ({hit})，已自动保护"

    # 3. 明确白名单中的日常/浏览器软件（先于宽泛游戏目录判定，如 steamwebhelper.exe）
    if exe_low in ("chrome.exe", "msedge.exe", "msedgewebview2.exe", "firefox.exe", "brave.exe", "opera.exe", "vivaldi.exe", "arc.exe"):
        return "browser", False, "浏览器 / 网页组件，推荐迁往核显释放独显"
    if exe_low in GAME_EXE_ALLOWLIST_UI:
        return "everyday", False, "游戏平台网页界面，迁核显不影响游戏本体"
    if exe_low in EVERYDAY_EXE_NAMES:
        if aumid:
            return "uwp", False, "微软商店日常应用，可安全迁往核显"
        return "everyday", False, "日常桌面软件，推荐迁往核显释放独显"

    # 4. 3D 游戏进程保护
    if gputaskman_kind == "3D/game":
        return "game", True, "检测到 3D 游戏渲染，自动保留独显高性能"
    if any(m in path_low for m in GAME_PATH_MARKERS):
        return "game", True, "位于游戏安装目录，自动保留独显高性能"
    if "\\game\\" in path_low and exe_low not in GAME_EXE_ALLOWLIST_UI:
        return "game", True, "位于游戏目录，自动保留独显高性能"

    # 5. 其他 UWP / MSIX 应用
    if aumid:
        return "uwp", False, "微软商店 / MSIX 应用"

    # 6. 其他普通用户程序（不强制保护，但在“全部”中可手动选择）
    if gputaskman_kind == "browser":
        return "browser", False, "浏览器进程，推荐迁往核显"
    return "other", False, "普通桌面程序"


# =========================================================================
# 进程诊断视图模型（合并实时显存 + 注册表偏好 + 重启检测）
# =========================================================================

@dataclass
class DiagnosedProcess:
    pid: int
    pids: List[int] = field(default_factory=list)   # 同一程序的多进程聚合（如 Chrome 多进程）
    name: str = ""
    display_name: str = ""
    identifier: str = ""                            # 写入注册表的键：Win32 exe 路径或 UWP AUMID
    exe_path: str = ""
    aumid: str = ""
    is_uwp: bool = False
    category: str = "other"
    is_protected: bool = False
    reason: str = ""
    runtimes: List[str] = field(default_factory=list)
    inside: str = ""
    actual_gpu: str = "none"                        # "dgpu" | "igpu" | "both" | "none"
    dgpu_vram_mb: float = 0.0
    dgpu_shared_mb: float = 0.0
    igpu_vram_mb: float = 0.0
    igpu_shared_mb: float = 0.0
    gpu_pct: float = 0.0
    configured_pref: Optional[int] = None           # None | 0 | 1 | 2
    needs_restart: bool = False
    recommend_offload: bool = False                 # 正在占用独显且属于可安全分流的日常软件

    @property
    def can_restart(self) -> bool:
        if self.category == "system" or self.pid == os.getpid():
            return False
        if self.is_uwp and self.aumid:
            return True
        return bool(self.exe_path and os.path.isfile(self.exe_path))


def diagnose_running_processes(
    raw_procs: Sequence[RawProcGpuUsage],
    all_prefs: Dict[str, str],
) -> List[DiagnosedProcess]:
    """
    将实时双卡 GPU 进程列表按「唯一程序标识 (exe 或 AUMID)」聚合，
    并叠加注册表偏好、分类防误伤、以及「已配置但尚未重启生效」诊断。
    """
    grouped: Dict[str, DiagnosedProcess] = {}
    self_pid = os.getpid()

    for rp in raw_procs:
        exe = rp.exe_path
        if not exe:
            try:
                exe = psutil.Process(rp.pid).exe()
            except Exception:
                exe = ""
        exe = normalize_identifier(exe) if exe else ""
        aumid = get_process_aumid(rp.pid) if rp.pid != self_pid else ""

        # Windows 商店应用优先用 AUMID 作为注册表键（除系统 RuntimeBroker 等外）
        use_uwp = bool(aumid and "runtimebroker" not in aumid.lower())
        ident = aumid if use_uwp else exe
        if not ident:
            ident = rp.name or f"pid:{rp.pid}"

        cat, protected, reason = classify_process(
            rp.name,
            exe,
            gputaskman_kind=rp.kind,
            runtimes=rp.runtimes,
            cmdline=rp.cmdline,
            aumid=aumid,
        )

        # 同时检查 exe 与 aumid 的偏好（以防用户曾在系统设置中按另一种方式绑定）
        pref = lookup_pref(all_prefs, ident)
        if pref is None and use_uwp and exe:
            pref = lookup_pref(all_prefs, exe)

        key = ident.lower()
        existing = grouped.get(key)
        if existing is None:
            disp = Path(exe).stem if exe else rp.name
            if use_uwp and "!" in aumid:
                pkg_short = aumid.split("_")[0].split(".")[-1]
                if pkg_short and pkg_short.lower() not in disp.lower():
                    disp = f"{disp} ({pkg_short})"
            existing = DiagnosedProcess(
                pid=rp.pid,
                pids=[rp.pid],
                name=rp.name,
                display_name=disp,
                identifier=ident,
                exe_path=exe,
                aumid=aumid if use_uwp else "",
                is_uwp=use_uwp,
                category=cat,
                is_protected=protected,
                reason=reason,
                runtimes=list(rp.runtimes),
                inside=rp.inside,
                configured_pref=pref,
            )
            grouped[key] = existing
        else:
            if rp.pid not in existing.pids:
                existing.pids.append(rp.pid)
            for rt in rp.runtimes:
                if rt not in existing.runtimes:
                    existing.runtimes.append(rt)
            if not existing.inside and rp.inside:
                existing.inside = rp.inside
            # 若多进程里任一子进程触发 AI/游戏保护，则整组升级为保护
            if protected and not existing.is_protected:
                existing.is_protected = True
                existing.category = cat
                existing.reason = reason

        existing.dgpu_vram_mb += rp.dgpu_vram_mb
        existing.dgpu_shared_mb += rp.dgpu_shared_mb
        existing.igpu_vram_mb += rp.igpu_vram_mb
        existing.igpu_shared_mb += rp.igpu_shared_mb
        existing.gpu_pct = max(existing.gpu_pct, rp.dgpu_pct, rp.igpu_pct)

    # 聚合后计算每组的实际显卡、重启提示与分流建议
    results: List[DiagnosedProcess] = []
    for item in grouped.values():
        igpu_total = item.igpu_vram_mb + item.igpu_shared_mb
        on_d = item.dgpu_vram_mb >= 1.0
        on_i = item.igpu_vram_mb >= 1.0 or item.igpu_shared_mb >= 16.0

        # WDDM 跨卡输出特性：当显示器接在独显上时，已迁往核显的程序（如 Electron/微信/浏览器）
        # 主渲染完全在核显执行（几十~数百 MB），但在独显上仍会保留一小块跨卡画面交换缓冲（通常 5~45 MB）。
        # 若核显占用明显高于独显且独显仅占小块缓冲，则视为“核显主渲染 (混合输出)”而非滞留独显。
        is_igpu_primary_hybrid = (
            on_d
            and on_i
            and igpu_total > item.dgpu_vram_mb * 1.25
            and item.dgpu_vram_mb < max(64.0, igpu_total * 0.45)
        )

        if is_igpu_primary_hybrid:
            item.actual_gpu = "igpu_hybrid"
        elif on_d and on_i:
            item.actual_gpu = "both"
        elif on_d:
            item.actual_gpu = "dgpu"
        elif on_i:
            item.actual_gpu = "igpu"
        else:
            item.actual_gpu = "none"

        # 诊断“已配置待重启生效”：
        # - 已设核显(1)：仅当未迁到核显主渲染（纯独显 >=12MB，或独显主渲染高于核显）时才提示待重启
        # - 已设独显(2)：仅当仍在纯核显或核显主渲染上运行时才提示待重启
        if item.configured_pref == PREF_IGPU:
            still_stuck_on_dgpu = (
                (item.actual_gpu == "dgpu" and item.dgpu_vram_mb >= 12.0)
                or (item.actual_gpu == "both" and item.dgpu_vram_mb >= 24.0 and item.dgpu_vram_mb >= igpu_total)
            )
            item.needs_restart = still_stuck_on_dgpu
        elif item.configured_pref == PREF_DGPU:
            item.needs_restart = item.actual_gpu in ("igpu", "igpu_hybrid")
        else:
            item.needs_restart = False

        # 诊断“建议迁往核显”：
        # 必须是非保护日常/浏览器/商店软件 + 尚未设为核显 + 真实在独显主渲染（排除已迁到核显的混合输出缓冲）
        if (
            (not item.is_protected)
            and item.category in ("everyday", "browser", "uwp")
            and item.configured_pref != PREF_IGPU
            and item.actual_gpu in ("dgpu", "both")
            and item.dgpu_vram_mb >= 8.0
        ):
            item.recommend_offload = True

        results.append(item)

    results.sort(
        key=lambda x: (
            1 if x.recommend_offload else 0,
            x.dgpu_vram_mb,
            x.igpu_vram_mb + x.igpu_shared_mb * 0.2,
        ),
        reverse=True,
    )
    return results


# =========================================================================
# 推荐软件 / 开始菜单 / 微软商店 UWP 应用发现
# =========================================================================

@dataclass
class DiscoveredApp:
    display_name: str
    group: str
    note: str
    identifier: str           # exe path 或 UWP AUMID
    exe_path: str = ""        # 用于提取图标或打开所在目录
    is_uwp: bool = False
    configured_pref: Optional[int] = None
    raw_value: str = ""
    source: str = "preset"    # "preset" | "start_menu" | "uwp" | "running"


def expand_glob_candidates(patterns: Sequence[str]) -> List[str]:
    found: List[str] = []
    seen: set[str] = set()
    for pat in patterns:
        expanded = os.path.expandvars(pat)
        if "*" in expanded or "?" in expanded:
            p = Path(expanded)
            parts = p.parts
            static_parts: List[str] = []
            glob_parts: List[str] = []
            hit_wild = False
            for part in parts:
                if not hit_wild and ("*" not in part and "?" not in part):
                    static_parts.append(part)
                else:
                    hit_wild = True
                    glob_parts.append(part)
            if static_parts and glob_parts:
                base = Path(*static_parts)
                if base.exists():
                    matches = sorted(base.glob(str(Path(*glob_parts))), reverse=True)
                    for m in matches:
                        if m.is_file():
                            norm = normalize_identifier(str(m))
                            if norm.lower() not in seen:
                                seen.add(norm.lower())
                                found.append(norm)
                                break
        else:
            if os.path.isfile(expanded):
                norm = normalize_identifier(expanded)
                if norm.lower() not in seen:
                    seen.add(norm.lower())
                    found.append(norm)
    return found


def discover_recommended_apps(
    all_prefs: Dict[str, str],
    running_exes: Sequence[str] = (),
) -> List[DiscoveredApp]:
    """扫描预设的常见高显存日常软件（结合运行中进程路径兜底）。"""
    running_by_name: Dict[str, str] = {}
    for exe in running_exes:
        if exe and os.path.isfile(exe):
            running_by_name[Path(exe).name.lower()] = normalize_identifier(exe)

    items: List[DiscoveredApp] = []
    seen: set[str] = set()

    for label, group, note, patterns in RECOMMENDED_APP_SPECS:
        paths = expand_glob_candidates(patterns)
        if not paths:
            target_names = {Path(os.path.expandvars(pt)).name.lower() for pt in patterns}
            for tn in target_names:
                if tn in running_by_name:
                    paths.append(running_by_name[tn])
                    break
        for p in paths:
            low = p.lower()
            if low in seen:
                continue
            seen.add(low)
            items.append(
                DiscoveredApp(
                    display_name=label,
                    group=group,
                    note=note,
                    identifier=p,
                    exe_path=p,
                    is_uwp=False,
                    configured_pref=lookup_pref(all_prefs, p),
                    raw_value=lookup_raw(all_prefs, p),
                    source="preset",
                )
            )
    return items


def _resolve_lnk_target_fast(lnk_path: Path) -> str:
    """
    纯 Python 解析 Windows `.lnk` (Shell Link Binary File Format) 目标路径，
    无需 COM 初始化、无需调用 PowerShell，毫秒级扫描整个开始菜单。
    """
    try:
        data = lnk_path.read_bytes()
    except OSError:
        return ""
    if len(data) < 0x4C or data[0:4] != b"\x4c\x00\x00\x00":
        return ""

    flags = int.from_bytes(data[0x14:0x18], "little")
    has_idlist = bool(flags & 0x01)
    has_linkinfo = bool(flags & 0x02)

    offset = 0x4C
    if has_idlist:
        if offset + 2 > len(data):
            return ""
        idlist_size = int.from_bytes(data[offset:offset + 2], "little")
        offset += 2 + idlist_size

    if has_linkinfo and offset + 0x1C <= len(data):
        li_size = int.from_bytes(data[offset:offset + 4], "little")
        li_hdr_size = int.from_bytes(data[offset + 4:offset + 8], "little")
        li_flags = int.from_bytes(data[offset + 8:offset + 12], "little")
        if li_flags & 0x01:  # VolumeIDAndLocalBasePath
            # 优先检查 Unicode LocalBasePathOffset (hdr >= 0x24)
            if li_hdr_size >= 0x24 and offset + 0x24 <= len(data):
                u_off = int.from_bytes(data[offset + 0x1C:offset + 0x20], "little")
                if 0 < u_off < li_size:
                    end = offset + li_size
                    chunk = data[offset + u_off:end]
                    nul = chunk.find(b"\x00\x00")
                    if nul != -1:
                        if nul % 2 == 1:
                            nul += 1
                        try:
                            cand = chunk[:nul].decode("utf-16le", errors="ignore").strip("\x00")
                            if cand and cand.lower().endswith(".exe") and os.path.isfile(cand):
                                return normalize_identifier(cand)
                        except Exception:
                            pass
            # ANSI LocalBasePathOffset
            base_off = int.from_bytes(data[offset + 0x10:offset + 0x14], "little")
            if 0 < base_off < li_size:
                chunk = data[offset + base_off:offset + li_size]
                nul = chunk.find(b"\x00")
                if nul != -1:
                    for enc in ("gbk", "utf-8", "mbcs"):
                        try:
                            cand = chunk[:nul].decode(enc).strip()
                            if cand and cand.lower().endswith(".exe") and os.path.isfile(cand):
                                return normalize_identifier(cand)
                        except Exception:
                            continue
    return ""


def scan_start_menu_apps(
    all_prefs: Dict[str, str],
    *,
    exclude_identifiers: Optional[set[str]] = None,
) -> List[DiscoveredApp]:
    """扫描当前用户与公共开始菜单中的 `.lnk`，自动过滤卸载程序/系统工具与游戏。"""
    roots: List[Path] = []
    for env_key, sub in (
        ("APPDATA", r"Microsoft\Windows\Start Menu\Programs"),
        ("PROGRAMDATA", r"Microsoft\Windows\Start Menu\Programs"),
    ):
        base = os.environ.get(env_key)
        if base:
            p = Path(base) / sub
            if p.exists():
                roots.append(p)

    seen = {x.lower() for x in (exclude_identifiers or set())}
    skip_words = ("uninstall", "卸载", "readme", "帮助", "help", "update", "updater", "installer", "repair")
    results: List[DiscoveredApp] = []

    for root in roots:
        for lnk in root.rglob("*.lnk"):
            stem_low = lnk.stem.lower()
            if any(w in stem_low for w in skip_words):
                continue
            target = _resolve_lnk_target_fast(lnk)
            if not target:
                continue
            low = target.lower()
            if low in seen:
                continue
            cat, protected, reason = classify_process(Path(target).name, target)
            if cat == "system":
                continue
            seen.add(low)
            group = CATEGORY_LABELS.get(cat, "桌面应用")
            note = reason if protected else "从开始菜单自动发现"
            results.append(
                DiscoveredApp(
                    display_name=lnk.stem,
                    group=group,
                    note=note,
                    identifier=target,
                    exe_path=target,
                    is_uwp=False,
                    configured_pref=lookup_pref(all_prefs, target),
                    raw_value=lookup_raw(all_prefs, target),
                    source="start_menu",
                )
            )

    results.sort(key=lambda x: x.display_name.lower())
    return results


def discover_uwp_apps(
    all_prefs: Dict[str, str],
    running_aumids: Sequence[Tuple[str, str]] = (),
) -> List[DiscoveredApp]:
    """
    通过注册表 AppModel Repository + AppxManifest.xml 快速枚举已安装的可启动微软商店 / MSIX 应用。
    返回可直接写入 HKCU\\...\\UserGpuPreferences 的 AUMID (`PackageFamilyName!AppId`)。
    """
    items: List[DiscoveredApp] = []
    seen: set[str] = set()

    # 1. 先纳入运行中发现的非系统 UWP 应用
    for proc_name, aumid in running_aumids:
        if not aumid or aumid.lower() in seen:
            continue
        if any(skip in aumid.lower() for skip in ("runtimebroker", "shellexperiencehost", "client.cbs", "immersivecontrolpanel")):
            continue
        seen.add(aumid.lower())
        pkg_short = aumid.split("_")[0].split(".")[-1]
        items.append(
            DiscoveredApp(
                display_name=f"{pkg_short} ({proc_name})",
                group="运行中商店应用",
                note="当前正在运行的微软商店 / MSIX 应用",
                identifier=aumid,
                exe_path="",
                is_uwp=True,
                configured_pref=lookup_pref(all_prefs, aumid),
                raw_value=lookup_raw(all_prefs, aumid),
                source="uwp",
            )
        )

    if winreg is None:
        return items

    repo_key = r"Software\Classes\Local Settings\Software\Microsoft\Windows\CurrentVersion\AppModel\Repository\Packages"
    # 过滤掉纯底层框架/运行时/系统内部组件
    skip_pkg_prefixes = (
        "microsoft.vclibs", "microsoft.ui.xaml", "microsoft.windowsappruntime",
        "microsoft.net.", "microsoft.directx", "microsoft.services.",
        "microsoft.advertising", "microsoft.languageexperiencepack",
        "microsoftwindows.client.cbs", "microsoft.windows.shellexperiencehost",
        "microsoft.windows.startmenuexperiencehost", "microsoft.windows.search",
        "microsoft.lockapp", "microsoft.aad.", "microsoft.accounts",
        "microsoft.ecapp", "microsoft.cred", "microsoft.win32webviewhost",
        "windows.cbs", "windows.printdialog", "1527c705-839a", "c5e2524a-ea46",
        "e2a4f912-2574", "f46d4000-fd22",
    )

    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, repo_key, 0, winreg.KEY_READ) as root:
            idx = 0
            while True:
                try:
                    pkg_full = winreg.EnumKey(root, idx)
                    idx += 1
                except OSError:
                    break

                pkg_low = pkg_full.lower()
                if any(pkg_low.startswith(p) for p in skip_pkg_prefixes):
                    continue

                try:
                    with winreg.OpenKey(root, pkg_full, 0, winreg.KEY_READ) as pk:
                        install_dir, _ = winreg.QueryValueEx(pk, "PackageRootFolder")
                except OSError:
                    continue

                if not isinstance(install_dir, str) or not install_dir:
                    continue
                manifest_path = Path(install_dir) / "AppxManifest.xml"
                if not manifest_path.is_file():
                    continue

                # 从 PackageFullName 构造 PackageFamilyName: Name_PublisherId
                parts = pkg_full.split("_")
                if len(parts) < 2:
                    continue
                family_name = f"{parts[0]}_{parts[-1]}"

                try:
                    tree = ET.parse(manifest_path)
                    m_root = tree.getroot()
                except Exception:
                    continue

                # 忽略纯框架包
                is_framework = False
                for elem in m_root.iter():
                    tag = elem.tag.split("}")[-1]
                    if tag == "Framework" and (elem.text or "").strip().lower() == "true":
                        is_framework = True
                        break
                if is_framework:
                    continue

                pkg_display = ""
                for elem in m_root.iter():
                    if elem.tag.split("}")[-1] == "DisplayName" and elem.text:
                        txt = elem.text.strip()
                        if txt and not txt.startswith("ms-resource:"):
                            pkg_display = txt
                            break

                for elem in m_root.iter():
                    if elem.tag.split("}")[-1] != "Application":
                        continue
                    app_id = elem.attrib.get("Id", "").strip()
                    if not app_id:
                        continue
                    # 检查是否隐藏于应用列表
                    app_list_entry = ""
                    ve_display = ""
                    for child in elem.iter():
                        if child.tag.split("}")[-1] == "VisualElements":
                            app_list_entry = child.attrib.get("AppListEntry", "").lower()
                            d = child.attrib.get("DisplayName", "").strip()
                            if d and not d.startswith("ms-resource:"):
                                ve_display = d
                            break
                    if app_list_entry == "none":
                        continue

                    aumid = f"{family_name}!{app_id}"
                    if aumid.lower() in seen:
                        continue
                    seen.add(aumid.lower())

                    friendly = ve_display or pkg_display or parts[0].split(".")[-1]
                    exe_rel = elem.attrib.get("Executable", "").strip()
                    exe_full = ""
                    if exe_rel:
                        cand = Path(install_dir) / exe_rel
                        if cand.is_file():
                            exe_full = normalize_identifier(str(cand))

                    items.append(
                        DiscoveredApp(
                            display_name=friendly,
                            group="微软商店 / MSIX",
                            note=f"包名: {parts[0]}",
                            identifier=aumid,
                            exe_path=exe_full,
                            is_uwp=True,
                            configured_pref=lookup_pref(all_prefs, aumid),
                            raw_value=lookup_raw(all_prefs, aumid),
                            source="uwp",
                        )
                    )
    except OSError:
        pass

    items.sort(key=lambda x: (0 if x.configured_pref is not None else 1, x.display_name.lower()))
    return items
