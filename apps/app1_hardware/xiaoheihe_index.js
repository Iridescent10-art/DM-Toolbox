// ====== Xiaoheihe Hardware Detection Hook ======
(function() {
  try {
    const fs = require('fs');
    const Module = require('module');

    function loadConfig() {
      const path = require('path');
      const candidates = [];
      if (process.env.APPDATA) {
        candidates.push(path.join(process.env.APPDATA, 'ToolboxMaster', 'config', 'app1_hardware', 'config.json'));
      }
      if (process.env.LOCALAPPDATA) {
        candidates.push(path.join(process.env.LOCALAPPDATA, 'ToolboxMaster', 'config', 'app1_hardware', 'config.json'));
      }
      candidates.push('C:\\Users\\Public\\Hardware_Config.json');
      candidates.push('C:\\ToolboxData\\config\\app1_hardware\\config.json');
      if (process.env.ProgramFiles) {
        candidates.push(path.join(process.env.ProgramFiles, 'DMBOX', 'apps', 'app1_hardware', 'config.json'));
      }
      if (process.env['ProgramFiles(x86)']) {
        candidates.push(path.join(process.env['ProgramFiles(x86)'], 'DMBOX', 'apps', 'app1_hardware', 'config.json'));
      }
      candidates.push('D:\\AI\\整合包\\apps\\app1_hardware\\config.json');
      candidates.push('D:\\AI\\自定义配置\\config.json');

      for (const p of candidates) {
        try {
          if (fs.existsSync(p)) {
            const raw = fs.readFileSync(p, 'utf8');
            const data = JSON.parse(raw);
            if (data && data.custom_target) return data.custom_target;
          }
        } catch (e) {}
      }
      return null;
    }

    function applyCustomConfig(info) {
      if (!info) return;
      try {
        const target = loadConfig();
        if (!target) return;
        
        // 1. GPU Hook（笔记本双显卡场景优先改独显，如 RTX 3060 Laptop GPU，不误改核显/虚拟显卡）
        if (Array.isArray(info.gpus) && info.gpus.length > 0 && (target.gpu_model || target.gpu_vram_gb)) {
          const isVirtualGpu = (g) => {
            if (!g || typeof g !== 'object') return true;
            if (g.isVirtual === true) return true;
            const hwId = String(g.hardwareId || g.pnpDeviceId || '');
            if (/^(?:ROOT|SWD|VMBUS)\\/i.test(hwId)) return true;
            const text = `${g.name || ''} ${g.vendor || ''}`.toLowerCase();
            if (!String(g.name || '').trim()) return true;
            return /virtual|gameviewer|oray|parsec|spacedesk|sunlogin|mumu|basic render|remote display|indirect display|remote|mirror|idd|vmware|qxl|virtio|parallels|citrix|hyper-v|zako|vdd|sunshine|apollo/i.test(text);
          };
          const normGpuName = (name) => String(name || '').trim().toLowerCase()
            .replace(/\((?:r|tm)\)|[®™]/g, '')
            .replace(/^(?:nvidia|amd|ati|intel)\s+/, '')
            .replace(/^geforce\s+/, '')
            .replace(/\s+/g, ' ').trim();
          const gpuDiscreteRank = (g) => {
            if (g.isIntegrated === true || g.isDiscrete === false) return 0;
            if (g.isDiscrete === true || g.isIntegrated === false) return 2;
            const hwId = String(g.hardwareId || g.pnpDeviceId || '').toUpperCase();
            const raw = String(g.name || '');
            const norm = normGpuName(raw);
            if (/^(?:rtx|gtx|gt)\s*\d|\b(?:quadro|tesla|nvs|mx\d{3})\b|\bradeon\s+(?:rx\s+(?:\d{3,4}\b|vega\s+(?:56|64)\b)|pro\s+w\d)|\barc\s+[ab]\d{3}\b|\biris\s+xe\s+max\b/i.test(norm)) return 2;
            if (hwId.includes('VEN_10DE') || /\b(?:nvidia|geforce)\b/i.test(raw)) return 2;
            if (/\b(?:uhd|iris|integrated)\b|^(?:hd graphics|graphics)(?:\s|$)|\barc\s+(?:\d{3}[vt]|graphics)\b|^radeon\s+(?:graphics|vega\s+\d+|\d{3,4}m)(?:\s|$)/i.test(norm)) return 0;
            return 1;
          };
          const gpuVendorRank = (g) => {
            const hwId = String(g.hardwareId || g.pnpDeviceId || '').toUpperCase();
            const text = `${g.name || ''} ${g.vendor || ''}`.toLowerCase();
            if (hwId.includes('VEN_10DE') || /nvidia|geforce/.test(text)) return 3;
            if (hwId.includes('VEN_1002') || /amd|radeon/.test(text)) return 2;
            if (hwId.includes('VEN_8086') || /intel/.test(text)) return 1;
            return 0;
          };
          const targetIndices = [];
          if (String(target.target_gpu_mode || '').toLowerCase() === 'manual' && Array.isArray(target.target_gpu_selections) && target.target_gpu_selections.length > 0) {
            for (let i = 0; i < info.gpus.length; i++) {
              const g = info.gpus[i];
              if (isVirtualGpu(g)) continue;
              const hwId = String(g.hardwareId || g.pnpDeviceId || '').toUpperCase();
              const hasPci = hwId.includes('VEN_') && hwId.includes('DEV_');
              const gNorm = normGpuName(g.name);
              const matched = target.target_gpu_selections.some((sel) => {
                const sObj = (sel && typeof sel === 'object') ? sel : { pnp_id: String(sel || ''), name: String(sel || '') };
                const pairMatch = String(sObj.pci_pair || sObj.pnp_id || '').match(/VEN_[0-9A-F]{4}&DEV_[0-9A-F]{4}/i);
                const pair = pairMatch ? pairMatch[0].toUpperCase() : '';
                if (pair) {
                  if (hwId.includes(pair)) return true;
                  if (hasPci) return false;
                }
                const sNorm = normGpuName(sObj.name);
                return Boolean(sNorm && sNorm === gNorm);
              });
              if (matched) targetIndices.push(i);
            }
          }
          if (targetIndices.length === 0) {
            let bestIdx = -1, bestDisc = -1, bestVend = -1, bestMem = -1;
            for (let i = 0; i < info.gpus.length; i++) {
              const g = info.gpus[i];
              if (isVirtualGpu(g)) continue;
              const disc = gpuDiscreteRank(g);
              const vend = gpuVendorRank(g);
              const mem = Number(g.memory_size || g.memoryBytes || 0) || 0;
              if (bestIdx < 0 || disc > bestDisc || (disc === bestDisc && (vend > bestVend || (vend === bestVend && mem > bestMem)))) {
                bestIdx = i; bestDisc = disc; bestVend = vend; bestMem = mem;
              }
            }
            targetIndices.push(bestIdx >= 0 ? bestIdx : 0);
          }
          const vramMb = target.gpu_vram_gb ? Math.round(Number(target.gpu_vram_gb) * 1024) : 0;
          for (const idx of targetIndices) {
            const picked = info.gpus[idx];
            if (!picked) continue;
            if (target.gpu_model) picked.name = target.gpu_model;
            if (Number.isFinite(vramMb) && vramMb > 0) picked.memory_size = vramMb;
          }
          const firstIdx = targetIndices[0];
          if (firstIdx > 0) {
            const [firstPicked] = info.gpus.splice(firstIdx, 1);
            info.gpus.unshift(firstPicked);
          }
        }
        
        // 2. CPU Hook
        if (info.cpu) {
          if (target.cpu_model) {
            info.cpu.name = target.cpu_model;
            const coreMatch = target.cpu_model.match(/(\d+)-Core/i);
            if (coreMatch) {
              info.cpu.cores = parseInt(coreMatch[1], 10);
            } else if (/9950|7950|14900|13900|285K/i.test(target.cpu_model)) {
              info.cpu.cores = 16;
            } else if (/9850|9800|7800|9700|14700|265K/i.test(target.cpu_model)) {
              info.cpu.cores = 8;
            } else if (/9600|7600|14600|245K/i.test(target.cpu_model)) {
              info.cpu.cores = 6;
            }
          }
        }

        // 3. Motherboard Hook
        if (info.board) {
          const v = (target.motherboard_vendor || info.board.vendor || '').trim();
          const p = (target.motherboard_product || info.board.product || '').trim();
          if (v) info.board.vendor = v;
          if (p) info.board.product = p;

          let fullBoard = p;
          if (v && !p.toLowerCase().startsWith(v.toLowerCase())) {
            fullBoard = `${v} ${p}`;
          }
          info.board.name = fullBoard;
        }
        if (info.computer) {
          const v = (target.motherboard_vendor || info.computer.vendor || '').trim();
          const p = (target.motherboard_product || info.computer.model || '').trim();
          if (v) info.computer.vendor = v;
          if (p) {
            let fullModel = p;
            if (v && !p.toLowerCase().startsWith(v.toLowerCase())) {
              fullModel = `${v} ${p}`;
            }
            info.computer.model = fullModel;
          }
        }

        // 4. Memory Hook
        //    默认不覆盖 type_name：小黑盒原本不显示 "DDR5" 后缀，强制写入会变成
        //    "128GB Asgard 6000MHz DDR5"。只有配置里显式给了 memory_type 才覆盖。
        if (info.memory) {
          if (target.memory_vendor) info.memory.vendor = target.memory_vendor;
          if (target.memory_size_gb) {
            // 小黑盒 / Electron IPC 的硬件 JSON 只接受整数 MB；
            // 容量允许小数（如 127.66 GB），这里换算后取整，避免 JSON 序列化/校验报错。
            const memMb = Math.round(Number(target.memory_size_gb) * 1024);
            if (Number.isFinite(memMb) && memMb > 0) info.memory.memory_size = memMb;
          }
          if (target.memory_clock_mhz) info.memory.clock_speed = target.memory_clock_mhz;
          if (target.memory_type) info.memory.type_name = target.memory_type;
        }
        if (Array.isArray(info.memories) && info.memories.length > 0) {
          for (const m of info.memories) {
            if (target.memory_vendor) m.vendor = target.memory_vendor;
            if (target.memory_clock_mhz) m.clock_speed = target.memory_clock_mhz;
            if (target.memory_type) m.type_name = target.memory_type;
          }
        }

        // 5. Disk Hook
        if (Array.isArray(info.disks) && info.disks.length > 0) {
          if (target.disk_model) {
            info.disks[0].name = target.disk_model;
            if (/4TB|4000/i.test(target.disk_model)) {
              info.disks[0].size = 4000787030016;
            } else if (/2TB|2000|2048/i.test(target.disk_model)) {
              info.disks[0].size = 2000398934016;
            } else if (/1TB|1000|1024/i.test(target.disk_model)) {
              info.disks[0].size = 1000204886016;
            }
          }
        }
      } catch (err) {}
    }

    const origNode = Module._extensions['.node'];
    Module._extensions['.node'] = function(module, filename) {
      origNode(module, filename);
      if (filename && filename.toLowerCase().includes('acc_hardware_helper.node')) {
        const origGet = module.exports.getHardwareInfo;
        if (typeof origGet === 'function') {
          module.exports.getHardwareInfo = function(cb) {
            origGet.call(this, function(info) {
              applyCustomConfig(info);
              if (typeof cb === 'function') cb(info);
            });
          };
        }
      }
    };
  } catch (e) {}
})();
// ===============================================

let args = process.argv.slice(1)
if (args.includes('--load_js')) {
  require('./src/main')
} else {
  require('./bytenode/loader/index')
  require('./source/main')
}
