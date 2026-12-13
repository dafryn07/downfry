import os
import struct
import sys
import subprocess
from pathlib import Path


def build_launcher():
    project_dir = Path(__file__).resolve().parent
    icon_path = project_dir / "packaging" / "app_icon.ico"
    output_exe = project_dir / "Downfry.exe"
    cs_file = project_dir / "Launcher.cs"

    py_base_prefix = str(Path(sys.base_prefix).resolve()).replace("\\", "\\\\")
    py_dll_name = f"python{sys.version_info.major}{sys.version_info.minor}.dll"
    platform_flag = "x64" if (struct.calcsize("P") * 8 == 64) else "x86"

    cs_code = f"""using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.Reflection;
using System.Runtime.InteropServices;

[assembly: AssemblyTitle("Downfry")]
[assembly: AssemblyDescription("Downfry - YouTube Media Downloader")]
[assembly: AssemblyProduct("Downfry")]
[assembly: AssemblyCompany("Downfry")]
[assembly: AssemblyVersion("1.2.0.0")]
[assembly: AssemblyFileVersion("1.2.0.0")]

namespace DownfryLauncher
{{
    class Program
    {{
        private const string DefaultPythonHome = "{py_base_prefix}";
        private const string DefaultPythonDll = "{py_dll_name}";

        [DllImport("kernel32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
        private static extern IntPtr LoadLibrary(string lpFileName);

        [DllImport("kernel32.dll", CharSet = CharSet.Ansi, SetLastError = true)]
        private static extern IntPtr GetProcAddress(IntPtr hModule, string procName);

        [DllImport("kernel32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
        private static extern bool SetDllDirectory(string lpPathName);

        [UnmanagedFunctionPointer(CallingConvention.Cdecl)]
        private delegate int PyMainDelegate(int argc, IntPtr argv);

        private static string FindPythonDllInDir(string dir)
        {{
            if (string.IsNullOrEmpty(dir) || !Directory.Exists(dir)) return null;
            string preferred = Path.Combine(dir, DefaultPythonDll);
            if (File.Exists(preferred)) return preferred;
            try
            {{
                string[] matches = Directory.GetFiles(dir, "python3*.dll");
                foreach (string m in matches)
                {{
                    string name = Path.GetFileName(m).ToLowerInvariant();
                    if (name != "python3.dll") return m;
                }}
            }}
            catch {{ }}
            return null;
        }}

        private static string ReadVenvHome(string venvDir)
        {{
            string cfg = Path.Combine(venvDir, "pyvenv.cfg");
            if (!File.Exists(cfg)) return null;
            try
            {{
                foreach (string line in File.ReadAllLines(cfg))
                {{
                    int eq = line.IndexOf('=');
                    if (eq > 0 && line.Substring(0, eq).Trim().Equals("home", StringComparison.OrdinalIgnoreCase))
                    {{
                        return line.Substring(eq + 1).Trim();
                    }}
                }}
            }}
            catch {{ }}
            return null;
        }}

        private static bool ResolvePython(string appDir, out string pythonExe, out string pythonDll)
        {{
            pythonExe = null;
            pythonDll = null;

            string[] venvNames = new[] {{ ".venv", "venv" }};
            foreach (string v in venvNames)
            {{
                string venvDir = Path.Combine(appDir, v);
                string candExe = Path.Combine(venvDir, "Scripts", "python.exe");
                if (File.Exists(candExe))
                {{
                    pythonExe = candExe;
                    string homeDir = ReadVenvHome(venvDir);
                    pythonDll = FindPythonDllInDir(homeDir) ?? FindPythonDllInDir(Path.Combine(venvDir, "Scripts"));
                    if (pythonDll != null) return true;
                }}
            }}

            string defaultExe = Path.Combine(DefaultPythonHome, "python.exe");
            string defaultDll = FindPythonDllInDir(DefaultPythonHome);
            if (File.Exists(defaultExe) && defaultDll != null)
            {{
                pythonExe = defaultExe;
                pythonDll = defaultDll;
                return true;
            }}

            string pathEnv = Environment.GetEnvironmentVariable("PATH") ?? "";
            foreach (string rawDir in pathEnv.Split(';'))
            {{
                string dir = rawDir.Trim().Trim('"');
                if (string.IsNullOrEmpty(dir)) continue;
                string candExe = Path.Combine(dir, "python.exe");
                string candDll = FindPythonDllInDir(dir);
                if (File.Exists(candExe) && candDll != null)
                {{
                    pythonExe = candExe;
                    pythonDll = candDll;
                    return true;
                }}
            }}

            return false;
        }}

        private static int RunEmbeddedPython(string pythonExe, string pythonDll, string runScript, string[] userArgs)
        {{
            string dllDir = Path.GetDirectoryName(pythonDll);
            if (!string.IsNullOrEmpty(dllDir))
            {{
                SetDllDirectory(dllDir);
                string curPath = Environment.GetEnvironmentVariable("PATH") ?? "";
                Environment.SetEnvironmentVariable("PATH", dllDir + ";" + Path.Combine(dllDir, "Scripts") + ";" + curPath);
            }}

            IntPtr hPython = LoadLibrary(pythonDll);
            if (hPython == IntPtr.Zero) return -1;

            IntPtr pPyMain = GetProcAddress(hPython, "Py_Main");
            if (pPyMain == IntPtr.Zero) return -1;

            PyMainDelegate pyMain = (PyMainDelegate)Marshal.GetDelegateForFunctionPointer(pPyMain, typeof(PyMainDelegate));

            List<string> argList = new List<string>();
            argList.Add(pythonExe);
            argList.Add(runScript);
            if (userArgs != null) argList.AddRange(userArgs);

            int argc = argList.Count;
            IntPtr[] strPtrs = new IntPtr[argc];
            IntPtr argvPtr = Marshal.AllocHGlobal(IntPtr.Size * argc);
            try
            {{
                for (int i = 0; i < argc; i++)
                {{
                    strPtrs[i] = Marshal.StringToHGlobalUni(argList[i]);
                    Marshal.WriteIntPtr(argvPtr, i * IntPtr.Size, strPtrs[i]);
                }}
                return pyMain(argc, argvPtr);
            }}
            finally
            {{
                for (int i = 0; i < argc; i++)
                {{
                    if (strPtrs[i] != IntPtr.Zero) Marshal.FreeHGlobal(strPtrs[i]);
                }}
                Marshal.FreeHGlobal(argvPtr);
            }}
        }}

        private static void LaunchFallbackProcess(string appDir, string runScript)
        {{
            string pythonw = "pythonw.exe";
            string venvPythonw = Path.Combine(appDir, ".venv", "Scripts", "pythonw.exe");
            if (File.Exists(venvPythonw)) pythonw = venvPythonw;
            else
            {{
                string venv2 = Path.Combine(appDir, "venv", "Scripts", "pythonw.exe");
                if (File.Exists(venv2)) pythonw = venv2;
            }}

            ProcessStartInfo psi = new ProcessStartInfo();
            psi.FileName = pythonw;
            psi.Arguments = "\\"" + runScript + "\\"";
            psi.WorkingDirectory = appDir;
            psi.UseShellExecute = false;
            psi.CreateNoWindow = true;

            try
            {{
                Process.Start(psi);
            }}
            catch
            {{
                psi.FileName = "python.exe";
                try
                {{
                    Process.Start(psi);
                }}
                catch (Exception ex)
                {{
                    System.Windows.Forms.MessageBox.Show(
                        "No se pudo iniciar Python para ejecutar Downfry:\\n" + ex.Message,
                        "Downfry Launcher Error",
                        System.Windows.Forms.MessageBoxButtons.OK,
                        System.Windows.Forms.MessageBoxIcon.Error
                    );
                }}
            }}
        }}

        [STAThread]
        static int Main(string[] args)
        {{
            string appDir = AppDomain.CurrentDomain.BaseDirectory;
            string runScript = Path.Combine(appDir, "run.py");
            Environment.CurrentDirectory = appDir;

            string pythonExe, pythonDll;
            if (ResolvePython(appDir, out pythonExe, out pythonDll))
            {{
                int rc = RunEmbeddedPython(pythonExe, pythonDll, runScript, args);
                if (rc != -1) return rc;
            }}

            LaunchFallbackProcess(appDir, runScript);
            return 0;
        }}
    }}
}}
"""
    cs_file.write_text(cs_code, encoding="utf-8")

    # Localizar csc.exe
    csc_candidates = [
        r"C:\Windows\Microsoft.NET\Framework64\v4.0.30319\csc.exe",
        r"C:\Windows\Microsoft.NET\Framework\v4.0.30319\csc.exe",
    ]
    csc_exe = None
    for cand in csc_candidates:
        if os.path.exists(cand):
            csc_exe = cand
            break

    if not csc_exe:
        print("[ERROR] No se encontró csc.exe de .NET Framework.")
        return False

    cmd = [
        csc_exe,
        "/target:winexe",
        f"/platform:{platform_flag}",
        f"/out:{output_exe}",
        "/r:System.Windows.Forms.dll",
    ]
    if icon_path.exists():
        cmd.append(f"/win32icon:{icon_path}")
    cmd.append(str(cs_file))

    print(f"Compilando {output_exe.name}...")
    res = subprocess.run(cmd, capture_output=True, text=True)
    if res.returncode != 0:
        print(f"[ERROR] Error al compilar: {res.stderr or res.stdout}")
        return False

    if cs_file.exists():
        try:
            cs_file.unlink()
        except Exception:
            pass

    print(f"¡Lanzador creado con éxito en: {output_exe}!")

    # Crear acceso directo en el Menú Inicio de Windows
    start_menu_programs = Path(os.getenv("APPDATA")) / "Microsoft" / "Windows" / "Start Menu" / "Programs"
    if start_menu_programs.exists():
        shortcut_path = start_menu_programs / "Downfry.lnk"
        ps_cmd = f"""
        $ws = New-Object -ComObject WScript.Shell
        $s = $ws.CreateShortcut('{str(shortcut_path)}')
        $s.TargetPath = '{str(output_exe)}'
        $s.WorkingDirectory = '{str(project_dir)}'
        $s.IconLocation = '{str(icon_path if icon_path.exists() else output_exe)}'
        $s.Description = 'Downfry - Descargador de YouTube y YouTube Music'
        $s.Save()
        """
        try:
            subprocess.run(["powershell", "-NoProfile", "-Command", ps_cmd], check=True)
            print(f"¡Acceso directo creado en el Menú Inicio: {shortcut_path}!")
        except Exception as e:
            print(f"[Aviso] No se pudo crear el acceso directo en el Menú Inicio: {e}")

    return True

if __name__ == "__main__":
    success = build_launcher()
    sys.exit(0 if success else 1)
