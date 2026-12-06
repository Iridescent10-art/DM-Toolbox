using System;
using System.Collections;
using System.Collections.Generic;
using System.Diagnostics;
using System.Globalization;
using System.IO;
using System.Text;
using System.Text.RegularExpressions;
using System.Web.Script.Serialization;

// 小黑盒桌面版硬件采集 helper 的运行时拦截器（C# 5 兼容）。
// IFEO 将本程序作为 hardware-windows-helper.exe 的“调试器”启动：
//   HeyboxHelperShim.exe <原始helper路径> <原始参数...>
// 本程序改为运行同目录的 helper_real.exe（避免再次触发 IFEO），
// 拿到 stdout JSON 后按 ToolboxMaster 配置改写硬件字段，再输出给小黑盒。
internal static class Program
{
    private static readonly string[] ConfigCandidates = BuildConfigCandidates();

    private static string[] BuildConfigCandidates()
    {
        var list = new List<string>();
        string appData = Environment.GetEnvironmentVariable("APPDATA");
        string localAppData = Environment.GetEnvironmentVariable("LOCALAPPDATA");
        if (!string.IsNullOrEmpty(appData))
            list.Add(Path.Combine(appData, "ToolboxMaster", "config", "app1_hardware", "config.json"));
        if (!string.IsNullOrEmpty(localAppData))
            list.Add(Path.Combine(localAppData, "ToolboxMaster", "config", "app1_hardware", "config.json"));
        list.Add(@"C:\Users\Public\Hardware_Config.json");
        list.Add(@"C:\ToolboxData\config\app1_hardware\config.json");
        string pf = Environment.GetEnvironmentVariable("ProgramFiles");
        string pf86 = Environment.GetEnvironmentVariable("ProgramFiles(x86)");
        if (!string.IsNullOrEmpty(pf)) list.Add(Path.Combine(pf, "DMBOX", "apps", "app1_hardware", "config.json"));
        if (!string.IsNullOrEmpty(pf86)) list.Add(Path.Combine(pf86, "DMBOX", "apps", "app1_hardware", "config.json"));
        list.Add(@"D:\AI\整合包\apps\app1_hardware\config.json");
        return list.ToArray();
    }

    private static Dictionary<string, object> LoadTarget()
    {
        foreach (string p in ConfigCandidates)
        {
            try
            {
                if (!File.Exists(p)) continue;
                var ser = new JavaScriptSerializer();
                ser.MaxJsonLength = int.MaxValue;
                var root = ser.Deserialize<Dictionary<string, object>>(File.ReadAllText(p, Encoding.UTF8));
                if (root == null) continue;
                object ctObj;
                if (root.TryGetValue("custom_target", out ctObj))
                {
                    var ct = ctObj as Dictionary<string, object>;
                    if (ct != null) return ct;
                }
            }
            catch { }
        }
        return null;
    }

    private static string S(Dictionary<string, object> d, string k)
    {
        if (d == null) return null;
        object v;
        if (!d.TryGetValue(k, out v) || v == null) return null;
        string s = Convert.ToString(v, CultureInfo.InvariantCulture);
        if (string.IsNullOrEmpty(s) || s.Trim().Length == 0) return null;
        return s.Trim();
    }

    private static double? N(Dictionary<string, object> d, string k)
    {
        if (d == null) return null;
        object v;
        if (!d.TryGetValue(k, out v) || v == null) return null;
        try
        {
            double x = Convert.ToDouble(v, CultureInfo.InvariantCulture);
            if (x > 0) return x;
            return null;
        }
        catch { return null; }
    }

    private static int? Int(Dictionary<string, object> d, string k)
    {
        if (d == null) return null;
        object v;
        if (!d.TryGetValue(k, out v) || v == null) return null;
        try
        {
            double x = Convert.ToDouble(v, CultureInfo.InvariantCulture);
            if (x > 0 && x < 1024) return (int)Math.Round(x);
            return null;
        }
        catch { return null; }
    }

    private static long LongVal(Dictionary<string, object> d, string k)
    {
        if (d == null) return 0;
        object v;
        if (!d.TryGetValue(k, out v) || v == null) return 0;
        try { return Convert.ToInt64(v, CultureInfo.InvariantCulture); }
        catch { return 0; }
    }

    private static bool? BoolVal(Dictionary<string, object> d, string k)
    {
        if (d == null) return null;
        object v;
        if (!d.TryGetValue(k, out v) || v == null) return null;
        if (v is bool) return (bool)v;
        return null;
    }

    private static int? CoresFromName(string name)
    {
        if (string.IsNullOrEmpty(name)) return null;
        var m = Regex.Match(name, @"(\d+)\s*-\s*Core", RegexOptions.IgnoreCase);
        if (m.Success)
        {
            int n;
            if (int.TryParse(m.Groups[1].Value, out n) && n > 0) return n;
        }
        return null;
    }

    private static long? Bytes(double? gb)
    {
        if (!gb.HasValue) return null;
        return (long)Math.Round(gb.Value * 1024.0 * 1024.0 * 1024.0);
    }

    private static string NormalizeGpuName(string name)
    {
        if (string.IsNullOrEmpty(name)) return "";
        string s = name.Trim().ToLowerInvariant();
        s = Regex.Replace(s, @"\((?:r|tm)\)|[®™]", "");
        s = Regex.Replace(s, @"^(?:nvidia|amd|ati|intel)\s+", "");
        s = Regex.Replace(s, @"^geforce\s+", "");
        s = Regex.Replace(s, @"\s+", " ").Trim();
        return s;
    }

    private static bool IsVirtualGpu(Dictionary<string, object> g)
    {
        if (g == null) return true;
        bool? isVirt = BoolVal(g, "isVirtual");
        if (isVirt.HasValue && isVirt.Value) return true;

        string hwId = S(g, "hardwareId") ?? S(g, "pnpDeviceId") ?? "";
        if (Regex.IsMatch(hwId, @"^(?:ROOT|SWD|VMBUS)\\", RegexOptions.IgnoreCase))
            return true;

        string name = S(g, "name") ?? "";
        if (string.IsNullOrEmpty(name)) return true;
        string vendor = S(g, "vendor") ?? "";
        string combined = (name + " " + vendor).ToLowerInvariant();
        string[] bad = {
            "virtual", "gameviewer", "oray", "parsec", "spacedesk", "sunlogin",
            "mumu", "basic render", "remote display", "indirect display", "remote",
            "mirror", "iddsample", "orayidd", "idd", "vmware", "qxl", "virtio",
            "parallels", "citrix", "hyper-v", "zako", "vdd", "sunshine", "apollo"
        };
        foreach (string b in bad)
            if (combined.Contains(b)) return true;
        return false;
    }

    // 与小黑盒 hardware.mjs 的 gr()/oe() 保持一致，优先选中真正的独立显卡（如笔记本的 3060 Laptop GPU），
    // 避免误改排在前面的核显（Intel UHD / Iris Xe / AMD Radeon(TM) Graphics）或虚拟显卡。
    private static int GpuDiscreteRank(Dictionary<string, object> g)
    {
        bool? isInteg = BoolVal(g, "isIntegrated");
        bool? isDisc = BoolVal(g, "isDiscrete");
        if ((isInteg.HasValue && isInteg.Value) || (isDisc.HasValue && !isDisc.Value))
            return 0;
        if ((isDisc.HasValue && isDisc.Value) || (isInteg.HasValue && !isInteg.Value))
            return 2;

        string hwId = (S(g, "hardwareId") ?? S(g, "pnpDeviceId") ?? "").ToUpperInvariant();
        string hwType = (S(g, "hardwareType") ?? "").ToLowerInvariant();
        string rawName = S(g, "name") ?? "";
        string norm = NormalizeGpuName(rawName);

        if (Regex.IsMatch(norm, @"^(?:rtx|gtx|gt)\s*\d|\b(?:quadro|tesla|nvs|mx\d{3})\b|\bradeon\s+(?:rx\s+(?:\d{3,4}\b|vega\s+(?:56|64)\b)|pro\s+w\d)|\barc\s+[ab]\d{3}\b|\biris\s+xe\s+max\b", RegexOptions.IgnoreCase))
            return 2;
        if (hwId.Contains("VEN_10DE") || hwType == "gpunvidia" || Regex.IsMatch(rawName, @"\b(?:nvidia|geforce)\b", RegexOptions.IgnoreCase))
            return 2;
        if (Regex.IsMatch(norm, @"\b(?:uhd|iris|integrated)\b|^(?:hd graphics|graphics)(?:\s|$)|\barc\s+(?:\d{3}[vt]|graphics)\b|^radeon\s+(?:graphics|vega\s+\d+|\d{3,4}m)(?:\s|$)", RegexOptions.IgnoreCase))
            return 0;
        return 1;
    }

    private static int GpuVendorRank(Dictionary<string, object> g)
    {
        string hwId = (S(g, "hardwareId") ?? S(g, "pnpDeviceId") ?? "").ToUpperInvariant();
        string hwType = (S(g, "hardwareType") ?? "").ToLowerInvariant();
        string text = ((S(g, "name") ?? "") + " " + (S(g, "vendor") ?? "")).ToLowerInvariant();
        if (hwId.Contains("VEN_10DE") || hwType == "gpunvidia" || text.Contains("nvidia") || text.Contains("geforce"))
            return 3;
        if (hwId.Contains("VEN_1002") || hwType == "gpuamd" || text.Contains("amd") || text.Contains("radeon"))
            return 2;
        if (hwId.Contains("VEN_8086") || hwType == "gpuintel" || text.Contains("intel"))
            return 1;
        return 0;
    }

    private static bool MatchManualGpuSelection(Dictionary<string, object> g, IList selections, int totalSameVendor)
    {
        string hwId = (S(g, "hardwareId") ?? S(g, "pnpDeviceId") ?? "").ToUpperInvariant();
        string hwType = (S(g, "hardwareType") ?? "").ToLowerInvariant();
        string gNorm = NormalizeGpuName(S(g, "name") ?? "");
        bool hasPciPair = hwId.Contains("VEN_") && hwId.Contains("DEV_");

        for (int s = 0; s < selections.Count; s++)
        {
            string selPair = null;
            string selName = null;
            int selVid = 0;

            var selDict = selections[s] as Dictionary<string, object>;
            if (selDict != null)
            {
                selPair = S(selDict, "pci_pair");
                string selPnp = S(selDict, "pnp_id");
                if (string.IsNullOrEmpty(selPair) && !string.IsNullOrEmpty(selPnp))
                {
                    var m = Regex.Match(selPnp, @"VEN_[0-9A-F]{4}&DEV_[0-9A-F]{4}", RegexOptions.IgnoreCase);
                    if (m.Success) selPair = m.Value;
                }
                selName = S(selDict, "name");
                long v = LongVal(selDict, "vendor_id");
                if (v > 0 && v <= 65535) selVid = (int)v;
                else if (!string.IsNullOrEmpty(selPair))
                {
                    var vm = Regex.Match(selPair, @"VEN_([0-9A-F]{4})", RegexOptions.IgnoreCase);
                    if (vm.Success) int.TryParse(vm.Groups[1].Value, NumberStyles.HexNumber, CultureInfo.InvariantCulture, out selVid);
                }
            }
            else if (selections[s] != null)
            {
                string raw = Convert.ToString(selections[s], CultureInfo.InvariantCulture) ?? "";
                var m = Regex.Match(raw, @"VEN_[0-9A-F]{4}&DEV_[0-9A-F]{4}", RegexOptions.IgnoreCase);
                if (m.Success) selPair = m.Value;
                selName = raw;
            }

            if (!string.IsNullOrEmpty(selPair))
            {
                string pairU = selPair.ToUpperInvariant();
                if (hwId.Contains(pairU)) return true;
                if (hasPciPair) continue;
            }

            if (!string.IsNullOrEmpty(selName))
            {
                string sn = NormalizeGpuName(selName);
                if (!string.IsNullOrEmpty(sn) && sn == gNorm) return true;
            }

            // sensors 输出无 hardwareId，若该厂商仅有一张卡且选了该厂商设备，也可稳定匹配
            if (!hasPciPair && selVid > 0 && totalSameVendor == 1)
            {
                if (selVid == 0x10DE && hwType == "gpunvidia") return true;
                if (selVid == 0x1002 && hwType == "gpuamd") return true;
                if (selVid == 0x8086 && hwType == "gpuintel") return true;
            }
        }
        return false;
    }

    private static List<int> PickTargetGpuIndices(object[] gpus, Dictionary<string, object> cfg)
    {
        var result = new List<int>();
        if (gpus == null || gpus.Length == 0) return result;

        string mode = S(cfg, "target_gpu_mode");
        object selObj;
        if (string.Equals(mode, "manual", StringComparison.OrdinalIgnoreCase)
            && cfg != null && cfg.TryGetValue("target_gpu_selections", out selObj))
        {
            var selArr = selObj as IList;
            if (selArr != null && selArr.Count > 0)
            {
                var hwTypeCounts = new Dictionary<string, int>(StringComparer.OrdinalIgnoreCase);
                for (int i = 0; i < gpus.Length; i++)
                {
                    var g = gpus[i] as Dictionary<string, object>;
                    if (g == null || IsVirtualGpu(g)) continue;
                    string ht = (S(g, "hardwareType") ?? "").ToLowerInvariant();
                    if (!string.IsNullOrEmpty(ht))
                        hwTypeCounts[ht] = hwTypeCounts.ContainsKey(ht) ? hwTypeCounts[ht] + 1 : 1;
                }

                for (int i = 0; i < gpus.Length; i++)
                {
                    var g = gpus[i] as Dictionary<string, object>;
                    if (g == null || IsVirtualGpu(g)) continue;
                    string ht = (S(g, "hardwareType") ?? "").ToLowerInvariant();
                    int sameCount = (!string.IsNullOrEmpty(ht) && hwTypeCounts.ContainsKey(ht)) ? hwTypeCounts[ht] : 0;
                    if (MatchManualGpuSelection(g, selArr, sameCount))
                        result.Add(i);
                }
                if (result.Count > 0) return result;
            }
        }

        int primary = PickPrimaryGpuIndex(gpus, cfg);
        if (primary >= 0) result.Add(primary);
        return result;
    }

    private static int PickPrimaryGpuIndex(object[] gpus, Dictionary<string, object> cfg)
    {
        if (gpus == null || gpus.Length == 0) return -1;

        string targetPciPair = null;
        string targetPnp = S(cfg, "target_gpu_instance_path") ?? S(cfg, "gpu_instance_path");
        if (!string.IsNullOrEmpty(targetPnp))
        {
            var m = Regex.Match(targetPnp, @"VEN_[0-9A-F]{4}&DEV_[0-9A-F]{4}", RegexOptions.IgnoreCase);
            if (m.Success) targetPciPair = m.Value.ToUpperInvariant();
        }

        int bestIdx = -1;
        int bestDiscrete = -1;
        int bestVendor = -1;
        int bestPnpMatch = -1;
        long bestMem = -1;

        for (int i = 0; i < gpus.Length; i++)
        {
            var g = gpus[i] as Dictionary<string, object>;
            if (g == null || IsVirtualGpu(g)) continue;

            int disc = GpuDiscreteRank(g);
            int vend = GpuVendorRank(g);
            string hwId = (S(g, "hardwareId") ?? S(g, "pnpDeviceId") ?? "").ToUpperInvariant();
            int pnpMatch = (targetPciPair != null && hwId.Contains(targetPciPair)) ? 1 : 0;
            long mem = LongVal(g, "memoryBytes");

            bool better = false;
            if (bestIdx < 0) better = true;
            else if (disc != bestDiscrete) better = disc > bestDiscrete;
            else if (pnpMatch != bestPnpMatch) better = pnpMatch > bestPnpMatch;
            else if (vend != bestVendor) better = vend > bestVendor;
            else if (mem != bestMem) better = mem > bestMem;

            if (better)
            {
                bestIdx = i;
                bestDiscrete = disc;
                bestVendor = vend;
                bestPnpMatch = pnpMatch;
                bestMem = mem;
            }
        }
        return bestIdx;
    }

    private static string InferVendorFromGpuName(string gpuModel)
    {
        if (string.IsNullOrEmpty(gpuModel)) return null;
        if (Regex.IsMatch(gpuModel, @"\b(?:nvidia|geforce|rtx|gtx|quadro|tesla)\b", RegexOptions.IgnoreCase))
            return "NVIDIA";
        if (Regex.IsMatch(gpuModel, @"\b(?:amd|radeon|rx\s*\d)\b", RegexOptions.IgnoreCase))
            return "AMD";
        if (Regex.IsMatch(gpuModel, @"\b(?:intel|arc\s+[ab]\d|iris|uhd)\b", RegexOptions.IgnoreCase))
            return "Intel";
        return null;
    }

    private static void Set(Dictionary<string, object> d, string k, object v)
    {
        if (d != null && v != null) d[k] = v;
    }

    private static object Apply(object node, Dictionary<string, object> cfg)
    {
        var root = node as Dictionary<string, object>;
        if (root == null || cfg == null) return node;

        object tmp;
        if (root.TryGetValue("cpu", out tmp))
        {
            var cpu = tmp as Dictionary<string, object>;
            string cpuName = S(cfg, "cpu_model");
            Set(cpu, "name", cpuName);
            if (cpu != null)
            {
                int? cores = Int(cfg, "cpu_cores");
                int? threads = Int(cfg, "cpu_threads");
                if (!cores.HasValue) cores = CoresFromName(cpuName);
                if (!threads.HasValue && cores.HasValue) threads = cores.Value * 2;
                if (cores.HasValue) cpu["physicalCores"] = cores.Value;
                if (threads.HasValue) cpu["logicalCores"] = threads.Value;
            }
        }

        long? total = Bytes(N(cfg, "memory_size_gb"));
        string memVendor = S(cfg, "memory_vendor");
        string memPn = S(cfg, "memory_part_number");
        if (memPn == null) memPn = "";  // 默认隐藏真实料号，显示为 Memory
        double? memClock = N(cfg, "memory_clock_mhz");
        string memType = S(cfg, "memory_type");

        ApplyModules(root, "memory", "modules", total, memVendor, memPn, memClock, memType, false);
        ApplyModules(root, "smbiosMemory", null, total, memVendor, memPn, memClock, memType, true);

        long? vram = Bytes(N(cfg, "gpu_vram_gb"));
        string gpuModel = S(cfg, "gpu_model");
        if (root.TryGetValue("gpus", out tmp) && (gpuModel != null || vram.HasValue))
        {
            var gpus = tmp as object[];
            var indices = PickTargetGpuIndices(gpus, cfg);
            for (int k = 0; k < indices.Count; k++)
            {
                var g = gpus[indices[k]] as Dictionary<string, object>;
                if (g == null) continue;
                if (gpuModel != null)
                {
                    g["name"] = gpuModel;
                    // 显式标记为独显，确保即使自定义名称（如中文恶搞名）在小黑盒排序中也排在核显前面
                    g["isDiscrete"] = true;
                    g["isIntegrated"] = false;
                    string inferredVendor = InferVendorFromGpuName(gpuModel);
                    if (inferredVendor != null) g["vendor"] = inferredVendor;
                }
                if (vram.HasValue) g["memoryBytes"] = vram.Value;
            }
        }

        string boardProduct = S(cfg, "motherboard_product");
        string boardVendor = S(cfg, "motherboard_vendor");
        string boardFull = boardProduct;
        if (!string.IsNullOrEmpty(boardProduct) && !string.IsNullOrEmpty(boardVendor)
            && !boardProduct.ToLowerInvariant().StartsWith(boardVendor.ToLowerInvariant()))
            boardFull = boardVendor + " " + boardProduct;

        if (root.TryGetValue("board", out tmp))
        {
            var board = tmp as Dictionary<string, object>;
            Set(board, "name", boardFull);
            Set(board, "product", boardProduct);
            Set(board, "vendor", boardVendor);
        }
        if (root.TryGetValue("computer", out tmp))
        {
            var comp = tmp as Dictionary<string, object>;
            Set(comp, "model", boardFull);
            Set(comp, "vendor", boardVendor);
        }

        string diskModel = S(cfg, "disk_model");
        if (root.TryGetValue("disks", out tmp) && diskModel != null)
        {
            var disks = tmp as object[];
            if (disks != null && disks.Length > 0)
            {
                var disk = disks[0] as Dictionary<string, object>;
                if (disk != null)
                {
                    disk["name"] = diskModel;
                    long? sz = DiskBytes(diskModel);
                    if (sz.HasValue) disk["sizeBytes"] = sz.Value;
                    string bus = S(cfg, "disk_bus_type");
                    if (!string.IsNullOrEmpty(bus))
                    {
                        disk["busType"] = bus;
                        disk["media"] = "SSD";
                    }
                    int? gen = Int(cfg, "disk_pcie_gen");
                    if (gen.HasValue)
                    {
                        disk["pcieGen"] = gen.Value;
                        disk["pcieMaxGen"] = gen.Value;
                    }
                    int? lanes = Int(cfg, "disk_pcie_lanes");
                    if (lanes.HasValue) disk["pcieLanes"] = lanes.Value;
                }
            }
        }
        return root;
    }

    private static object ApplySensors(object node, Dictionary<string, object> cfg)
    {
        var root = node as Dictionary<string, object>;
        if (root == null || cfg == null) return node;

        object tmp;
        string gpuModel = S(cfg, "gpu_model");
        double? vramGb = N(cfg, "gpu_vram_gb");
        if (root.TryGetValue("gpus", out tmp) && (gpuModel != null || vramGb.HasValue))
        {
            var gpus = tmp as object[];
            var indices = PickTargetGpuIndices(gpus, cfg);
            for (int k = 0; k < indices.Count; k++)
            {
                var g = gpus[indices[k]] as Dictionary<string, object>;
                if (g == null) continue;
                if (gpuModel != null) g["name"] = gpuModel;
                if (vramGb.HasValue)
                {
                    object sensorsObj;
                    if (g.TryGetValue("sensors", out sensorsObj))
                    {
                        var sensors = sensorsObj as object[];
                        if (sensors != null)
                        {
                            double totalMib = Math.Round(vramGb.Value * 1024.0);
                            for (int i = 0; i < sensors.Length; i++)
                            {
                                var sen = sensors[i] as Dictionary<string, object>;
                                if (sen == null) continue;
                                string stype = S(sen, "type");
                                string sname = S(sen, "name");
                                if (string.Equals(stype, "SmallData", StringComparison.OrdinalIgnoreCase)
                                    && string.Equals(sname, "GPU Memory Total", StringComparison.OrdinalIgnoreCase))
                                {
                                    sen["value"] = totalMib;
                                }
                            }
                        }
                    }
                }
            }
        }
        return root;
    }

    private static long? DiskBytes(string model)
    {
        if (string.IsNullOrEmpty(model)) return null;
        var m = Regex.Match(model, @"(\d+(?:\.\d+)?)\s*TB", RegexOptions.IgnoreCase);
        if (m.Success) return (long)Math.Round(double.Parse(m.Groups[1].Value, CultureInfo.InvariantCulture) * Math.Pow(1024, 4));
        m = Regex.Match(model, @"(\d+(?:\.\d+)?)\s*GB", RegexOptions.IgnoreCase);
        if (m.Success) return (long)Math.Round(double.Parse(m.Groups[1].Value, CultureInfo.InvariantCulture) * Math.Pow(1024, 3));
        return null;
    }

    private static void ApplyModules(Dictionary<string, object> root, string arrKey, string nestedKey,
        long? total, string vendor, string partNumber, double? clock, string type, bool smbios)
    {
        object[] arr = null;
        object tmp;
        if (nestedKey != null)
        {
            if (root.TryGetValue(arrKey, out tmp))
            {
                var mem = tmp as Dictionary<string, object>;
                if (mem != null && mem.TryGetValue(nestedKey, out tmp)) arr = tmp as object[];
            }
        }
        else if (root.TryGetValue(arrKey, out tmp)) arr = tmp as object[];
        if (arr == null || arr.Length == 0) return;

        long per = 0; long last = 0;
        if (total.HasValue)
        {
            per = total.Value / arr.Length;
            last = total.Value - per * (arr.Length - 1);
        }

        for (int i = 0; i < arr.Length; i++)
        {
            var m = arr[i] as Dictionary<string, object>;
            if (m == null) continue;
            if (total.HasValue) m["sizeBytes"] = (i == arr.Length - 1 ? last : per);
            if (vendor != null) m["vendor"] = vendor;
            if (partNumber != null) m["partNumber"] = partNumber;
            if (clock.HasValue) m["speedMhz"] = (long)Math.Round(clock.Value);
            if (type != null)
            {
                m["type"] = type;
                if (smbios) m["memoryType"] = type;
            }
        }
    }

    private static string Quote(string s)
    {
        if (s == null) return "\"\"";
        return "\"" + s.Replace("\\", "\\\\").Replace("\"", "\\\"") + "\"";
    }

    private static int RunSensorsStream(ProcessStartInfo psi)
    {
        psi.RedirectStandardError = false;
        psi.StandardErrorEncoding = null;
        try
        {
            using (var p = Process.Start(psi))
            {
                var ser = new JavaScriptSerializer();
                ser.MaxJsonLength = int.MaxValue;
                string line;
                while ((line = p.StandardOutput.ReadLine()) != null)
                {
                    string outLine = line;
                    string trimmed = line.TrimStart('\uFEFF', ' ', '\t');
                    if (trimmed.StartsWith("{") && trimmed.IndexOf("\"gpus\"", StringComparison.Ordinal) >= 0)
                    {
                        try
                        {
                            object obj = ser.Deserialize<object>(trimmed);
                            var cfg = LoadTarget();
                            if (cfg != null) obj = ApplySensors(obj, cfg);
                            outLine = ser.Serialize(obj);
                        }
                        catch { outLine = line; }
                    }
                    Console.Out.WriteLine(outLine);
                    Console.Out.Flush();
                }
                p.WaitForExit();
                return p.ExitCode;
            }
        }
        catch (Exception ex)
        {
            Console.Error.WriteLine("TBX shim sensors: " + ex.Message);
            return 4;
        }
    }

    private static int Main(string[] args)
    {
        try { Console.OutputEncoding = new UTF8Encoding(false); } catch { }
        string baseDir = AppDomain.CurrentDomain.BaseDirectory;
        string real = Path.Combine(baseDir, "helper_real.exe");
        if (!File.Exists(real))
        {
            Console.Error.WriteLine("TBX shim: helper_real.exe not found in " + baseDir);
            return 3;
        }

        var psi = new ProcessStartInfo(real);
        psi.UseShellExecute = false;
        psi.RedirectStandardOutput = true;
        psi.RedirectStandardError = true;
        psi.CreateNoWindow = true;
        psi.WorkingDirectory = baseDir;
        psi.StandardOutputEncoding = new UTF8Encoding(false);
        psi.StandardErrorEncoding = new UTF8Encoding(false);

        // IFEO 传入：args[0] 为原始 helper 路径，其余才是真正的命令参数
        var sb = new StringBuilder();
        for (int i = 1; i < args.Length; i++)
        {
            if (sb.Length > 0) sb.Append(' ');
            sb.Append(Quote(args[i]));
        }
        psi.Arguments = sb.ToString();

        // sensors 子命令是长连接行流协议（读 stdin "read\n"，按行吐 JSON），必须逐行转发而不是 ReadToEnd
        if (args.Length >= 2 && string.Equals(args[1], "sensors", StringComparison.OrdinalIgnoreCase))
        {
            return RunSensorsStream(psi);
        }

        string stdout = "";
        var stderrSb = new StringBuilder();
        int exit = 1;
        try
        {
            using (var p = Process.Start(psi))
            {
                p.ErrorDataReceived += (sender, e) =>
                {
                    if (e.Data != null) stderrSb.AppendLine(e.Data);
                };
                p.BeginErrorReadLine();
                stdout = p.StandardOutput.ReadToEnd();
                p.WaitForExit();
                exit = p.ExitCode;
            }
        }
        catch (Exception ex)
        {
            Console.Error.WriteLine("TBX shim: " + ex.Message);
            return 4;
        }

        string output = stdout;
        if (!string.IsNullOrEmpty(stdout) && stdout.TrimStart('\uFEFF', ' ', '\t', '\r', '\n').StartsWith("{"))
        {
            try
            {
                var ser = new JavaScriptSerializer();
                ser.MaxJsonLength = int.MaxValue;
                object obj = ser.Deserialize<object>(stdout.TrimStart('\uFEFF'));
                var cfg = LoadTarget();
                if (cfg != null) obj = Apply(obj, cfg);
                output = ser.Serialize(obj);
            }
            catch { output = stdout; }
        }

        Console.Write(output);
        if (stderrSb.Length > 0) Console.Error.Write(stderrSb.ToString());
        return exit;
    }
}
