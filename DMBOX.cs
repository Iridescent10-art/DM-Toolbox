using System;
using System.IO;
using System.Diagnostics;
using System.Windows.Forms;
using System.Reflection;
using System.Runtime.InteropServices;

[assembly: AssemblyTitle("DM-Toolbox")]
[assembly: AssemblyDescription("DM工具箱 - 一站式全能硬件深度定制与游戏优化综合工具箱")]
[assembly: AssemblyConfiguration("")]
[assembly: AssemblyCompany("DM Studio")]
[assembly: AssemblyProduct("DM-Toolbox")]
[assembly: AssemblyCopyright("Copyright (C) 2026 DM Studio. All rights reserved.")]
[assembly: AssemblyTrademark("DM-Toolbox")]
[assembly: AssemblyCulture("")]
[assembly: ComVisible(false)]
[assembly: AssemblyVersion("4.2.0.0")]
[assembly: AssemblyFileVersion("4.2.0.0")]

namespace DMBOX
{
    static class Program
    {
        private const uint EVENT_MODIFY_STATE = 0x0002;
        private const uint ASFW_ANY = 0xFFFFFFFF;
        private const string WAKE_EVENT_NAME = @"Local\DMToolbox_SingleInstance_WakeEvent";

        [DllImport("kernel32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
        private static extern IntPtr OpenEventW(uint dwDesiredAccess, bool bInheritHandle, string lpName);

        [DllImport("kernel32.dll", SetLastError = true)]
        private static extern bool SetEvent(IntPtr hEvent);

        [DllImport("kernel32.dll", SetLastError = true)]
        private static extern bool CloseHandle(IntPtr hObject);

        [DllImport("user32.dll")]
        private static extern bool AllowSetForegroundWindow(uint dwProcessId);

        private static bool TryWakeExistingInstance()
        {
            try
            {
                AllowSetForegroundWindow(ASFW_ANY);
                IntPtr hEvent = OpenEventW(EVENT_MODIFY_STATE, false, WAKE_EVENT_NAME);
                if (hEvent != IntPtr.Zero)
                {
                    try
                    {
                        SetEvent(hEvent);
                    }
                    finally
                    {
                        CloseHandle(hEvent);
                    }
                    return true;
                }
            }
            catch
            {
            }
            return false;
        }

        [STAThread]
        static void Main(string[] args)
        {
            try
            {
                if (TryWakeExistingInstance())
                {
                    return;
                }

                string baseDir = AppDomain.CurrentDomain.BaseDirectory;
                string runtimePyw = Path.Combine(baseDir, "runtime", "pythonw.exe");
                string pyExe = File.Exists(runtimePyw) ? runtimePyw : "pythonw.exe";
                string scriptPath = Path.Combine(baseDir, "launcher", "main.py");

                if (!File.Exists(scriptPath))
                {
                    MessageBox.Show("未在程序目录下找到主启动文件:\n" + scriptPath, "DM工具箱 - 启动失败", MessageBoxButtons.OK, MessageBoxIcon.Error);
                    return;
                }

                ProcessStartInfo psi = new ProcessStartInfo();
                psi.FileName = pyExe;
                psi.Arguments = "-B \"" + scriptPath + "\"";
                psi.WorkingDirectory = baseDir;
                psi.UseShellExecute = false;
                psi.CreateNoWindow = true;
                psi.WindowStyle = ProcessWindowStyle.Normal;
                psi.EnvironmentVariables.Remove("PYTHONPATH");
                psi.EnvironmentVariables.Remove("PYTHONHOME");

                Process.Start(psi);
            }
            catch (Exception ex)
            {
                MessageBox.Show("启动 DM工具箱 出现异常:\n" + ex.Message, "DM工具箱", MessageBoxButtons.OK, MessageBoxIcon.Error);
            }
        }
    }
}
