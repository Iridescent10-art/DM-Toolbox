try:
    from core.state_cleaner import is_dlss5_present
except ImportError:
    try:
        from apps.app2_mfg.core.state_cleaner import is_dlss5_present
    except ImportError:
        from .state_cleaner import is_dlss5_present
"""
IniConfigManager - Unified INI Configuration Manager & Real-Time Sync Engine.
Handles bi-directional synchronization between DM-Toolbox GUI and game directory INI configs
(OptiScaler.ini, ReShade.ini, RTXMFG-UI.ini, mfg_unlocker.ini).

OptiScaler v0.9.4+ rule: `OptiScaler.ini` is the ONLY legal config file. The legacy
`nvngx.ini` alias is detected by OptiScaler and triggers the in-game red warning
"nvngx.ini detected, please move over to using OptiScaler.ini and delete the old config",
so it is purged on every sync / deployment.
"""

import os
import re
import json
from pathlib import Path
from typing import Dict, Any, Optional, List, Tuple, Union

# OptiScaler v0.9.4-final configuration contract
OPTISCALER_INI_NAME = "OptiScaler.ini"
LEGACY_OPTISCALER_INI_NAME = "nvngx.ini"
OPTISCALER_MENU_SCALE_MIN = 0.5
OPTISCALER_MENU_SCALE_MAX = 2.0
DEFAULT_OPTISCALER_MENU_SCALE = 2.0  # 4K / 3840x2160 default recommendation
OPTISCALER_MENU_SCALE_CHOICES: Tuple[float, ...] = (1.0, 1.5, 2.0)

# Keys that DM-Toolbox wrote for older builds / wrong sections. v0.9.4 does not know them,
# so they are stripped to keep OptiScaler.ini 100% aligned with the official template.
LEGACY_OPTISCALER_KEYS: Tuple[Tuple[str, str], ...] = (
    ("FrameGen", "FGType"),                     # 0.8.x only; v0.9.4 uses FGOutput
    ("FrameGen", "FrameGenerationMultiplier"),   # lives in [XeFG] InterpolationCount
    ("FrameGen", "InterpolationCount"),          # lives in [XeFG]
    ("Hotfix", "UseDelayedInit"),                # real key belongs to [Dx11withDx12], not [Hotfix]
    ("Sharpness", "Enabled"),                    # [Sharpness] only has OverrideSharpness/Sharpness
    ("CAS", "Sharpness"),                        # sharpening value lives in [Sharpness]
    ("LoadDlls", "LoadReshade"),                 # v0.9.4 uses [Plugins] LoadReshade
    ("LoadDlls", "ReshadePath"),                 # v0.9.4 uses [Plugins]
)

LEGACY_OPTISCALER_SECTIONS: Tuple[str, ...] = (
    "LoadDlls",
)


DLSS_PRESET_MAP: Dict[str, int] = {
    "Default": 0,
    "0": 0,
    "M": 13,
    "Preset M": 13,
    "13": 13,
    "L": 12,
    "Preset L": 12,
    "12": 12,
    "K": 11,
    "Preset K": 11,
    "11": 11,
    "J": 10,
    "Preset J": 10,
    "10": 10,
    "F": 6,
    "Preset F": 6,
    "6": 6,
    "E": 5,
    "Preset E": 5,
    "5": 5,
    "D": 4,
    "Preset D": 4,
    "4": 4,
    "C": 3,
    "Preset C": 3,
    "3": 3,
    "B": 2,
    "Preset B": 2,
    "2": 2,
    "A": 1,
    "Preset A": 1,
    "1": 1,
}

MFG_TRANSFORMER_SR_PRESETS: Dict[str, int] = {"J": 10, "K": 11, "L": 12, "M": 13}
MFG_TRANSFORMER_SR_PRESET_NAMES: Dict[int, str] = {v: k for k, v in MFG_TRANSFORMER_SR_PRESETS.items()}

VK_KEY_MAP: Dict[str, int] = {
    "Backspace": 8,   # 0x08 VK_BACK
    "F11": 122,       # 0x7A VK_F11
    "Insert": 45,     # 0x2D VK_INSERT
    "Home": 36,       # 0x24 VK_HOME
    "End": 35,        # 0x23 VK_END
    "Delete": 46,     # 0x2E VK_DELETE
}


class IniConfigManager:
    """
    Unified INI Configuration Manager preserving all existing comments, blank lines,
    section order, and unmanaged keys while updating or injecting required key-values.
    """

    #: Structured outcome of the most recent Mode C forward sync (used by UI/patcher/tests).
    last_report: Dict[str, Any] = {}

    @staticmethod
    def read_ini_sections(file_path: Union[str, Path]) -> Dict[str, Dict[str, str]]:
        """
        Parse an INI file into a dictionary of {section: {key: value}},
        ignoring comments and preserving key/section casing.
        """
        path = Path(file_path)
        if not path.exists():
            return {}

        result: Dict[str, Dict[str, str]] = {}
        current_sec = ""

        try:
            with open(path, "r", encoding="utf-8", errors="ignore") as f:
                for line in f:
                    stripped = line.strip()
                    if not stripped or stripped.startswith(";") or stripped.startswith("#"):
                        continue
                    if stripped.startswith("[") and "]" in stripped:
                        current_sec = stripped[1:stripped.index("]")].strip()
                        if current_sec not in result:
                            result[current_sec] = {}
                        continue
                    if "=" in stripped:
                        k, v = stripped.split("=", 1)
                        if current_sec not in result:
                            result[current_sec] = {}
                        result[current_sec][k.strip()] = v.strip()
        except Exception:
            pass

        return result

    @staticmethod
    def write_ini_sections(file_path: Union[str, Path], updates: Dict[str, Dict[str, Any]]) -> bool:
        """
        Safely update or inject sections and key-values into an INI file.
        Preserves all comments, line formatting, and unmanaged fields.
        """
        path = Path(file_path)
        lines: List[str] = []
        if path.exists():
            try:
                with open(path, "r", encoding="utf-8", errors="ignore") as f:
                    lines = f.readlines()
            except Exception:
                lines = []

        # Normalized lookup: { SECTION_UPPER: (OrigSectionName, { KEY_UPPER: (OrigKeyName, str_val) }) }
        updates_normalized = {
            sec.strip().upper(): (
                sec.strip(),
                {k.strip().upper(): (k.strip(), str(v)) for k, v in kv.items()}
            )
            for sec, kv in updates.items()
        }

        out_lines: List[str] = []
        current_sec_upper: Optional[str] = ""
        written_keys: Dict[str, set] = {sec_u: set() for sec_u in updates_normalized}

        def flush_missing_keys(sec_upper: str):
            if sec_upper in updates_normalized:
                orig_sec, kv_map = updates_normalized[sec_upper]
                for k_upper, (orig_k, val) in kv_map.items():
                    if k_upper not in written_keys[sec_upper]:
                        out_lines.append(f"{orig_k}={val}\n")
                        written_keys[sec_upper].add(k_upper)

        for line in lines:
            stripped = line.strip()
            if stripped.startswith("[") and "]" in stripped:
                if current_sec_upper is not None:
                    flush_missing_keys(current_sec_upper)
                sec_name = stripped[1:stripped.index("]")].strip()
                current_sec_upper = sec_name.upper()
                out_lines.append(line)
                continue

            if current_sec_upper is not None and current_sec_upper in updates_normalized:
                if "=" in stripped and not stripped.startswith(";") and not stripped.startswith("#"):
                    k, v = stripped.split("=", 1)
                    k_clean = k.strip().upper()
                    orig_sec, kv_map = updates_normalized[current_sec_upper]
                    if k_clean in kv_map:
                        orig_k, new_val = kv_map[k_clean]
                        indent = line[:len(line) - len(line.lstrip())]
                        out_lines.append(f"{indent}{orig_k}={new_val}\n")
                        written_keys[current_sec_upper].add(k_clean)
                        continue

            out_lines.append(line)

        # Flush keys for the trailing section
        if current_sec_upper is not None:
            flush_missing_keys(current_sec_upper)

        # Append completely new sections that were never encountered in the file
        for sec_upper, (orig_sec, kv_map) in updates_normalized.items():
            if not any(k in written_keys[sec_upper] for k in kv_map):
                if out_lines and not out_lines[-1].endswith("\n\n"):
                    out_lines.append("\n")
                if orig_sec:
                    out_lines.append(f"[{orig_sec}]\n")
                for k_upper, (orig_k, val) in kv_map.items():
                    out_lines.append(f"{orig_k}={val}\n")
                    written_keys[sec_upper].add(k_upper)

        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            with open(path, "w", encoding="utf-8") as f:
                f.writelines(out_lines)
            return True
        except Exception:
            return False

    @staticmethod
    def remove_ini_keys(file_path: Union[str, Path], keys: List[Tuple[str, str]]) -> int:
        """
        Remove obsolete `Section/Key` lines from an INI while preserving every comment,
        blank line and unmanaged key. Returns the number of removed lines.
        """
        path = Path(file_path)
        if not path.exists() or not keys:
            return 0

        wanted: Dict[str, set] = {}
        for sec, key in keys:
            wanted.setdefault(sec.strip().upper(), set()).add(key.strip().upper())

        try:
            with open(path, "r", encoding="utf-8", errors="ignore") as f:
                lines = f.readlines()
        except Exception:
            return 0

        out_lines: List[str] = []
        current_sec = ""
        removed = 0
        for line in lines:
            stripped = line.strip()
            if stripped.startswith("[") and "]" in stripped:
                current_sec = stripped[1:stripped.index("]")].strip().upper()
                out_lines.append(line)
                continue
            if current_sec in wanted and "=" in stripped and not stripped.startswith(";"):
                key = stripped.split("=", 1)[0].strip().upper()
                if key in wanted[current_sec]:
                    removed += 1
                    continue
            out_lines.append(line)

        if removed:
            try:
                with open(path, "w", encoding="utf-8") as f:
                    f.writelines(out_lines)
            except Exception:
                return 0
        return removed

    @staticmethod
    def remove_ini_sections(file_path: Union[str, Path], sections: List[str]) -> int:
        """
        Removes entire sections (including header and content) from an INI.
        """
        path = Path(file_path)
        if not path.exists() or not sections:
            return 0
        target_secs = {s.strip().upper() for s in sections}
        try:
            with open(path, "r", encoding="utf-8", errors="ignore") as f:
                lines = f.readlines()
        except Exception:
            return 0
        out_lines: List[str] = []
        in_target_sec = False
        removed = 0
        for line in lines:
            stripped = line.strip()
            if stripped.startswith("[") and "]" in stripped:
                sec_name = stripped[1:stripped.index("]")].strip().upper()
                in_target_sec = (sec_name in target_secs)
                if in_target_sec:
                    removed += 1
                    continue
            if in_target_sec:
                removed += 1
                continue
            out_lines.append(line)
        if removed:
            try:
                with open(path, "w", encoding="utf-8") as f:
                    f.writelines(out_lines)
            except Exception:
                return 0
        return removed

    # ---------------- Mode C (OptiScaler / XeSS 2.0 / FSR 3.1) Sync ----------------
    @staticmethod
    def normalize_menu_scale(value: Any) -> str:
        """Clamp the in-game ImGui menu scale to OptiScaler's legal 0.5 - 2.0 range."""
        try:
            scale = float(value)
        except (TypeError, ValueError):
            scale = DEFAULT_OPTISCALER_MENU_SCALE
        if scale != scale:  # NaN guard
            scale = DEFAULT_OPTISCALER_MENU_SCALE
        scale = max(OPTISCALER_MENU_SCALE_MIN, min(OPTISCALER_MENU_SCALE_MAX, scale))
        return f"{scale:.1f}"

    @classmethod
    def ensure_xemfg_plugin(cls, target_dir: Union[str, Path]) -> bool:
        """
        Ensure OptiScaler 10 backend and OptiScaler\\plugins\\MFGUnlocker.asi are present in target game
        directory so XeSS 2.0 multi-frame generation (XeMFG 2X/3X/4X) functions seamlessly.
        """
        try:
            target = Path(target_dir)
            if not target.exists():
                return False

            from core.updater import ComponentUpdater
            from core.models import BackendType
            updater = ComponentUpdater()

            # 1. Deploy OptiScaler 10 backend folder if missing or incomplete
            opti_cached = updater.get_latest_cached_file(BackendType.OPTISCALER_FSR)
            if opti_cached:
                cached_opti_dir = Path(opti_cached).parent
                cached_sub = cached_opti_dir / "OptiScaler"
                target_sub = target / "OptiScaler"
                if cached_sub.exists() and not target_sub.exists():
                    shutil.copytree(cached_sub, target_sub)

                # Upgrade existing proxy dll if old
                for p_name in ["dxgi.dll", "version.dll", "winmm.dll"]:
                    p_file = target / p_name
                    if p_file.exists():
                        try:
                            if p_file.stat().st_size != Path(opti_cached).stat().st_size:
                                shutil.copy2(opti_cached, p_file)
                        except Exception:
                            pass

            # 2. Deploy dashdogy MFGUnlocker.asi
            plugins_dir = target / "OptiScaler" / "plugins"
            asi_path = plugins_dir / "MFGUnlocker.asi"
            mfg_dll = updater.get_latest_cached_file(BackendType.STANDALONE)
            if not mfg_dll or not os.path.exists(mfg_dll):
                for v_tag in ["v1.8.2", "v1.7.2", "v1.7.1", "v1.7.0", "v1.6.1"]:
                    emb_mfg = Path(__file__).resolve().parent.parent / "embedded_components" / "dashdogy" / v_tag / "MFGUnlocker.dll"
                    if emb_mfg.exists():
                        mfg_dll = str(emb_mfg)
                        break
            if mfg_dll and os.path.exists(mfg_dll):
                plugins_dir.mkdir(parents=True, exist_ok=True)
                if not asi_path.exists() or asi_path.stat().st_size != Path(mfg_dll).stat().st_size:
                    shutil.copy2(mfg_dll, asi_path)
            return True
        except Exception:
            return False

    @classmethod
    def detect_xefg_max_interpolations(cls, target_dir: Union[str, Path]) -> Optional[int]:
        """
        Scan OptiScaler.log for libxess_fg's reported Max supported interpolations.
        Reads both the beginning (initialization) and end of the log to support large log files.
        """
        log_path = Path(target_dir) / "OptiScaler.log"
        if not log_path.exists():
            return 5
        try:
            size = log_path.stat().st_size
            with open(log_path, "rb") as f:
                head = f.read(min(size, 2 * 1024 * 1024)).decode("utf-8", errors="ignore")
                tail = ""
                if size > 2 * 1024 * 1024:
                    f.seek(max(0, size - 2 * 1024 * 1024))
                    tail = f.read().decode("utf-8", errors="ignore")
            matches = re.findall(r"Max supported interpolations:\s*(\d+)", head + "\n" + tail)
            if matches:
                return max(1, min(5, int(matches[-1])))
        except Exception:
            pass
        return 5

    @classmethod
    def resolve_interpolation_count(cls, target_dir: Union[str, Path], fg_output: str, requested: Any) -> Tuple[int, Optional[int], bool]:
        """
        Return (effective, max_supported, clamped).
        - FSR 3.1 FG / Nukem9 bridge only supports 2X (1 interpolated frame).
        - XeFG is capped by libxess_fg's Max supported interpolations (default 5 for 6X).
        """
        try:
            requested = int(requested)
        except (TypeError, ValueError):
            requested = 2
        requested = max(1, min(5, requested))

        if str(fg_output).strip().lower() != "xefg":
            return 1, None, requested != 1

        target = Path(target_dir)
        cls.ensure_xemfg_plugin(target)

        xefg_max = cls.detect_xefg_max_interpolations(target) or 5
        effective = min(requested, xefg_max)
        return effective, xefg_max, effective != requested

    @classmethod
    def purge_legacy_nvngx_ini(cls, target_dir: Union[str, Path]) -> bool:
        """
        Delete the legacy `nvngx.ini` alias. OptiScaler v0.9.4 detects it and keeps showing
        "nvngx.ini detected, please move over to using OptiScaler.ini and delete the old config".
        """
        legacy = Path(target_dir) / LEGACY_OPTISCALER_INI_NAME
        if not legacy.exists():
            return False
        try:
            legacy.unlink()
            return True
        except PermissionError:
            try:
                os.chmod(legacy, 0o666)
                legacy.unlink()
                return True
            except Exception:
                return False
        except Exception:
            return False

    @staticmethod
    def _resolve_mfg_dlss_sr_preset(dlss_p: str, has_dlss5: bool, gpu_name: str = "") -> int:
        """
        Resolve the Transformer SR preset code (10=J, 11=K, 12=L, 13=M, 0=none)
        for MFGUnlocker.asi's RTXMFG-Universal.json ``dlssSrPreset`` field.
        """
        raw = str(dlss_p or "").strip()
        is_default = raw.lower() in ("default", "0", "none", "")
        if not is_default:
            enum_val = DLSS_PRESET_MAP.get(raw)
            if enum_val is None:
                enum_val = DLSS_PRESET_MAP.get(raw.upper())
            if enum_val in MFG_TRANSFORMER_SR_PRESET_NAMES:
                return int(enum_val)
            return 0

        if has_dlss5:
            try:
                from core.optiscaler_config import get_adaptive_default_dlss_preset
            except (ModuleNotFoundError, ImportError):
                try:
                    from apps.app2_mfg.core.optiscaler_config import get_adaptive_default_dlss_preset
                except (ModuleNotFoundError, ImportError):
                    from .optiscaler_config import get_adaptive_default_dlss_preset
            adaptive = str(get_adaptive_default_dlss_preset(gpu_name or None)).strip().upper()
            return MFG_TRANSFORMER_SR_PRESETS.get(adaptive, 11)

        return 0

    @classmethod
    def sync_mode_b_forward(
        cls,
        target_dir: Union[str, Path],
        preset: Dict[str, Any],
        exe_name: Optional[str] = None,
        force_dlss5_coexistence: bool = False,
    ) -> bool:
        """
        Forward sync Mode B (OptiScaler / XeSS 2.0 / FSR 3.1) parameters into TargetExeDir/OptiScaler.ini.

        ``force_dlss5_coexistence`` is used while DLSS 5 is being injected: at that
        moment ReShade/addon are not on disk yet, so ``is_dlss5_present()`` is still
        false and the standalone policy would be written (LoadReshade=auto,
        HookOriginalNvngxOnly=auto, SkipResizeBuffers=auto) - exactly the state that
        makes a second ReShade load and breaks the XeFG swapchain.
        """
        return cls._sync_optiscaler_forward_impl(
            target_dir, preset, exe_name, force_dlss5_coexistence=force_dlss5_coexistence
        )

    sync_mode_c_forward = sync_mode_b_forward  # backward compat alias
    sync_optiscaler_forward = sync_mode_b_forward

    @classmethod
    def _sync_optiscaler_forward_impl(
        cls,
        target_dir: Union[str, Path],
        preset: Dict[str, Any],
        exe_name: Optional[str] = None,
        force_dlss5_coexistence: bool = False,
    ) -> bool:
        """
        Forward sync the Mode C preset into the ONE legal config file: `OptiScaler.ini`.

        OptiScaler v0.9.4-final contract (verified against the official bundled template and
        a real yysls 4K in-game session):
        - [FrameGen] Enabled / FGInput / FGOutput are consumed at D3D12 init, so they must be
          correct BEFORE launch. FGType / FrameGenerationMultiplier do not exist in v0.9.4.
        - [XeFG] InterpolationCount is the MFG multiplier (1=2X, 2=3X, 3=4X). libxess_fg
          clamps it to "Max supported interpolations"; asking for more leaves the menu stuck
          on "Restart the game to apply correct XeFG settings!".
        - [Menu] Scale is 0.5 - 2.0 (default 1.0 = unreadable on 4K). We write 2.0 by default
          and let the user pick 1.0 / 1.5 / 2.0 from the Mode C panel.
        - [Sharpness] OverrideSharpness + Sharpness carry the RCAS value. [CAS] Sharpness and
          [Sharpness] Enabled are not v0.9.4 keys and are stripped from legacy files.
        - `nvngx.ini` is never written and is deleted, silencing the red warning banner.

        Crash-prevention guards kept:
        - TargetProcessName isolates the game from launchers / crash handlers
        - SkipFirstFrames = 5 avoids Splash/SwapChain crashes in the Messiah engine
        - EarlyHooking = false avoids premature D3D12 root signature corruption
        - Dxgi = false on RTX 40/50 avoids driver-level hijacking conflicts
        """
        target = Path(target_dir)
        if not target.exists():
            return False

        fg_output = str(preset.get("fg_output", "xefg")).strip().lower()
        fg_input = str(preset.get("fg_input", "dlssg")).strip().lower()
        requested_interpolation = preset.get("interpolation_count", 2)
        try:
            requested_interpolation = int(requested_interpolation)
        except (TypeError, ValueError):
            requested_interpolation = 1

        # dashdogy Universal MFG Unlocker (OptiScaler/plugins/MFGUnlocker.asi)
        # patches libxess_fg's interpolation ceiling before OptiScaler queries it,
        # so the "Max supported interpolations = 1" clamp no longer applies and
        # 3X/4X XeFG becomes reachable on non-Arc GPUs. Only skip the clamp when
        # the unlocker is actually deployed.
        unlock_mfg = bool(preset.get("unlock_mfg", True))
        unlocker_present = (
            (target / "OptiScaler" / "plugins" / "MFGUnlocker.asi").exists()
            or (target / "OptiScaler" / "plugins" / "MFGUnlocker-loadlate.asi").exists()
        )
        if fg_output == "xefg" and unlock_mfg and unlocker_present:
            effective_interpolation = max(1, min(3, requested_interpolation))  # XeFG ceiling is 4X
            xefg_max = 3
            interpolation_clamped = effective_interpolation != requested_interpolation
        else:
            effective_interpolation, xefg_max, interpolation_clamped = cls.resolve_interpolation_count(
                target, fg_output, requested_interpolation
            )
        menu_scale = cls.normalize_menu_scale(preset.get("menu_scale", DEFAULT_OPTISCALER_MENU_SCALE))
        dx12_upscaler = preset.get("dx12_upscaler", "auto")
        rcas_enabled = bool(preset.get("rcas_enabled", False))
        rcas_sharpness = float(preset.get("rcas_sharpness", 0.0))
        sharp_str = f"{rcas_sharpness:.1f}" if not rcas_enabled else f"{rcas_sharpness:.2f}"

        dlss_p = str(preset.get("dlss_preset", "Default")).strip()
        is_dlss_default = dlss_p.lower() in ["default", "0", "none", ""]

        if is_dlss_default:
            dlss_sec = {
                "RenderPresetOverride": "false",
                "UseGenericAppIdWithDlss": "false",
                "RenderPresetForAll": "0",
                "RenderPresetDLAA": "0",
                "RenderPresetUltraQuality": "0",
                "RenderPresetQuality": "0",
                "RenderPresetBalanced": "0",
                "RenderPresetPerformance": "0",
                "RenderPresetUltraPerformance": "0"
            }
        else:
            enum_val = str(DLSS_PRESET_MAP.get(dlss_p, 13))
            dlss_sec = {
                "RenderPresetOverride": "true",
                "UseGenericAppIdWithDlss": "true",
                "RenderPresetForAll": enum_val,
                "RenderPresetDLAA": enum_val,
                "RenderPresetUltraQuality": enum_val,
                "RenderPresetQuality": enum_val,
                "RenderPresetBalanced": enum_val,
                "RenderPresetPerformance": enum_val,
                "RenderPresetUltraPerformance": enum_val
            }

        multiplier_num = effective_interpolation + 1  # 1->2X, 2->3X, 3->4X

        # Check GPU vendor
        try:
            from core.utils import get_system_gpu_name, is_rtx_40_or_newer
            gpu_name = get_system_gpu_name()
            is_rtx40_50 = is_rtx_40_or_newer(gpu_name)
        except Exception:
            gpu_name = ""
            # Unknown GPU: assume a pre-Ada card, because that is the architecture
            # that needs StreamlineSpoofing=auto to keep the DLSS menu alive.
            is_rtx40_50 = False
        is_nvidia = "nvidia" in gpu_name.lower() or "geforce" in gpu_name.lower() or "rtx" in gpu_name.lower() or "gtx" in gpu_name.lower()

        menu_key = str(preset.get("menu_key", "Insert")).strip()
        if menu_key in VK_KEY_MAP:
            vk_code = VK_KEY_MAP[menu_key]
        else:
            try:
                from apps.app6_dlss5.engine.graphics_probe import label_to_vk
                vk_code = label_to_vk(menu_key, 45)
            except Exception:
                try:
                    vk_code = int(menu_key, 0)
                except Exception:
                    vk_code = 45

        # 1. Update the ONE legal config file: OptiScaler.ini
        opti_ini = target / OPTISCALER_INI_NAME
        has_dlss5 = is_dlss5_present(target) or bool(force_dlss5_coexistence)

        frame_gen_sec = {
            "Enabled": "true",
            "FGInput": fg_input,
            "FGOutput": fg_output,
        }

        if has_dlss5:
            # DLSS 5 coexistence contract (v1.3.8):
            #
            # DLSS 5 owns super resolution / neural reconstruction. OptiScaler must
            # therefore stay a *pure frame-generation* layer, but it must NOT block
            # the game's DLSS calls - the RenoDX DLSS 5 addon replaces the DLSS
            # runtime from inside that very call chain. Writing [DLSS] Enabled=false
            # (the previous "fix") made OptiScaler swallow NVSDK_NGX_D3D12_CreateFeature,
            # so the addon never saw the game's DLSS call and the engine dereferenced
            # the failed feature handle -> 0xC0000005 on scene load when both patches
            # were injected.
            #
            # Dx12Upscaler=dlss keeps that chain: OptiScaler hooks NGX, forwards to
            # the original nvngx (where the DLSS 5 addon sits) and only takes over
            # the DLSS-G -> XeFG frame generation path. "none" is not a legal value
            # in the bundled OptiScaler template and made the parser fall back to
            # auto-detection (FSR/XeSS), which is what removed the in-game DLSS menu.
            dlss_sec = {
                "Enabled": "true",
                "RenderPresetOverride": "false",
                "UseGenericAppIdWithDlss": "false",
                "RenderPresetForAll": "0",
                "RenderPresetDLAA": "0",
                "RenderPresetUltraQuality": "0",
                "RenderPresetQuality": "0",
                "RenderPresetBalanced": "0",
                "RenderPresetPerformance": "0",
                "RenderPresetUltraPerformance": "0"
            }
            dlssd_sec = {
                "RenderPresetOverride": "false",
                "RenderPresetForAll": "0",
            }
            upscalers_sec = {
                "Dx12Upscaler": "dlss"
            }
            hooks_sec = {
                # Explicitly reset the key: older DM-Toolbox builds wrote true here
                # for coexistence, which made OptiScaler skip the game-local NGX
                # modules (where the DLSS 5 addon lives) and broke the DLSS chain.
                "HookOriginalNvngxOnly": "false",
                "EarlyHooking": "false",
                # Keep ntdll-level hooks in DLSS 5 coexistence (OptiScaler default)
                # rather than kernel32/kernelbase Detours wrappers that collide with
                # ReShade/DLSS 5 hooks in games like Forza Horizon 6.
                "UseNtdllHooks": "true"
            }
            plugins_sec = {
                # MFGUnlocker.asi (dashdogy Universal MFG Unlocker) is what lifts the
                # XeFG 2X ceiling; it must be loadable for 3X/4X. Users who hit a
                # startup hook conflict with the DLSS 5 addon can turn it off in the
                # Mode C panel (unlock_mfg=False) and fall back to plain 2X XeFG.
                "LoadAsiPlugins": "true",
                "LoadReshade": "false"
            }
            # XeFG own swapchain must survive the ReShade/DLSS 5 present path.
            # NOTE: the key lives in [FrameGen] in OptiScaler 0.9.x - writing it
            # into [XeFG] (as earlier builds did) is silently ignored by the parser.
            # DisableHudless=true avoids a use-after-free crash in XeFG_Dx12::SetResource
            # (ID3D12Resource::GetDesc -> 0xC0000005) when games toggle DLSS-G eOff on
            # loading/login screens while ReShade owns swapchain ResizeBuffers.
            frame_gen_sec.update({
                "PreserveSwapChain": "true",
                "SkipResizeBuffers": "true",
                "AllowedFrameAhead": "1",
                "DisableHudless": "true",
            })
            xefg_sec = {
                # yysls and most Streamline titles hand DLSS dilated (low-res) motion
                # vectors. libxess_fg's pre-ini checks then abort with
                # "Requires disabling dilated motion vectors" and the in-game toggle
                # stays greyed out, so the bypass must stay on for XeFG to run at all.
                "IgnoreInitChecks": "true",
                "InterpolationCount": str(effective_interpolation),
                "OverrideInterpolationCount": str(effective_interpolation),
                "DepthInverted": "true",
            }
            fsrfg_sec = {
                "UseMutexForSwapchain": "true"
            }
            optifg_sec = {
                # DisableHudless=true already bypasses HUDless; disabling HUDFix
                # resource tracking avoids D3D12 command-list contention / TDR
                # hangs (e.g. FH6 FHC01 DXGI_ERROR_DEVICE_HUNG) alongside DLSS 5.
                "DisableHUDFix": "true"
            }
            nvapi_sec = {
                # Avoid NVIDIA OTA plugin version mismatch (FGID-09) next to DLSS 5.
                "DisableOTA": "true"
            }
        else:
            dlss_sec["Enabled"] = "true"
            dlssd_sec = {
                "RenderPresetOverride": "false",
                "RenderPresetForAll": "0",
            }
            upscalers_sec = {
                "Dx12Upscaler": dx12_upscaler if dx12_upscaler in ("auto", "dlss", "xess", "fsr31") else "auto"
            }
            hooks_sec = {
                "EarlyHooking": "false",
                "UseNtdllHooks": "false"
            }
            plugins_sec = {
                "LoadAsiPlugins": "true",
                "LoadReshade": "auto"
            }
            frame_gen_sec["DisableHudless"] = "auto"
            xefg_sec = {
                # Same bypass without DLSS 5: games that feed dilated MVs would
                # otherwise keep XeFG at OFF no matter what the UI says.
                "IgnoreInitChecks": "true",
                "InterpolationCount": str(effective_interpolation),
                "OverrideInterpolationCount": str(effective_interpolation),
                "DepthInverted": "true",
            }
            fsrfg_sec = {}
            optifg_sec = {
                "DisableHUDFix": "auto"
            }
            nvapi_sec = {
                "DisableOTA": "auto"
            }

        libraries_sec: Dict[str, str] = {
            "OptiDllPath": "auto",
            "NvngxPath": "auto",
        }
        # Point OptiScaler at the game's own nvngx_dlss.dll. Titles ship it at the
        # game root, in Streamline/, or deeper inside the engine tree; when the
        # lookup misses, OptiScaler logs "nvngx_dlss.dll not found, disabling DLSS",
        # the in-game DLSS menu disappears and DLSS 5 has nothing to hook.
        # The path is relative to the game root and uses backslashes, exactly like
        # the overrides documented in the bundled OptiScaler.ini [Libraries] block.
        try:
            from core.coexistence import find_dlss_runtime
        except Exception:  # pragma: no cover - package layout differences
            from apps.app2_mfg.core.coexistence import find_dlss_runtime  # type: ignore
        try:
            dlss_runtime = find_dlss_runtime(target)
        except Exception:
            dlss_runtime = {}
        dlss_rel = dlss_runtime.get("nvngx_dlss.dll")
        if dlss_rel:
            libraries_sec["NvngxDlssPath"] = dlss_rel
        dlssg_rel = dlss_runtime.get("nvngx_dlssg.dll")
        if dlssg_rel:
            # Folder that holds the NGX feature DLLs (nvngx_dlssg.dll lives beside
            # nvngx_dlss.dll in Streamline/ or at the game root).
            feature_dir = str(Path(dlssg_rel).parent).replace("/", "\\")
            libraries_sec["NvngxFeaturePath"] = feature_dir if feature_dir not in ("", ".") else "auto"

        opti_updates: Dict[str, Dict[str, str]] = {
            "FrameGen": frame_gen_sec,
            "XeFG": xefg_sec,
            "DLSSG": {
                "InterpolationCount": str(effective_interpolation),
                "OverrideInterpolationCount": str(effective_interpolation),
            },
            "Plugins": plugins_sec,
            "Upscalers": upscalers_sec,
            "DLSS": dlss_sec,
            "DLSSD": dlssd_sec,
            "Libraries": libraries_sec,
            "Inputs": {
                # Coexistence: OptiScaler must NOT hook the game's NVNGX DLSS path.
                # The DLSS 5 RenoDX addon owns NVSDK_NGX_D3D12_CreateFeature/evaluate
                # and initializes its own NR pipeline there. When OptiScaler hooks the
                # same call it creates a feature of its own first, the vendor NGX
                # answers NVSDK_NGX_Result_FAIL_NotInitialized (0xBAD00007) and
                # OptiScaler falls back to FSR/XeSS - the game then renders with FSR
                # while DLSS 5 never receives the DLSS frame. With DLSS inputs left
                # alone the game's own DLSS call reaches RenoDX untouched, DLSS 5 does
                # the super resolution and OptiScaler only translates DLSS-G to XeFG.
                "EnableDlssInputs": "false" if has_dlss5 else "true"
            },
            "CAS": {
                "Enabled": "true" if rcas_enabled else "false"
            },
            "Sharpness": {
                "OverrideSharpness": "true" if rcas_enabled else "false",
                "Sharpness": sharp_str
            },
            "Hotfix": {
                "SkipFirstFrames": "5",
                "CheckForUpdate": "false",
                "CreateD3D12DeviceForLuma": "false",
                "SimulateWaitableObject": "false"
            },
            "Hooks": hooks_sec,
            "OptiFG": optifg_sec,
            "NvApi": nvapi_sec,
            "Spoofing": {
                "Dxgi": "false" if is_rtx40_50 else "auto",
                # StreamlineSpoofing must stay "auto" on pre-Ada cards even while
                # DLSS 5 is injected: it is what makes Streamline see an Ada-class
                # device and keep the native DLSS/DLSS-G menus enabled. Writing
                # "false" here (the old coexistence branch did) removed the in-game
                # DLSS super-resolution entry and the XeFG motion-vector input with it.
                "StreamlineSpoofing": "false" if is_rtx40_50 else "auto",
                "DxgiFactoryWrapping": "false",
                # Prevent Vulkan spoofing / extension hooks from touching DLSS 5 NR's
                # internal Vulkan optical-flow device during coexistence.
                "Vulkan": "false" if has_dlss5 else "auto",
                "VulkanExtensionSpoofing": "false" if has_dlss5 else "auto",
            },
            "fakenvapi": {
                # Coexistence with DLSS 5: never emulate an NVAPI device. The neural
                # reconstruction runtime (nvngx_dlssnr.dll) queries the real adapter
                # through NVAPI to pick its kernels; a faked device makes it load
                # kernels the physical GPU cannot execute and crash on the first frame.
                "UseFakenvapi": "false" if (is_nvidia or has_dlss5) else "auto"
            },
            "Menu": {
                # OptiScaler refuses to create its D3D12/FG hooks when the overlay
                # menu is disabled ("without this option OptiScaler will disable all
                # FG features" - bundled template, [Menu] OverlayMenu). Keeping it on
                # is what makes XeFG usable next to DLSS 5; the splash banner and the
                # FPS overlay stay off, and the shortcut only opens the panel on demand.
                "OverlayMenu": "true",
                "Scale": menu_scale,
                "ShortcutKey": str(vk_code),
                "DisableSplash": "true" if has_dlss5 else "false",
                "ShowFps": "false",
                "UseHQFont": "true",
                "TTFFontPath": r"C:\Windows\Fonts\msyh.ttc",
                "FontSize": "15.0"
            },
            "Log": {
                "LogToFile": "true",
                "LogLevel": "1"
            }
        }
        if fsrfg_sec:
            opti_updates["FSRFG"] = fsrfg_sec

        if exe_name:
            opti_updates["ProcessFilter"] = {
                "TargetProcessName": os.path.basename(exe_name)
            }

        ok_opti = cls.write_ini_sections(opti_ini, opti_updates)

        # In coexistence mode, automatically synchronize DLSS 5 hook point to Upscaled mode (0)
        # to prevent DLSS 5 Present hook from colliding with XeFG synthetic swapchain.
        if has_dlss5:
            cls.sync_dlss5_hook_point(target, hook_point="0")

        # Ensure silenced mfg_unlocker.ini is always synced to OptiScaler/plugins/ so ASI plugin UI never pops up,
        # and write companion RTXMFG-Universal.json so MFGUnlocker.asi actually receives dlssSrPreset & optiScalerUi.
        plugins_dir = target / "OptiScaler" / "plugins"
        asi_file = plugins_dir / "MFGUnlocker.asi"
        mfg_sr_preset = cls._resolve_mfg_dlss_sr_preset(dlss_p, has_dlss5=has_dlss5, gpu_name=gpu_name)
        if asi_file.exists():
            mfg_updates = {
                "Overlay": {
                    "OverlayMenu": "false",
                    "EnableImGui": "0",
                    "EnableUI": "0",
                    "ToggleKey": "0"
                },
                "General": {
                    "OverlayMenu": "false",
                    "EnableImGui": "0",
                    "EnableUI": "0",
                    "Multiplier": str(multiplier_num),
                    "Preset": dlss_p if not is_dlss_default else "Default",
                    "DLSSPreset": dlss_p if not is_dlss_default else "Default",
                    "RenderPreset": str(DLSS_PRESET_MAP.get(dlss_p, 13)) if not is_dlss_default else "0"
                },
                "Compatibility": {
                    "GpuNameOverride": "0"
                }
            }
            cls.write_ini_sections(plugins_dir / "mfg_unlocker.ini", mfg_updates)

            companion_json = {
                "followGame": True,
                "mode": "follow",
                "multiplier": max(2, min(6, int(multiplier_num))),
                "dynamicTargetFrameRate": 0,
                "dlssgPreset": 0,
                "dlssgDefaults": 1,
                "dlssSrPreset": mfg_sr_preset,
                "optiScalerUi": "optiscaler",
            }
            try:
                with open(target / "RTXMFG-Universal.json", "w", encoding="utf-8") as f:
                    json.dump(companion_json, f, indent=2, ensure_ascii=False)
            except Exception:
                pass

        # 2. Strip keys that do not exist in v0.9.4 (written by older DM-Toolbox builds).
        cls.remove_ini_keys(opti_ini, LEGACY_OPTISCALER_KEYS)
        if has_dlss5:
            # PreserveSwapChain belongs to [FrameGen]; older coexistence builds
            # injected it into [XeFG] where OptiScaler never reads it.
            cls.remove_ini_keys(opti_ini, [("XeFG", "PreserveSwapChain")])
        cls.remove_ini_sections(opti_ini, list(LEGACY_OPTISCALER_SECTIONS))

        # 3. Never keep a second config: OptiScaler keeps showing the red
        #    "nvngx.ini detected" banner while the legacy alias exists.
        nvngx_purged = cls.purge_legacy_nvngx_ini(target)

        warnings: List[str] = []
        if has_dlss5 and not is_dlss_default and mfg_sr_preset == 0:
            warnings.append(
                f"DLSS 5 共存模式下仅支持通过 MFGUnlocker.asi 下发 Transformer 超分预设 (J/K/L/M)，"
                f"当前所选预设 ({dlss_p}) 无法在共存模式下强制覆盖。"
            )
        if interpolation_clamped:
            if fg_output == "xefg":
                warnings.append(
                    f"本机 libxess_fg 最高支持 {((xefg_max or 1) + 1)}X 插帧，已将 {requested_interpolation + 1}X "
                    f"自动下调为 {effective_interpolation + 1}X，避免游戏内出现 "
                    f"Restart the game to apply correct XeFG settings! 黄字警告。"
                )
                if (xefg_max or 1) <= 1:
                    warnings.append(
                        "当前显卡的 Intel XeFG 只支持 2X（libxess_fg 报告 Max supported interpolations = 1，"
                        "常见于非 Arc 显卡）。如需 3X/4X 原生多倍插帧，请改用"
                        "【模式 A: dashdogy MFG-Unlocker】（RTX 40/50）或【模式 C: dlssg_for_sm86】（RTX 20/30），XeFG 通道无法突破该硬件上限。"
                    )
            else:
                warnings.append(
                    f"{fg_output.upper()} 通道固定为 2X 双倍插帧，已将 {requested_interpolation + 1}X 自动锁定为 2X。"
                )
        if nvngx_purged:
            warnings.append("已删除遗留的 nvngx.ini，仅保留唯一的 OptiScaler.ini。")


        cls.last_report = {
            "ini_path": str(opti_ini),
            "fg_output": fg_output,
            "fg_input": fg_input,
            "multiplier": multiplier_num,
            "requested_interpolation_count": requested_interpolation,
            "interpolation_count": effective_interpolation,
            "xefg_max_interpolations": xefg_max,
            "interpolation_clamped": interpolation_clamped,
            "dlss_sr_preset": mfg_sr_preset,
            "menu_scale": menu_scale,
            "menu_shortcut": vk_code,
            "nvngx_ini_removed": nvngx_purged,
            "nvngx_ini_present": (target / LEGACY_OPTISCALER_INI_NAME).exists(),
            "warnings": warnings,
        }

        return ok_opti

    @classmethod
    def read_mode_c_reverse(cls, target_dir: Union[str, Path]) -> Optional[Dict[str, Any]]:
        """
        Reverse sync from the ONE legal `OptiScaler.ini`.

        A legacy `nvngx.ini` is only read as a one-time migration fallback when no
        `OptiScaler.ini` exists yet; as soon as the real file is present the alias is deleted.
        """
        target = Path(target_dir)
        opti_ini = target / OPTISCALER_INI_NAME
        legacy_ini = target / LEGACY_OPTISCALER_INI_NAME

        if opti_ini.exists():
            data = cls.read_ini_sections(opti_ini)
            # Bidirectional sync cleanup: kill the red "nvngx.ini detected" banner.
            cls.purge_legacy_nvngx_ini(target)
        elif legacy_ini.exists():
            data = cls.read_ini_sections(legacy_ini)
        else:
            return None

        if not data:
            return None

        preset: Dict[str, Any] = {}

        # Parse FrameGen section (v0.9.4 uses FGOutput; FGType is 0.8.x legacy)
        fg_sec = data.get("FrameGen", {})
        if "FGOutput" in fg_sec:
            preset["fg_output"] = fg_sec["FGOutput"].strip().lower()
        elif "FGType" in fg_sec:
            preset["fg_output"] = fg_sec["FGType"].strip().lower()

        if "FGInput" in fg_sec:
            preset["fg_input"] = fg_sec["FGInput"].strip().lower()

        # Parse Multiplier / InterpolationCount (1=2X, 2=3X, 3=4X)
        xefg_sec = data.get("XeFG", {})
        if "InterpolationCount" in xefg_sec:
            try:
                preset["interpolation_count"] = max(1, min(5, int(xefg_sec["InterpolationCount"])))
            except Exception:
                pass
        elif "FrameGenerationMultiplier" in fg_sec:
            try:
                mult = int(fg_sec["FrameGenerationMultiplier"])
                preset["interpolation_count"] = max(1, min(3, mult - 1))
            except Exception:
                pass

        # Parse Upscaler
        up_sec = data.get("Upscalers", {})
        if "Dx12Upscaler" in up_sec:
            preset["dx12_upscaler"] = up_sec["Dx12Upscaler"].strip().lower()

        # Parse CAS & Sharpness
        cas_sec = data.get("CAS", {})
        sharp_sec = data.get("Sharpness", {})
        if "Enabled" in cas_sec:
            preset["rcas_enabled"] = (cas_sec["Enabled"].lower() == "true")
        elif "OverrideSharpness" in sharp_sec:
            preset["rcas_enabled"] = (sharp_sec["OverrideSharpness"].lower() == "true")

        if "Sharpness" in sharp_sec:
            try:
                preset["rcas_sharpness"] = float(sharp_sec["Sharpness"])
            except Exception:
                pass

        # Parse DLSS preset
        dlss_sec = data.get("DLSS", {})
        inputs_sec = data.get("Inputs", {})
        inv_dlss = {13: "M", 12: "L", 11: "K", 10: "J", 6: "F", 5: "E", 4: "D", 3: "C", 2: "B", 1: "A", 0: "Default"}
        parsed_preset: Optional[str] = None
        if dlss_sec.get("RenderPresetOverride", "").lower() == "true":
            raw_p = dlss_sec.get("RenderPresetForAll", "0")
            try:
                p_int = int(raw_p)
                if p_int > 0:
                    parsed_preset = inv_dlss.get(p_int, "Default")
            except Exception:
                pass

        if parsed_preset is None:
            univ_json = target / "RTXMFG-Universal.json"
            if univ_json.exists():
                try:
                    with open(univ_json, "r", encoding="utf-8") as f:
                        u_data = json.load(f)
                    sr_val = int(u_data.get("dlssSrPreset", 0) or 0)
                    if sr_val in MFG_TRANSFORMER_SR_PRESET_NAMES:
                        parsed_preset = MFG_TRANSFORMER_SR_PRESET_NAMES[sr_val]
                except Exception:
                    pass

        if parsed_preset is not None:
            preset["dlss_preset"] = parsed_preset
        elif inputs_sec.get("EnableDlssInputs", "").strip().lower() != "false":
            preset["dlss_preset"] = "Default"

        # Parse Menu shortcut key + menu scale
        menu_sec = data.get("Menu", {})
        if "ShortcutKey" in menu_sec:
            raw_key = menu_sec["ShortcutKey"]
            inv_keys = {8: "Backspace", 122: "F11", 45: "Insert", 36: "Home", 35: "End", 46: "Delete"}
            try:
                vk_int = int(raw_key, 0)
                if vk_int in inv_keys:
                    preset["menu_key"] = inv_keys[vk_int]
                elif vk_int > 0:
                    try:
                        from apps.app6_dlss5.engine.graphics_probe import vk_to_label
                        preset["menu_key"] = vk_to_label(vk_int, "optiscaler")
                    except Exception:
                        preset["menu_key"] = str(vk_int)
            except Exception:
                pass

        if "Scale" in menu_sec:
            try:
                preset["menu_scale"] = max(
                    OPTISCALER_MENU_SCALE_MIN,
                    min(OPTISCALER_MENU_SCALE_MAX, float(menu_sec["Scale"]))
                )
            except Exception:
                pass

        return preset if preset else None

    @classmethod
    def sync_dlss5_hook_point(cls, target_dir: Union[str, Path], hook_point: str = "0") -> bool:
        """
        Synchronizes DLSS 5 hook point between Present (2) and Upscaled (0) mode.
        When coexisting with Mode B/C (XeSS FG / OptiScaler), delegates to app6_dlss5's
        unified sync so Mode A DirectNeuralRenderingHookStage ('1') and SF PLUS
        nvngx_dlssnr.ini (EnableNR=1) never get overwritten to 0 (disabled).
        """
        try:
            from apps.app6_dlss5.engine.injector import sync_dlss5_hook_point as _unified_sync
            return bool(_unified_sync(target_dir, hook_point=hook_point))
        except Exception:
            pass

        target = Path(target_dir)
        if not target.exists() or not target.is_dir():
            return False

        str_hook = str(hook_point)
        if str_hook == "2":
            mode_a_stage, mode_b_stage, always_pres = "2", "2", "1"
        elif str_hook == "1":
            mode_a_stage, mode_b_stage, always_pres = "0", "1", "0"
        else:
            mode_a_stage, mode_b_stage, always_pres = "1", "0", "0"

        hook_updates = {
            "NRHookPoint": mode_b_stage,
            "HookStage": mode_a_stage,
            "DirectNeuralRenderingHookStage": mode_a_stage,
            "DirectNeuralRenderingAlwaysPresent": always_pres,
            "DirectNeuralRenderingPresentMode": always_pres,
            "NRPresentAlways": always_pres,
            "AlwaysPresent": always_pres,
            "NeuralUplift": "1",
            "NRVramBuffering": "1",
            "VramBuffering": "1",
            "DirectNeuralRenderingVramBuffering": "1",
        }

        # 1. Update ReShade.ini
        reshade_ini = target / "ReShade.ini"
        if reshade_ini.exists():
            sections_to_update = {
                "RenoDX.DLSS5": hook_updates,
                "RenoDX": hook_updates,
                "DLSSNR": hook_updates,
                "DLSS5": hook_updates,
                "DLSS5-NR": hook_updates
            }
            # Cleanse LoadFromDllMain in [ADDON]: DLSS addons must NEVER load from DllMain (violates Windows loader lock)
            existing_sections = cls.read_ini_sections(reshade_ini)
            addon_sec = existing_sections.get("ADDON", {})
            current_main = addon_sec.get("LoadFromDllMain", "")
            clean_addons = []
            for item in current_main.split(","):
                cand = item.strip()
                if not cand or cand == "1" or "dlss" in cand.lower() or "shortfuse" in cand.lower():
                    continue
                if (target / cand).exists() and cand.lower() not in [x.lower() for x in clean_addons]:
                    clean_addons.append(cand)
            sections_to_update["ADDON"] = {"LoadFromDllMain": ",".join(clean_addons)}

            cls.write_ini_sections(reshade_ini, sections_to_update)

        # 2. Update ReShadePreset.ini
        reshade_preset = target / "ReShadePreset.ini"
        if reshade_preset.exists():
            cls._update_preset_file_kv(reshade_preset, hook_updates)

        # 3. Update target directory RenoDX/DLSS5/Presets/*.ini
        preset_dir = target / "RenoDX" / "DLSS5" / "Presets"
        if preset_dir.exists() and preset_dir.is_dir():
            for p_file in preset_dir.glob("*.ini"):
                cls._update_preset_file_kv(p_file, hook_updates)

        # 4. Also synchronize AppData RenoDX presets if present
        appdata_reno_presets = Path(os.environ.get("LOCALAPPDATA", "")) / "RenoDX" / "DLSS5" / "Presets"
        if appdata_reno_presets.exists() and appdata_reno_presets.is_dir():
            for p_file in appdata_reno_presets.glob("*.ini"):
                cls._update_preset_file_kv(p_file, hook_updates)

        return True

    @staticmethod
    def _update_preset_file_kv(file_path: Path, kv: Dict[str, str]):
        if not file_path.exists():
            return
        try:
            content = file_path.read_text(encoding="utf-8", errors="ignore")
            lines = content.splitlines()
            found_keys = set()
            new_lines = []
            for line in lines:
                stripped = line.strip()
                if "=" in stripped and not stripped.startswith(";") and not stripped.startswith("#"):
                    k, _ = stripped.split("=", 1)
                    k_clean = k.strip()
                    k_lower = k_clean.lower()
                    matched = False
                    for target_k, target_v in kv.items():
                        if k_lower == target_k.lower():
                            new_lines.append(f"{target_k}={target_v}")
                            found_keys.add(target_k.lower())
                            matched = True
                            break
                    if matched:
                        continue
                new_lines.append(line)
            for target_k, target_v in kv.items():
                if target_k.lower() not in found_keys:
                    new_lines.append(f"{target_k}={target_v}")
            file_path.write_text("\n".join(new_lines).strip() + "\n", encoding="utf-8")
        except Exception:
            pass

    # ---------------- Legacy RenoDX ReShade Addon Sync ----------------
    @classmethod
    def sync_legacy_reshade_forward(cls, target_dir: Union[str, Path], config: Dict[str, Any]) -> bool:
        """
        Forward sync Mode B parameters into TargetExeDir/ReShade.ini.
        Ensures early loading [ADDON] LoadFromDllMain and exact section/key names matching
        renodx-mfgunlock.addon64 binary: [RenoDX.MFGUnlock] (with [MFG Unlock] and [MFGAdaUnlock] mirrors).
        """
        target = Path(target_dir)
        if not target.exists():
            return False

        reshade_ini = target / "ReShade.ini"

        force_mult = int(config.get("force_multiplier", 3))
        blackwell = int(config.get("blackwell_kernels", 1))
        isr = int(config.get("thin_geometry_isr", 1))
        vwb = int(config.get("thin_geometry_vwb", 1))
        bam = int(config.get("thin_geometry_bam", 1))
        hdr_ui = int(config.get("hdr_ui_recomposition", 1))
        dynamic_mfg = int(config.get("dynamic_mfg", 0))
        temporal_fix = int(config.get("temporal_fix", 1))
        hdr_compat = int(config.get("hdr_compatibility", 0))

        # Core keys used by renodx-mfgunlock.addon64
        dlss_b_p = str(config.get("dlss_preset") or "").strip()
        if not dlss_b_p or dlss_b_p.lower() in ["default", "0", "none", ""]:
            try:
                from core.optiscaler_config import get_adaptive_default_dlss_preset
                from core.utils import get_system_gpu_name
                dlss_b_p = get_adaptive_default_dlss_preset(config.get("gpu_name") or get_system_gpu_name())
            except Exception:
                dlss_b_p = "K"
        is_dlss_b_def = dlss_b_p.lower() in ["default", "0", "none", ""]
        clean_dlss_b = "Default" if is_dlss_b_def else (
            "M" if dlss_b_p in ["M", "Preset M", "13"] else
            "L" if dlss_b_p in ["L", "Preset L", "12"] else
            "K" if dlss_b_p in ["K", "Preset K", "11"] else
            "J" if dlss_b_p in ["J", "Preset J", "10"] else
            "F" if dlss_b_p in ["F", "Preset F", "6"] else
            "E" if dlss_b_p in ["E", "Preset E", "5"] else
            "D" if dlss_b_p in ["D", "Preset D", "4"] else
            "C" if dlss_b_p in ["C", "Preset C", "3"] else
            "B" if dlss_b_p in ["B", "Preset B", "2"] else
            "A" if dlss_b_p in ["A", "Preset A", "1"] else dlss_b_p
        )
        dlss_b_enum = str(DLSS_PRESET_MAP.get(clean_dlss_b, 11))

        mfg_keys = {
            "ForceMultiplier": str(force_mult),
            "DLSSPreset": clean_dlss_b,
            "RenderPreset": dlss_b_enum,
            "DeferredInit": "1",
            "BlackwellFrameworkKernels": str(blackwell),
            "ThinGeometryIntermediateScatter": str(isr),
            "ThinGeometryPreviousScatter": str(vwb),
            "ThinGeometryValidatedWarpBlend": str(bam),
            "HDRUIRecomposition": str(hdr_ui),
            "DynamicMFG": str(dynamic_mfg),
            "TemporalFix": str(temporal_fix),
            "HDRCompatibilityMode": str(hdr_compat),
            # Aliases for backward compatibility
            "EnableISR": str(isr),
            "EnableVWB": str(vwb),
            "EnableBAM": str(bam),
            "HdrUiFix": str(hdr_ui),
            "FrameGenMultiplier": str(force_mult),
        }

        # Safe DLSS 5 hook avoidance config (preserves coexistence without visual preset overrides)
        dlss5_hooks = {
            "EnableHooks": "2",
            "RuntimeSelectionMode": "1",
            "HDRCompatibilityMode": "0",
            "NRRuntimePath": r".\nvngx_dlssnr.dll",
            "NRHookPoint": "0",
            "NRPresentNonBlocking": "1",
            "NRVramBuffering": "1"
        }

        addon_name = "renodx-mfgunlock.addon64"
        is_fh6_dir = False
        try:
            from core.coexistence import is_fh6_environment
            is_fh6_dir = is_fh6_environment(target)
        except Exception:
            pass

        addon_list = [] if is_fh6_dir else [addon_name]
        addon_updates = {}
        existing_key_overlay = ""
        existing_style: Dict[str, str] = {}
        if reshade_ini.exists():
            existing_sections = cls.read_ini_sections(reshade_ini)
            existing_sections_ci = {k.strip().upper(): v for k, v in existing_sections.items()}
            existing_input = existing_sections_ci.get("INPUT", {})
            existing_overlay = existing_sections_ci.get("OVERLAY", {})
            existing_style = existing_sections_ci.get("STYLE", {})
            existing_key_overlay = str(
                existing_input.get("KeyOverlay")
                or existing_overlay.get("KeyOverlay")
                or ""
            ).strip()
            existing_addon = existing_sections_ci.get("ADDON", {})
            if "LoadFromDllMain" in existing_addon:
                raw_addons = [x.strip() for x in existing_addon["LoadFromDllMain"].split(",") if x.strip()]
                clean_addons = [x for x in raw_addons if x != "1" and "dlss" not in x.lower() and "shortfuse" not in x.lower()]
                if is_fh6_dir:
                    # Forza Horizon 6 下 DllMain 早期加载会导致 ~41s 异常退出；使用普通 Addon 加载稳定且同样完整挂载内核与 Streamline 钩子
                    clean_addons = [x for x in clean_addons if "mfgunlock" not in x.lower()]
                elif addon_name.lower() not in [x.lower() for x in clean_addons]:
                    clean_addons.append(addon_name)
                addon_list = clean_addons
            if "DisabledAddons" in existing_addon:
                disabled_list = [x.strip() for x in existing_addon["DisabledAddons"].split(",") if x.strip()]
                clean_disabled = [x for x in disabled_list if "mfgunlock" not in x.lower() and "dlss" not in x.lower()]
                addon_updates["DisabledAddons"] = ",".join(clean_disabled)
        addon_updates["LoadFromDllMain"] = ",".join(addon_list)

        try:
            from common.reshade_style import build_reshade_style_updates
            style_updates = build_reshade_style_updates(existing_style)
        except Exception:
            style_updates = {
                "Font": r"C:\Windows\Fonts\msyh.ttc",
                "FontSize": "13",
                "EditorFont": r"C:\Windows\Fonts\msyh.ttc",
                "EditorFontSize": "16",
            }

        overlay_updates = {
            "Language": "zh-CN",
            "NoFontScaling": "0",
            "TutorialProgress": "4",
        }
        input_updates: Dict[str, str] = {}
        if not existing_key_overlay:
            overlay_updates["KeyOverlay"] = "36,0,0,0"
            input_updates["KeyOverlay"] = "36,0,0,0"

        if is_fh6_dir:
            # Forza Horizon 6 + DLSS 5 (v15.3.0) + 模式 D (renodx-mfgunlock v1.12.1) 实机验证：
            # 写入旧版 [DLSS5]/[DLSS5-NR] EnableHooks=2 / NRPresentNonBlocking=1 及强制覆写项
            # 会导致加载阶段异常退出；保持精简 [RenoDX.MFGUnlock] ForceMultiplier + 常规 Addon 加载最稳定。
            fh6_updates: Dict[str, Dict[str, str]] = {
                "GENERAL": {"TutorialProgress": "4"},
                "OVERLAY": overlay_updates,
                "ADDON": addon_updates,
                "RenoDX.MFGUnlock": {"ForceMultiplier": str(force_mult)},
            }
            if input_updates:
                fh6_updates["INPUT"] = input_updates
            if style_updates:
                fh6_updates["STYLE"] = style_updates
            return cls.write_ini_sections(reshade_ini, fh6_updates)

        updates = {
            "GENERAL": {
                "TutorialProgress": "4"
            },
            "OVERLAY": overlay_updates,
            "ADDON": addon_updates,
            "RenoDX.MFG": mfg_keys,
            "RenoDX.DLSS5": dlss5_hooks,
            "DLSS5": dlss5_hooks,
            "DLSS5-NR": dlss5_hooks,
            # Exact section recognized by the official binary
            "RenoDX.MFGUnlock": mfg_keys,
            # Mirror sections for compatibility with third-party/legacy forks
            "MFG Unlock": mfg_keys,
            "MFGAdaUnlock": mfg_keys
        }
        if input_updates:
            updates["INPUT"] = input_updates
        if style_updates:
            updates["STYLE"] = style_updates

        return cls.write_ini_sections(reshade_ini, updates)

    @classmethod
    def read_mode_b_reverse(cls, target_dir: Union[str, Path]) -> Optional[Dict[str, Any]]:
        """
        Reverse sync: read parameters from TargetExeDir/ReShade.ini.
        Checks [RenoDX.MFGUnlock], [MFG Unlock], and [MFGAdaUnlock].
        """
        target = Path(target_dir)
        reshade_ini = target / "ReShade.ini"
        if not reshade_ini.exists():
            return None

        data = cls.read_ini_sections(reshade_ini)
        # Check sections in priority order
        mfg_sec = (
            data.get("RenoDX.MFGUnlock")
            or data.get("MFG Unlock")
            or data.get("MFGAdaUnlock")
            or {}
        )
        if not mfg_sec:
            return None

        config: Dict[str, Any] = {}

        # Multiplier
        mult_val = mfg_sec.get("ForceMultiplier") or mfg_sec.get("FrameGenMultiplier")
        if mult_val is not None:
            try:
                config["force_multiplier"] = int(mult_val)
            except Exception:
                pass

        # Blackwell kernels
        if "BlackwellFrameworkKernels" in mfg_sec:
            config["blackwell_kernels"] = int(mfg_sec["BlackwellFrameworkKernels"])

        # Thin geometry ISR
        isr_val = mfg_sec.get("ThinGeometryIntermediateScatter") or mfg_sec.get("EnableISR")
        if isr_val is not None:
            config["thin_geometry_isr"] = int(isr_val)

        # Thin geometry VWB
        vwb_val = mfg_sec.get("ThinGeometryPreviousScatter") or mfg_sec.get("EnableVWB")
        if vwb_val is not None:
            config["thin_geometry_vwb"] = int(vwb_val)

        # Thin geometry BAM
        bam_val = mfg_sec.get("ThinGeometryValidatedWarpBlend") or mfg_sec.get("EnableBAM")
        if bam_val is not None:
            config["thin_geometry_bam"] = int(bam_val)

        # HDR UI Recomposition
        hdr_val = mfg_sec.get("HDRUIRecomposition") or mfg_sec.get("HdrUiFix")
        if hdr_val is not None:
            config["hdr_ui_recomposition"] = int(hdr_val)

        # Dynamic MFG
        if "DynamicMFG" in mfg_sec:
            config["dynamic_mfg"] = int(mfg_sec["DynamicMFG"])

        # Temporal Fix
        if "TemporalFix" in mfg_sec:
            config["temporal_fix"] = int(mfg_sec["TemporalFix"])

        # HDR Compatibility
        if "HDRCompatibilityMode" in mfg_sec:
            config["hdr_compatibility"] = int(mfg_sec["HDRCompatibilityMode"])

        # DLSS Preset
        raw_b_preset = mfg_sec.get("DLSSPreset") or mfg_sec.get("RenderPreset")
        if raw_b_preset is not None:
            p_b_clean = raw_b_preset.strip()
            inv_map = {13: "M", 12: "L", 11: "K", 10: "J", 6: "F", 5: "E", 4: "D", 3: "C", 2: "B", 1: "A", 0: "Default"}
            if p_b_clean.isdigit():
                config["dlss_preset"] = inv_map.get(int(p_b_clean), "K")
            else:
                config["dlss_preset"] = p_b_clean
        else:
            config["dlss_preset"] = "K"

        return config if config else None

    # ---------------- Mode A (dashdogy / Standalone) Sync ----------------
    @classmethod
    def sync_mode_a_forward(cls, target_dir: Union[str, Path], config: Dict[str, Any]) -> bool:
        """
        Forward sync Mode A configuration to TargetExeDir/RTXMFG-UI.ini, mfg_unlocker.ini, and RTX40MFG-UI.ini.
        Enforces proper hotkey mapping (Backspace = 8 / VK_BACK) and DLSS preset mapping.
        """
        target = Path(target_dir)
        if not target.exists():
            return False

        multiplier = int(config.get("multiplier", 3))
        menu_key = str(config.get("menu_key", "Backspace")).strip()
        preset = config.get("dlss_preset")
        if preset is None or str(preset).strip() in ("", "none", "None"):
            try:
                from core.optiscaler_config import get_adaptive_default_dlss_preset
                from core.utils import get_system_gpu_name
                preset = get_adaptive_default_dlss_preset(config.get("gpu_name") or get_system_gpu_name())
            except Exception:
                preset = "K"
        xemfg_standalone = bool(config.get("xemfg_standalone", False))
        dlssg_preset = str(config.get("dlssg_preset", "C")).strip()
        bink_hook = config.get("bink_hook", False)

        preset_str = str(preset).strip()
        is_default = preset_str.lower() in ["default", "0", "none", ""]

        if menu_key in VK_KEY_MAP:
            vk_code = VK_KEY_MAP[menu_key]
        else:
            try:
                from apps.app6_dlss5.engine.graphics_probe import label_to_vk
                vk_code = label_to_vk(menu_key, 8)
            except Exception:
                try:
                    vk_code = int(menu_key, 0)
                except Exception:
                    vk_code = 8

        render_preset_val = "0"
        if not is_default:
            render_preset_val = str(DLSS_PRESET_MAP.get(preset_str, 13))

        clean_preset_name = "Default" if is_default else (
            "M" if preset_str in ["M", "Preset M", "13"] else
            "L" if preset_str in ["L", "Preset L", "12"] else
            "K" if preset_str in ["K", "Preset K", "11"] else
            "J" if preset_str in ["J", "Preset J", "10"] else
            "F" if preset_str in ["F", "Preset F", "6"] else
            "E" if preset_str in ["E", "Preset E", "5"] else
            "D" if preset_str in ["D", "Preset D", "4"] else
            "C" if preset_str in ["C", "Preset C", "3"] else
            "B" if preset_str in ["B", "Preset B", "2"] else
            "A" if preset_str in ["A", "Preset A", "1"] else preset_str
        )

        # DLSS-G Frame Generation Preset mapping for Dashdogy / RTXMFG-Universal.json:
        # 0: Follow Game / Driver (Auto)
        # 1: Preset A
        # 2: Preset B
        # 3: Preset C (Model C / FG Lite)
        raw_dlssg = dlssg_preset.upper()
        if raw_dlssg in ["C", "3", "PRESET C", "MODEL C"]:
            dlssg_preset_val = 3
            clean_dlssg_name = "C"
        elif raw_dlssg in ["B", "2", "PRESET B", "MODEL B"]:
            dlssg_preset_val = 2
            clean_dlssg_name = "B"
        elif raw_dlssg in ["A", "1", "PRESET A", "MODEL A"]:
            dlssg_preset_val = 1
            clean_dlssg_name = "A"
        elif raw_dlssg in ["AUTO", "0", "DEFAULT", "FOLLOW"]:
            dlssg_preset_val = 0
            clean_dlssg_name = "Auto"
        else:
            dlssg_preset_val = 3
            clean_dlssg_name = "C"

        # Determine unlock / spoofing policy:
        # On RTX 40/50 series GPUs: natively supported Ada/Blackwell OFA DLSS-G.
        # Setting GpuNameOverride=1 / unlocked=True causes Streamline spoofing failure:
        # "游戏帧生成选项未能在此次运行中应用。请查看日志。"
        # On RTX 20/30 series GPUs: spoofing RTX 4090 is required to unlock the in-game Frame Generation toggle.
        from core.utils import get_system_gpu_name, is_rtx_20_or_30_series
        gpu_name = str(config.get("gpu_name") or get_system_gpu_name()).strip()
        is_20_30 = is_rtx_20_or_30_series(gpu_name)

        if "unlocked" in config:
            unlocked_bool = bool(config["unlocked"])
        else:
            unlocked_bool = is_20_30

        unlock_flag = "1" if unlocked_bool else "0"
        flip_metering_flag = "on" if unlocked_bool else "off"

        # Write RTXMFG-Universal.json (dashdogy primary config)
        has_dlss5_a = is_dlss5_present(target)

        universal_json_path = target / "RTXMFG-Universal.json"
        try:
            # 共存态仍然把用户选的 DLSS 超分预编写进配置：它是在特性创建时随 NGX
            # 参数下发的（游戏内实时切换才会被 DLSS 5 拒绝）。共存时只关掉面板
            # （enableImGui / overlayMenu），避免用户在游戏内做无效的实时切换。
            sr_override = not is_default
            if xemfg_standalone:
                # XeSS 插帧内核：dashdogy 改走 XeMFG 通道。此时继续下发 NVIDIA 的
                # SR / DLSS-G 预设，会把参数打到不匹配的特性创建路径上，实机表现
                # 就是「游戏内切到 XeSS 立刻闪退」。
                sr_override = False
                dlssg_preset_val = 0
                clean_dlssg_name = "Auto"
            multiplier_val = max(1, min(6, int(multiplier)))
            xemfg_frames = max(2, min(6, multiplier_val))
            # MFG-Unlocker v1.7.2:
            # 1. 必须保持 xemfgStreamline=0 (Auto)，优先走原生 streamline_provider_route 路由，
            #    保留游戏 Streamline 2 交换链（如《燕云十六声》支持最高 6x）。实测强制写入
            #    xemfgStreamline=2 (d3d12_takeover) 即使不装 DLSS 5 也会在首帧触发
            #    DXGI_ERROR_DEVICE_REMOVED (0x887A002B / 0xC0000005) 闪退。
            # 2. 在独立 XeMFG + streamline_provider_route 下，MFGUnlocker v1.7.2.19 的配置快照
            #    (0x32ce0) 未拷贝 xemfgFrames (+0xF4)，导致 slDLSSGSetOptions 改写器 (0x15430)
            #    读到 0 并回退到 (followGame ? 2x : multiplier)。若保留 followGame=True/mode="follow"，
            #    即使 xemfgFrames=3/4 也会被硬编码锁死在 2x (count=1)。写入 followGame=False、
            #    mode="fixed" 并同步 multiplier=xemfg_frames 后，3x~6x 才会实际生效。
            xemfg_streamline = 0
            follow_game_val = False if xemfg_standalone else True
            mode_val = "fixed" if xemfg_standalone else "follow"
            effective_multiplier = xemfg_frames if xemfg_standalone else multiplier_val
            universal_data = {
                "version": 41,
                "followGame": follow_game_val,
                "mode": mode_val,
                "multiplier": effective_multiplier,
                "forcedMaximumMultiplier": effective_multiplier,
                "hotkey": vk_code,
                "menuKey": menu_key,
                "overrideDlssPreset": sr_override,
                "dlssPreset": int(render_preset_val) if sr_override else 0,
                "dlssSrPreset": int(render_preset_val) if sr_override else 0,
                "dlssgPreset": dlssg_preset_val,
                "unlocked": unlocked_bool,
                "gpuNameOverride": int(unlock_flag),
                "enableImGui": not has_dlss5_a,
                "overlayMenu": not has_dlss5_a,
                "xemfgStandalone": 1 if xemfg_standalone else 0,
                "xemfgStreamline": xemfg_streamline,
                "xemfgFrames": xemfg_frames,
                "xemfgAllow1x": 0,
                "xemfgDynamic": 0
            }
            with open(universal_json_path, "w", encoding="utf-8") as f:
                json.dump(universal_data, f, indent=2, ensure_ascii=False)
        except Exception:
            pass

        sr_override_ini = (not is_default) and (not xemfg_standalone)
        ini_preset_name = "Default" if (is_default or xemfg_standalone) else clean_preset_name
        multiplier_val = max(1, min(6, int(multiplier)))
        xemfg_frames = max(2, min(6, multiplier_val))
        updates = {
            "General": {
                "MenuKey": menu_key,
                "ToggleKey": str(vk_code),
                "Multiplier": str(multiplier_val),
                "Preset": ini_preset_name,
                "DLSSPreset": ini_preset_name,
                "DLSSGPreset": clean_dlssg_name,
                "RenderPreset": render_preset_val if sr_override_ini else "0",
                "OverrideDlssPreset": "1" if sr_override_ini else "0",
                "DlssSrPreset": render_preset_val if sr_override_ini else "0",
                "BinkHook": "1" if bink_hook else "0",
                "OverlayMenu": "false" if has_dlss5_a else "true",
                "EnableImGui": "0" if has_dlss5_a else "1",
                "EnableUI": "0" if has_dlss5_a else "1"
            },
            "Compatibility": {
                "GpuNameOverride": unlock_flag,
                "Rtx30FlipMetering": flip_metering_flag
            },
            "XeMFG": {
                "Standalone": "1" if xemfg_standalone else "0",
                "Streamline": "0",
                "Frames": str(xemfg_frames),
                "Allow1X": "0",
                "Dynamic": "0"
            }
        }

        ok1 = cls.write_ini_sections(target / "RTXMFG-UI.ini", updates)
        ok2 = cls.write_ini_sections(target / "mfg_unlocker.ini", updates)

        overlay_updates = {
            "Overlay": {
                "ToggleKey": str(vk_code),
                "FirstLaunchMenuShown": "1",
                "OverlayMenu": "false" if has_dlss5_a else "true",
                "EnableImGui": "0" if has_dlss5_a else "1"
            },
            "Compatibility": {
                "GpuNameOverride": unlock_flag,
                "Rtx30FlipMetering": flip_metering_flag
            }
        }
        ok3 = cls.write_ini_sections(target / "RTX40MFG-UI.ini", overlay_updates)

        if has_dlss5_a:
            cls.sync_dlss5_hook_point(target, hook_point="0")
            if bool(config.get("xemfg_standalone", False)):
                try:
                    from apps.app2_mfg.core.coexistence import ensure_reshade_d3d12_for_mode_a_xemfg
                    ensure_reshade_d3d12_for_mode_a_xemfg(target)
                except Exception:
                    pass

        return ok1 or ok2 or ok3

    @classmethod
    def heal_mode_a_xemfg_streamline(cls, target_dir: Union[str, Path]) -> bool:
        """
        Keep Mode A ``xemfgStreamline`` at ``0`` (Auto / ``streamline_provider_route``):
        live verification on Streamline 2 + DX12 games (e.g. Where Winds Meet) showed
        ``xemfgStreamline=2`` (``d3d12_takeover``) causes immediate frame-1
        ``DXGI_ERROR_DEVICE_REMOVED`` (``0x887A002B``) even without DLSS 5.
        When standalone XeMFG coexists with DLSS 5, also ensures ReShade is hosted at
        ``d3d12.dll`` (avoiding the ``dxgi.dll`` + ``winmm.dll`` Streamline hook crash).
        Strictly skips OptiScaler (Mode B) directories.
        """
        target = Path(target_dir)
        if not target.is_dir():
            return False

        manifest_p = target / ".mfg_patch_manifest.json"
        if manifest_p.is_file():
            try:
                mf_data = json.loads(manifest_p.read_text(encoding="utf-8"))
                if isinstance(mf_data, dict):
                    ab = str(mf_data.get("active_backend", "")).strip().lower()
                    if ab in ("optiscaler", "optiscaler_fsr"):
                        return False
            except Exception:
                pass

        if (target / "OptiScaler.ini").exists() and not (
            (target / "RTXMFG-UI.ini").exists() or (target / "mfg_unlocker.ini").exists()
        ):
            return False

        healed = False
        json_standalone: Optional[bool] = None
        univ_json = target / "RTXMFG-Universal.json"
        if univ_json.is_file():
            try:
                u_data = json.loads(univ_json.read_text(encoding="utf-8"))
                if isinstance(u_data, dict) and (
                    "xemfgStandalone" in u_data or "xemfgStreamline" in u_data
                ):
                    is_standalone = u_data.get("xemfgStandalone") in (1, True, "1", "true", "True")
                    if "xemfgStandalone" in u_data:
                        json_standalone = is_standalone
                    json_dirty = False
                    if u_data.get("xemfgStreamline") != 0:
                        u_data["xemfgStreamline"] = 0
                        json_dirty = True
                    if is_standalone:
                        target_frames = None
                        if "xemfgFrames" in u_data and not isinstance(u_data["xemfgFrames"], bool):
                            try:
                                target_frames = max(2, min(6, int(u_data["xemfgFrames"])))
                            except (TypeError, ValueError):
                                target_frames = None
                        if target_frames is None and "multiplier" in u_data and not isinstance(u_data["multiplier"], bool):
                            try:
                                target_frames = max(2, min(6, int(u_data["multiplier"])))
                            except (TypeError, ValueError):
                                target_frames = None
                        if target_frames is not None:
                            if u_data.get("xemfgFrames") != target_frames:
                                u_data["xemfgFrames"] = target_frames
                                json_dirty = True
                            if u_data.get("multiplier") != target_frames:
                                u_data["multiplier"] = target_frames
                                json_dirty = True
                            if u_data.get("forcedMaximumMultiplier") != target_frames:
                                u_data["forcedMaximumMultiplier"] = target_frames
                                json_dirty = True
                        # MFGUnlocker v1.7.2.19 streamline_provider_route 改写器 (0x15430)
                        # 在 followGame=True 时会锁死 2x，必须修复为 followGame=False + mode="fixed"
                        if u_data.get("followGame") is not False:
                            u_data["followGame"] = False
                            json_dirty = True
                        if u_data.get("mode") != "fixed":
                            u_data["mode"] = "fixed"
                            json_dirty = True
                    elif json_dirty and "xemfgFrames" in u_data and not isinstance(u_data["xemfgFrames"], bool):
                        try:
                            u_data["xemfgFrames"] = max(2, min(6, int(u_data["xemfgFrames"])))
                        except (TypeError, ValueError):
                            pass
                    if json_dirty:
                        with open(univ_json, "w", encoding="utf-8") as f:
                            json.dump(u_data, f, indent=2, ensure_ascii=False)
                        healed = True
            except Exception:
                pass

        effective_standalone = bool(json_standalone)
        for ini_path in (target / "RTXMFG-UI.ini", target / "mfg_unlocker.ini"):
            if not ini_path.is_file():
                continue
            try:
                sections = cls.read_ini_sections(ini_path)
                xemfg_sec = sections.get("XeMFG")
                if isinstance(xemfg_sec, dict):
                    if json_standalone is not None:
                        ini_standalone = json_standalone
                    else:
                        ini_standalone = xemfg_sec.get("Standalone", "").strip() in ("1", "true", "True")
                    if ini_standalone:
                        effective_standalone = True
                    if xemfg_sec.get("Streamline", "").strip() != "0":
                        if cls.write_ini_sections(ini_path, {"XeMFG": {"Streamline": "0"}}):
                            healed = True
            except Exception:
                pass

        if effective_standalone:
            try:
                from apps.app2_mfg.core.state_cleaner import is_dlss5_present
                if is_dlss5_present(target):
                    from apps.app2_mfg.core.coexistence import ensure_reshade_d3d12_for_mode_a_xemfg
                    if ensure_reshade_d3d12_for_mode_a_xemfg(target):
                        healed = True
            except Exception:
                pass

        return healed

    @classmethod
    def read_mode_a_reverse(cls, target_dir: Union[str, Path]) -> Optional[Dict[str, Any]]:
        """
        Reverse sync: read parameters from TargetExeDir/RTXMFG-UI.ini, mfg_unlocker.ini, or RTX40MFG-UI.ini.
        """
        target = Path(target_dir)
        manifest_p = target / ".mfg_patch_manifest.json"
        if manifest_p.is_file():
            try:
                mf_data = json.loads(manifest_p.read_text(encoding="utf-8"))
                if isinstance(mf_data, dict):
                    ab = str(mf_data.get("active_backend", "")).strip().lower()
                    if ab in ("optiscaler", "optiscaler_fsr"):
                        return None
            except Exception:
                pass
        if (target / "OptiScaler.ini").exists() and not (
            (target / "RTXMFG-UI.ini").exists() or (target / "mfg_unlocker.ini").exists()
        ):
            return None

        ini1 = target / "RTXMFG-UI.ini"
        ini2 = target / "mfg_unlocker.ini"
        ini3 = target / "RTX40MFG-UI.ini"

        data: Dict[str, Dict[str, str]] = {}
        if ini1.exists():
            data = cls.read_ini_sections(ini1)
        elif ini2.exists():
            data = cls.read_ini_sections(ini2)

        sec = data.get("General", {})
        config: Dict[str, Any] = {}
        if "Multiplier" in sec:
            try:
                config["multiplier"] = int(sec["Multiplier"])
            except Exception:
                pass

        if "MenuKey" in sec:
            config["menu_key"] = sec["MenuKey"]
        elif "ToggleKey" in sec:
            try:
                vk_code = int(sec["ToggleKey"], 0)
                vk_inv = {8: "Backspace", 122: "F11", 45: "Insert", 36: "Home", 35: "End", 46: "Delete"}
                if vk_code in vk_inv:
                    config["menu_key"] = vk_inv[vk_code]
                elif vk_code > 0:
                    try:
                        from apps.app6_dlss5.engine.graphics_probe import vk_to_label
                        config["menu_key"] = vk_to_label(vk_code, "dashdogy")
                    except Exception:
                        config["menu_key"] = str(vk_code)
            except Exception:
                config["menu_key"] = "Backspace"

        # Check RTX40MFG-UI.ini for actual Overlay ToggleKey
        if ini3.exists():
            data3 = cls.read_ini_sections(ini3)
            sec3 = data3.get("Overlay", {})
            if "ToggleKey" in sec3:
                try:
                    vk_code = int(sec3["ToggleKey"], 0)
                    vk_inv = {8: "Backspace", 122: "F11", 45: "Insert", 36: "Home", 35: "End", 46: "Delete"}
                    if vk_code in vk_inv:
                        config["menu_key"] = vk_inv[vk_code]
                    elif vk_code > 0:
                        try:
                            from apps.app6_dlss5.engine.graphics_probe import vk_to_label
                            config["menu_key"] = vk_to_label(vk_code, "dashdogy")
                        except Exception:
                            config["menu_key"] = str(vk_code)
                except Exception:
                    pass

        raw_p = sec.get("Preset") or sec.get("DLSSPreset") or sec.get("RenderPreset")
        if raw_p is not None:
            p_clean = raw_p.strip()
            if p_clean in ["0", "", "Default", "default", "none", "None"]:
                config["dlss_preset"] = "Default"
            elif p_clean in ["13", "M", "Preset M"]:
                config["dlss_preset"] = "M"
            elif p_clean in ["12", "L", "Preset L"]:
                config["dlss_preset"] = "L"
            elif p_clean in ["11", "K", "Preset K"]:
                config["dlss_preset"] = "K"
            elif p_clean in ["10", "J", "Preset J"]:
                config["dlss_preset"] = "J"
            elif p_clean in ["6", "F", "Preset F"]:
                config["dlss_preset"] = "F"
            elif p_clean in ["5", "E", "Preset E"]:
                config["dlss_preset"] = "E"
            elif p_clean in ["4", "D", "Preset D"]:
                config["dlss_preset"] = "D"
            elif p_clean in ["3", "C", "Preset C"]:
                config["dlss_preset"] = "C"
            elif p_clean in ["2", "B", "Preset B"]:
                config["dlss_preset"] = "B"
            elif p_clean in ["1", "A", "Preset A"]:
                config["dlss_preset"] = "A"
            else:
                config["dlss_preset"] = "K"
        else:
            config["dlss_preset"] = "Default"

        if "BinkHook" in sec:
            config["bink_hook"] = (sec["BinkHook"] in ["1", "true", "True"])

        compat_sec = data.get("Compatibility", {})
        if "GpuNameOverride" in compat_sec:
            config["unlocked"] = (compat_sec["GpuNameOverride"] == "1")

        xemfg_sec = data.get("XeMFG", {})
        if "Standalone" in xemfg_sec:
            config["xemfg_standalone"] = (xemfg_sec["Standalone"] in ["1", "true", "True"])
        if config.get("xemfg_standalone") and "Frames" in xemfg_sec:
            try:
                config["multiplier"] = max(2, min(6, int(xemfg_sec["Frames"])))
            except Exception:
                pass

        # Reverse sync DLSS-G preset and XeMFG state from RTXMFG-Universal.json and INI
        univ_json = target / "RTXMFG-Universal.json"
        if univ_json.exists():
            try:
                with open(univ_json, "r", encoding="utf-8") as f:
                    u_data = json.load(f)
                    if "xemfgStandalone" in u_data:
                        try:
                            config["xemfg_standalone"] = bool(int(u_data["xemfgStandalone"]))
                        except Exception:
                            config["xemfg_standalone"] = bool(u_data["xemfgStandalone"])
                    if config.get("xemfg_standalone") and "xemfgFrames" in u_data:
                        try:
                            config["multiplier"] = max(2, min(6, int(u_data["xemfgFrames"])))
                        except Exception:
                            pass
                    if "multiplier" in u_data and "multiplier" not in config:
                        config["multiplier"] = int(u_data["multiplier"])
                    if "menuKey" in u_data and "menu_key" not in config:
                        config["menu_key"] = u_data["menuKey"]
                    if "dlssgPreset" in u_data:
                        g_map = {3: "C", 2: "B", 1: "A", 0: "Auto"}
                        config["dlssg_preset"] = g_map.get(int(u_data["dlssgPreset"]), "C")
                    if "unlocked" in u_data and "unlocked" not in config:
                        config["unlocked"] = bool(u_data["unlocked"])
            except Exception:
                pass

        if "dlssg_preset" not in config:
            raw_gp = sec.get("DLSSGPreset")
            if raw_gp:
                gp_clean = raw_gp.strip().upper()
                if gp_clean in ["C", "3"]:
                    config["dlssg_preset"] = "C"
                elif gp_clean in ["B", "2"]:
                    config["dlssg_preset"] = "B"
                elif gp_clean in ["A", "1"]:
                    config["dlssg_preset"] = "A"
                elif gp_clean in ["AUTO", "0"]:
                    config["dlssg_preset"] = "Auto"

        return config if (config or ini3.exists() or univ_json.exists()) else None
    @classmethod
    def sync_dlssg_sm86_forward(
        cls,
        target_dir: Union[str, Path],
        config: Dict[str, Any],
        exe_name: Optional[str] = None
    ) -> bool:
        """
        Forward sync: writes dlssg_for_sm86 parameters to TargetExeDir/dlssg_sm86.ini
        preserving comments, structure, and original formatting.
        """
        import shutil
        target = Path(target_dir)
        ini_path = target / "dlssg_sm86.ini"

        if not ini_path.exists():
            tpl_candidates = [
                Path(__file__).resolve().parent.parent / "embedded_components" / "dlssg_sm86" / "v0.4.2" / "dlssg_sm86.ini",
                Path(__file__).resolve().parent.parent / "embedded_components" / "dlssg_sm86" / "v0.4.0" / "dlssg_sm86.ini",
                Path(__file__).resolve().parent.parent / "embedded_components" / "dlssg_sm86" / "0.4.0" / "dlssg_sm86.ini",
                Path(__file__).resolve().parent.parent.parent.parent / "defaults" / "app2_mfg" / "dlssg_sm86_preset.json"
            ]
            for cand in tpl_candidates:
                if cand.name.endswith(".ini") and cand.exists():
                    try:
                        shutil.copy2(cand, ini_path)
                        break
                    except Exception:
                        pass

        enabled = int(config.get("enabled", 1))
        engine = str(config.get("engine", "DLSS")).strip()
        max_f = int(config.get("max_generated_frames", 2))
        opt = int(config.get("optimized", 2))
        preset = str(config.get("dlssg_preset", "Auto")).strip()
        sr_mode = str(config.get("super_resolution_mode", "Off")).strip()
        log_lvl = int(config.get("logging_level", 1))

        # Check DLSS 5 coexistence: if DLSS 5 is present, force SuperResolution Mode=Off
        try:
            if is_dlss5_present(target_dir):
                sr_mode = "Off"
        except Exception:
            pass

        updates = {
            "General": {
                "Enabled": enabled
            },
            "FrameGeneration": {
                "Engine": engine,
                "MaxGeneratedFrames": max_f
            },
            "DLSSG": {
                "Optimized": opt,
                "Preset": preset
            },
            "SuperResolution": {
                "Mode": sr_mode
            },
            "Logging": {
                "Level": log_lvl,
                "Directory": r"dlssg_sm86\logs"
            },
            "Runtime": {
                "Mode": "Bundled"
            }
        }

        return cls.write_ini_sections(ini_path, updates)

    # Aliases
    sync_mode_d_forward = sync_dlssg_sm86_forward

    @classmethod
    def read_dlssg_sm86_reverse(cls, target_dir: Union[str, Path]) -> Optional[Dict[str, Any]]:
        """
        Reverse sync: read parameters from TargetExeDir/dlssg_sm86.ini.
        """
        target = Path(target_dir)
        ini_path = target / "dlssg_sm86.ini"
        if not ini_path.exists():
            return None

        data = cls.read_ini_sections(ini_path)
        if not data:
            return None

        config: Dict[str, Any] = {}
        gen = data.get("General", {})
        if "Enabled" in gen:
            try:
                config["enabled"] = int(gen["Enabled"])
            except Exception:
                pass

        fg = data.get("FrameGeneration", {})
        if "Engine" in fg:
            config["engine"] = fg["Engine"]
        if "MaxGeneratedFrames" in fg:
            try:
                config["max_generated_frames"] = int(fg["MaxGeneratedFrames"])
            except Exception:
                pass

        dlssg = data.get("DLSSG", {})
        if "Optimized" in dlssg:
            try:
                config["optimized"] = int(dlssg["Optimized"])
            except Exception:
                pass
        if "Preset" in dlssg:
            config["dlssg_preset"] = dlssg["Preset"]

        sr = data.get("SuperResolution", {})
        if "Mode" in sr:
            config["super_resolution_mode"] = sr["Mode"]

        log_sec = data.get("Logging", {})
        if "Level" in log_sec:
            try:
                config["logging_level"] = int(log_sec["Level"])
            except Exception:
                pass

        # Check active proxy DLL on disk
        valid_proxies = ["version.dll", "winmm.dll", "dbghelp.dll", "dinput8.dll", "d3d12.dll", "dxgi.dll"]
        for p in valid_proxies:
            p_file = target / p
            if p_file.exists():
                try:
                    from core.state_cleaner import is_dlssg_sm86_dll_file
                    if is_dlssg_sm86_dll_file(str(p_file)):
                        config["proxy_dll"] = p
                        break
                except Exception:
                    pass

        return config if config else None

    # Aliases
    read_mode_d_reverse = read_dlssg_sm86_reverse

