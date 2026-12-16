using System;
using System.Diagnostics;
using System.IO;
using System.IO.Compression;
using System.Reflection;
using System.Threading;

[assembly: AssemblyTitle("JIHE 定级备案工作台")]
[assembly: AssemblyVersion("2026.12.16.0")]

class Launcher {
    static int Main(string[] args) {
        Console.Title = "JIHE 定级备案工作台";
        try {
            using (var mutex = new Mutex(false, @"Local\JIHEqDesktop")) {
                bool acquired;
                try { acquired = mutex.WaitOne(0); }
                catch (AbandonedMutexException) { acquired = true; }
                if (!acquired) {
                    Console.WriteLine("工作台已启动，请查看原窗口。");
                    Thread.Sleep(2000);
                    return 0;
                }
                return Start(args);
            }
        } catch (Exception ex) {
            Console.Error.WriteLine("启动失败：" + ex.Message);
            if (!Console.IsInputRedirected) Console.ReadLine();
            return 1;
        }
    }

    static int Start(string[] args) {
        string root = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), "JIHEq");
        if (Array.IndexOf(args, "--test-instance") >= 0) {
            root = Path.Combine(Path.GetTempPath(), "JIHE-test-" + Guid.NewGuid().ToString("N").Substring(0,8));
            Console.WriteLine("TEST_ROOT=" + root);
        }
        string version = Path.Combine(root, "app-__BUILD__");
        if (!Directory.Exists(version)) {
            Console.WriteLine("正在首次展开运行环境，请稍候…");
            string temp = Path.Combine(root, "tmp-" + Guid.NewGuid().ToString("N").Substring(0,8));
            Directory.CreateDirectory(temp);
            using (var stream = Assembly.GetExecutingAssembly().GetManifestResourceStream("runtime.zip"))
            using (var zip = new ZipArchive(stream, ZipArchiveMode.Read)) {
                zip.ExtractToDirectory(temp);
            }
            Directory.Move(temp,version);
        }
        var start = new ProcessStartInfo(Path.Combine(version, "runtime", "python.exe"), "-E -s -X utf8 desktop.py");
        start.WorkingDirectory = version;
        start.UseShellExecute = false;
        start.EnvironmentVariables["JIHE_HOME"] = root;
        start.EnvironmentVariables["PYTHONNOUSERSITE"] = "1";
        start.EnvironmentVariables["PYTHONUTF8"] = "1";
        start.EnvironmentVariables.Remove("PYTHONHOME");
        start.EnvironmentVariables.Remove("PYTHONPATH");
        if (Array.IndexOf(args,"--no-browser") >= 0) start.Arguments += " --no-browser";
        Console.CancelKeyPress += delegate(object sender, ConsoleCancelEventArgs ev) { ev.Cancel = true; };
        using (var child = Process.Start(start)) {
            child.WaitForExit();
            if (child.ExitCode != 0 && !Console.IsInputRedirected) {
                Console.WriteLine("工作台未正常退出，按回车关闭。");
                Console.ReadLine();
            }
            return child.ExitCode;
        }
    }
}
