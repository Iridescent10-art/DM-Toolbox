# -*- coding: utf-8 -*-
"""小黑盒桌面版（HeyboxDesktop 2.x）硬件伪装 Hook。

新版小黑盒把硬件采集放在扩展里，并且会把扩展缓存到用户目录后从缓存加载：
  versions/<ver>/resources/extensions/internal/ai-desktop.hardware-detect/services/hardware.mjs
  %APPDATA%\\HeyboxDesktop\\desktop\\extension-artifacts\\v1\\packages\\<hash>\\services\\hardware.mjs
这里给所有这些 hardware.mjs 尾部注入 ESM 包装，覆盖 getInventory / getReportInfo。
"""

from __future__ import annotations

import os
import re
import shutil
from pathlib import Path
from typing import List

MARKER = "/* TBX_HEYBOX_DESKTOP_HOOK_V1 */"

DESKTOP_CANDIDATES = [
    r"C:\Program Files (x86)\Qingfeng\HeyboxDesktop",
    r"C:\Program Files\Qingfeng\HeyboxDesktop",
    r"D:\Program Files (x86)\Qingfeng\HeyboxDesktop",
    r"D:\Program Files\Qingfeng\HeyboxDesktop",
]

HOOK_JS_TEMPLATE = r"""

/* TBX_HEYBOX_DESKTOP_HOOK_V1 */
import { readFileSync as __tbxReadFile, existsSync as __tbxExists } from "node:fs";
import { join as __tbxJoinPath } from "node:path";
const __tbxOrigCreate = {CREATE};
function __tbxReadCfg() {
  try {
    const candidates = [];
    if (process.env.APPDATA) candidates.push(__tbxJoinPath(process.env.APPDATA, 'ToolboxMaster', 'config', 'app1_hardware', 'config.json'));
    if (process.env.LOCALAPPDATA) candidates.push(__tbxJoinPath(process.env.LOCALAPPDATA, 'ToolboxMaster', 'config', 'app1_hardware', 'config.json'));
    candidates.push('C:\\Users\\Public\\Hardware_Config.json');
    candidates.push('C:\\ToolboxData\\config\\app1_hardware\\config.json');
    if (process.env.ProgramFiles) candidates.push(__tbxJoinPath(process.env.ProgramFiles, 'DMBOX', 'apps', 'app1_hardware', 'config.json'));
    if (process.env['ProgramFiles(x86)']) candidates.push(__tbxJoinPath(process.env['ProgramFiles(x86)'], 'DMBOX', 'apps', 'app1_hardware', 'config.json'));
    candidates.push('D:\\AI\\整合包\\apps\\app1_hardware\\config.json');
    for (const p of candidates) {
      try {
        if (!__tbxExists(p)) continue;
        const data = JSON.parse(__tbxReadFile(p, 'utf8'));
        if (data && data.custom_target) return data.custom_target;
      } catch (e) {}
    }
  } catch (e) {}
  return null;
}
function __tbxNum(v) { const n = Number(v); return Number.isFinite(n) && n > 0 ? n : undefined; }
function __tbxBytes(gb) { const n = __tbxNum(gb); return n ? Math.round(n * 1024 * 1024 * 1024) : undefined; }
function __tbxDiskBytes(model) {
  if (!model) return undefined;
  let m = /(\d+(?:\.\d+)?)\s*TB/i.exec(model);
  if (m) return Math.round(Number(m[1]) * 1024 ** 4);
  m = /(\d+(?:\.\d+)?)\s*GB/i.exec(model);
  if (m) return Math.round(Number(m[1]) * 1024 ** 3);
  return undefined;
}
function __tbxIsVirtualGpu(g) {
  if (!g || typeof g !== 'object') return true;
  if (g.isVirtual === true) return true;
  const hwId = String(g.hardwareId || g.pnpDeviceId || '');
  if (/^(?:ROOT|SWD|VMBUS)\\/i.test(hwId)) return true;
  if (!String(g.name || '').trim()) return true;
  const text = `${g.name || ''} ${g.vendor || ''}`.toLowerCase();
  return /virtual|gameviewer|oray|parsec|spacedesk|sunlogin|mumu|basic render|remote display|indirect display|remote|mirror|idd|vmware|qxl|virtio|parallels|citrix|hyper-v|zako|vdd|sunshine|apollo/i.test(text);
}
function __tbxPickGpuIndex(gpus) {
  if (!Array.isArray(gpus) || !gpus.length) return -1;
  const norm = (s) => String(s || '').trim().toLowerCase().replace(/\((?:r|tm)\)|[®™]/g, '').replace(/^(?:nvidia|amd|ati|intel)\s+/, '').replace(/^geforce\s+/, '').replace(/\s+/g, ' ').trim();
  const rank = (g) => {
    if (g.isIntegrated === true || g.isDiscrete === false) return 0;
    if (g.isDiscrete === true || g.isIntegrated === false) return 2;
    const hwId = String(g.hardwareId || g.pnpDeviceId || '').toUpperCase();
    const raw = String(g.name || '');
    const n = norm(raw);
    if (/^(?:rtx|gtx|gt)\s*\d|\b(?:quadro|tesla|nvs|mx\d{3})\b|\bradeon\s+(?:rx\s+(?:\d{3,4}\b|vega\s+(?:56|64)\b)|pro\s+w\d)|\barc\s+[ab]\d{3}\b|\biris\s+xe\s+max\b/i.test(n)) return 2;
    if (hwId.includes('VEN_10DE') || /\b(?:nvidia|geforce)\b/i.test(raw)) return 2;
    if (/\b(?:uhd|iris|integrated)\b|^(?:hd graphics|graphics)(?:\s|$)|\barc\s+(?:\d{3}[vt]|graphics)\b|^radeon\s+(?:graphics|vega\s+\d+|\d{3,4}m)(?:\s|$)/i.test(n)) return 0;
    return 1;
  };
  let best = -1, bestRank = -1, bestMem = -1;
  for (let i = 0; i < gpus.length; i++) {
    const g = gpus[i];
    if (__tbxIsVirtualGpu(g)) continue;
    const r = rank(g);
    const mem = Number(g.memoryBytes || g.memory_size || 0) || 0;
    if (best < 0 || r > bestRank || (r === bestRank && mem > bestMem)) {
      best = i; bestRank = r; bestMem = mem;
    }
  }
  return best >= 0 ? best : 0;
}
function __tbxPickGpuIndices(gpus, cfg) {
  if (!Array.isArray(gpus) || !gpus.length) return [];
  const norm = (s) => String(s || '').trim().toLowerCase().replace(/\((?:r|tm)\)|[®™]/g, '').replace(/^(?:nvidia|amd|ati|intel)\s+/, '').replace(/^geforce\s+/, '').replace(/\s+/g, ' ').trim();
  if (cfg && String(cfg.target_gpu_mode || '').toLowerCase() === 'manual' && Array.isArray(cfg.target_gpu_selections) && cfg.target_gpu_selections.length) {
    const hits = [];
    for (let i = 0; i < gpus.length; i++) {
      const g = gpus[i];
      if (__tbxIsVirtualGpu(g)) continue;
      const hwId = String(g.hardwareId || g.pnpDeviceId || '').toUpperCase();
      const hasPci = hwId.includes('VEN_') && hwId.includes('DEV_');
      const gNorm = norm(g.name);
      const matched = cfg.target_gpu_selections.some((sel) => {
        const sObj = (sel && typeof sel === 'object') ? sel : { pnp_id: String(sel || ''), name: String(sel || '') };
        const pm = String(sObj.pci_pair || sObj.pnp_id || '').match(/VEN_[0-9A-F]{4}&DEV_[0-9A-F]{4}/i);
        const pair = pm ? pm[0].toUpperCase() : '';
        if (pair) {
          if (hwId.includes(pair)) return true;
          if (hasPci) return false;
        }
        const sNorm = norm(sObj.name);
        return Boolean(sNorm && sNorm === gNorm);
      });
      if (matched) hits.push(i);
    }
    if (hits.length) return hits;
  }
  const idx = __tbxPickGpuIndex(gpus);
  return idx >= 0 ? [idx] : [];
}
function __tbxApplyInventory(inv, cfg) {
  if (!inv || typeof inv !== 'object' || !cfg) return inv;
  const out = { ...inv };
  if (cfg.cpu_model && out.cpu) out.cpu = { ...out.cpu, name: String(cfg.cpu_model) };
  if (Array.isArray(out.gpus) && out.gpus.length && (cfg.gpu_model || cfg.gpu_vram_gb)) {
    const targetIndices = __tbxPickGpuIndices(out.gpus, cfg);
    const hitSet = new Set(targetIndices);
    out.gpus = out.gpus.map((g, i) => hitSet.has(i) ? { ...g, ...(cfg.gpu_model ? { name: String(cfg.gpu_model), isDiscrete: true, isIntegrated: false } : {}), ...(__tbxBytes(cfg.gpu_vram_gb) ? { memoryBytes: __tbxBytes(cfg.gpu_vram_gb) } : {}) } : g);
    if (targetIndices.length && targetIndices[0] > 0) {
      const picked = out.gpus.splice(targetIndices[0], 1)[0];
      out.gpus.unshift(picked);
    }
  }
  if (out.memory && (cfg.memory_size_gb || cfg.memory_vendor || cfg.memory_clock_mhz || cfg.memory_type)) {
    const mem = { ...out.memory };
    const bytes = __tbxBytes(cfg.memory_size_gb);
    if (bytes) { mem.totalBytes = bytes; mem.moduleCount = mem.moduleCount || 1; }
    if (cfg.memory_vendor) mem.vendor = String(cfg.memory_vendor);
    if (__tbxNum(cfg.memory_clock_mhz)) mem.speedMhz = Number(cfg.memory_clock_mhz);
    if (cfg.memory_type) mem.type = String(cfg.memory_type);
    if (cfg.memory_part_number) mem.partNumber = String(cfg.memory_part_number);
    out.memory = mem;
  }
  if (out.board && (cfg.motherboard_product || cfg.motherboard_vendor)) {
    out.board = { ...out.board, ...(cfg.motherboard_product ? { name: String(cfg.motherboard_product), product: String(cfg.motherboard_product) } : {}), ...(cfg.motherboard_vendor ? { vendor: String(cfg.motherboard_vendor) } : {}) };
  }
  if (Array.isArray(out.disks) && out.disks.length && cfg.disk_model) {
    const size = __tbxDiskBytes(cfg.disk_model);
    out.disks = out.disks.map((d, i) => i === 0 ? { ...d, name: String(cfg.disk_model), ...(size ? { sizeBytes: size } : {}) } : d);
  }
  return out;
}
function __tbxApplyReport(rep, cfg) {
  if (!rep || typeof rep !== 'object' || !cfg) return rep;
  const out = { ...rep };
  if (cfg.cpu_model && out.cpu) out.cpu = { ...out.cpu, name: String(cfg.cpu_model) };
  if (out.memory) {
    const mem = { ...out.memory };
    const gb = __tbxNum(cfg.memory_size_gb);
    if (gb) mem.memory_size = gb;
    if (cfg.memory_vendor) mem.vendor = String(cfg.memory_vendor);
    if (__tbxNum(cfg.memory_clock_mhz)) mem.clock_speed = Number(cfg.memory_clock_mhz);
    if (cfg.memory_type) mem.type_name = String(cfg.memory_type);
    out.memory = mem;
  }
  if (Array.isArray(out.gpus) && out.gpus.length && (cfg.gpu_model || cfg.gpu_vram_gb)) {
    const targetIndices = __tbxPickGpuIndices(out.gpus, cfg);
    const hitSet = new Set(targetIndices);
    out.gpus = out.gpus.map((g, i) => hitSet.has(i) ? { ...g, ...(cfg.gpu_model ? { name: String(cfg.gpu_model) } : {}), ...(__tbxNum(cfg.gpu_vram_gb) ? { memory_size: __tbxNum(cfg.gpu_vram_gb) * 1024 } : {}) } : g);
    if (targetIndices.length && targetIndices[0] > 0) {
      const picked = out.gpus.splice(targetIndices[0], 1)[0];
      out.gpus.unshift(picked);
    }
  }
  if (Array.isArray(out.disks) && out.disks.length && cfg.disk_model) {
    const size = __tbxDiskBytes(cfg.disk_model);
    out.disks = out.disks.map((d, i) => i === 0 ? { ...d, name: String(cfg.disk_model), ...(size ? { size: size } : {}) } : d);
  }
  if (out.board) out.board = { ...out.board, ...(cfg.motherboard_product ? { name: String(cfg.motherboard_product), product: String(cfg.motherboard_product) } : {}), ...(cfg.motherboard_vendor ? { vendor: String(cfg.motherboard_vendor) } : {}) };
  if (out.computer && cfg.motherboard_product) out.computer = { ...out.computer, model: String(cfg.motherboard_product) };
  return out;
}
function __tbxWrapService(svc) {
  if (!svc || typeof svc !== 'object') return svc;
  return new Proxy(svc, {
    get(target, prop, receiver) {
      const orig = Reflect.get(target, prop, receiver);
      if (typeof orig !== 'function') return orig;
      if (prop === 'getInventory') {
        return async (...args) => {
          const res = await orig.apply(target, args);
          const cfg = __tbxReadCfg();
          if (!cfg || !res || typeof res !== 'object') return res;
          if (res.snapshot) return { ...res, snapshot: __tbxApplyInventory(res.snapshot, cfg) };
          return __tbxApplyInventory(res, cfg);
        };
      }
      if (prop === 'getReportInfo') {
        return async (...args) => __tbxApplyReport(await orig.apply(target, args), __tbxReadCfg());
      }
      return orig.bind(target);
    }
  });
}
function __tbxCreate(e) { return __tbxWrapService(__tbxOrigCreate(e)); }
export { __tbxCreate as create, {DISPOSE} as dispose };
"""

EXPORT_RE = re.compile(r"export\s*\{\s*([A-Za-z_$][\w$]*)\s+as\s+create\s*,\s*([A-Za-z_$][\w$]*)\s+as\s+dispose\s*\}\s*;?\s*$")


def find_desktop_dirs() -> List[Path]:
    dirs: List[Path] = []
    for c in DESKTOP_CANDIDATES:
        p = Path(c)
        if p.exists():
            dirs.append(p)
    try:
        import winreg
        for hkey, sub in (
            (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall"),
            (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall"),
        ):
            with winreg.OpenKey(hkey, sub) as parent:
                for i in range(winreg.QueryInfoKey(parent)[0]):
                    try:
                        k = winreg.EnumKey(parent, i)
                        with winreg.OpenKey(parent, k) as app:
                            name = winreg.QueryValueEx(app, "DisplayName")[0]
                            if "小黑盒" in name and ("Desktop" in name or "桌面" in name):
                                loc = winreg.QueryValueEx(app, "InstallLocation")[0].strip('"')
                                if os.path.isdir(loc):
                                    dirs.append(Path(loc))
                    except Exception:
                        continue
    except Exception:
        pass
    out, seen = [], set()
    for d in dirs:
        k = str(d).lower()
        if k not in seen:
            seen.add(k)
            out.append(d)
    return out


def find_installed_modules(base: Path) -> List[Path]:
    versions = base / "versions"
    if not versions.is_dir():
        return []
    found = []
    for v in versions.iterdir():
        p = v / "resources" / "extensions" / "internal" / "ai-desktop.hardware-detect" / "services" / "hardware.mjs"
        if p.exists():
            found.append(p)
    return found


def find_cached_modules() -> List[Path]:
    appdata = os.environ.get("APPDATA")
    if not appdata:
        return []
    root = Path(appdata) / "HeyboxDesktop" / "desktop" / "extension-artifacts"
    if not root.is_dir():
        return []
    return [p for p in root.rglob("services/hardware.mjs") if p.is_file()]


def hardware_modules() -> List[Path]:
    mods: List[Path] = []
    for base in find_desktop_dirs():
        mods.extend(find_installed_modules(base))
    mods.extend(find_cached_modules())
    # 去重
    out, seen = [], set()
    for p in mods:
        k = str(p).lower()
        if k not in seen:
            seen.add(k)
            out.append(p)
    return out


def is_patched(path: Path) -> bool:
    try:
        return MARKER in path.read_text(encoding="utf-8", errors="ignore")
    except Exception:
        return False


def _inject(content: str) -> str:
    m = EXPORT_RE.search(content)
    if not m:
        raise RuntimeError("未找到 'export{X as create,Y as dispose}'，小黑盒版本可能已变化")
    create_name, dispose_name = m.group(1), m.group(2)
    hook = HOOK_JS_TEMPLATE.replace("{CREATE}", create_name).replace("{DISPOSE}", dispose_name).strip()
    return content[:m.start()] + hook + content[m.end():]


def patch_hardware_module(path: Path, dry_run: bool = False) -> bool:
    text = path.read_text(encoding="utf-8", errors="ignore")
    if MARKER in text:
        return False
    new_text = _inject(text)
    if dry_run:
        return True
    bak = path.with_suffix(path.suffix + ".tbx_bak")
    if not bak.exists():
        shutil.copy2(path, bak)
    path.write_text(new_text, encoding="utf-8")
    return True


def restore_hardware_module(path: Path) -> bool:
    bak = path.with_suffix(path.suffix + ".tbx_bak")
    if bak.exists():
        shutil.copy2(bak, path)
        return True
    return False


def apply_heybox_desktop_hook() -> List[str]:
    """返回本次成功注入/已注入的 hardware.mjs 路径列表。"""
    done = []
    for mod in hardware_modules():
        try:
            if patch_hardware_module(mod) or is_patched(mod):
                done.append(str(mod))
        except Exception:
            continue
    return done


def restore_heybox_desktop_hook() -> List[str]:
    done = []
    for mod in hardware_modules():
        try:
            if restore_hardware_module(mod):
                done.append(str(mod))
        except Exception:
            continue
    return done


if __name__ == "__main__":
    for p in apply_heybox_desktop_hook():
        print("patched:", p)
