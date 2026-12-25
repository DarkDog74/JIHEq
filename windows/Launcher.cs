using System;
using System.Diagnostics;
using System.IO;
using System.IO.Compression;
using System.Reflection;
using System.Threading;
using System.Collections.Generic;
using System.Text;
using System.Windows.Forms;

[assembly: AssemblyTitle("JIHE 定级备案工作台")]
[assembly: AssemblyVersion("2026.12.16.1")]

class Launcher {
    [STAThread]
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

    static readonly string ExeDir = AppDomain.CurrentDomain.BaseDirectory;
    static readonly string IniPath = Path.Combine(ExeDir, "config.ini");

    static Dictionary<string,string> LoadSettings() {
        var settings = new Dictionary<string,string>(StringComparer.OrdinalIgnoreCase);
        if (!File.Exists(IniPath)) return settings;
        bool system = false;
        foreach (string raw in File.ReadAllLines(IniPath, new UTF8Encoding(false,true))) {
            string line = raw.Trim();
            if (line.StartsWith("[")) {
                system = line.Equals("[system]",StringComparison.OrdinalIgnoreCase);
                continue;
            }
            if (!system || line.Length == 0 || line.StartsWith(";") || line.StartsWith("#")) continue;
            int split = line.IndexOf('=');
            if (split <= 0) throw new FormatException("请检查 config.ini 格式：" + line);
            settings[line.Substring(0,split).Trim()] = line.Substring(split+1).Trim().Trim('"');
        }
        return settings;
    }

    static void Remember(string root, int port, bool browser) {
        var lines = new List<string>();
        if (File.Exists(IniPath)) lines.AddRange(File.ReadAllLines(IniPath));
        bool system = false;
        int section = -1;
        for (int i=0; i<lines.Count; i++) {
            string line = lines[i].Trim();
            if (line.StartsWith("[")) {
                system = line.Equals("[system]",StringComparison.OrdinalIgnoreCase);
                if (system) section = i;
            } else if (system && line.Split('=')[0].Trim().Equals("work_dir",StringComparison.OrdinalIgnoreCase)) {
                lines.RemoveAt(i--);
            }
        }
        if (section < 0) {
            section = lines.Count;
            lines.Add("[system]");
            lines.Add("port=" + port);
            lines.Add("auto_open_browser=" + (browser ? "true" : "false"));
        }
        lines.Insert(section+1, "work_dir=" + root);
        string temp = IniPath + "." + Guid.NewGuid().ToString("N") + ".tmp";
        try {
            File.WriteAllLines(temp, lines, new UTF8Encoding(true));
            if (File.Exists(IniPath)) File.Replace(temp, IniPath, null);
            else File.Move(temp, IniPath);
        } finally { if (File.Exists(temp)) File.Delete(temp); }
    }

    static int Start(string[] args) {
        var settings = LoadSettings();
        string configured, value;
        settings.TryGetValue("work_dir", out configured);
        int port = 8770;
        bool browser = true;
        string envPort = Environment.GetEnvironmentVariable("JIHE_PORT");
        if (!String.IsNullOrEmpty(envPort)) settings["port"] = envPort;
        if (settings.TryGetValue("port", out value) &&
            (!Int32.TryParse(value, out port) || port < 1 || port > 65535))
            throw new FormatException("端口应为 1 到 65535 的整数。");
        if (settings.TryGetValue("auto_open_browser", out value) && !Boolean.TryParse(value,out browser))
            throw new FormatException("auto_open_browser 请填写 true 或 false。");

        string root = configured;
        bool pick = false;
        for (int i=0; i<args.Length; i++) {
            if (args[i]=="--work-dir") {
                if (++i>=args.Length || String.IsNullOrWhiteSpace(args[i]) || args[i].StartsWith("--"))
                    throw new ArgumentException("--work-dir 后请填写工作目录。");
                root=args[i];
            } else if (args[i]=="--choose-dir") pick=true;
            else if (args[i]=="--test-instance")
                root=Path.Combine(Path.GetTempPath(), "JIHE-test-" + Guid.NewGuid().ToString("N").Substring(0,8));
            else if (args[i]!="--no-browser") throw new ArgumentException("未知参数 " + args[i]);
        }
        bool remember = pick || String.IsNullOrWhiteSpace(root);
        if (remember) {
            Application.EnableVisualStyles();
            string old = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData),"JIHEq");
            using (var dialog = new FolderBrowserDialog()) {
                dialog.Description = "选择稽核工作目录，用于保存程序、账号、上传材料及报告。请选可写的本机专用目录。"
                    + (Directory.Exists(Path.Combine(old,"data")) ? "\n沿用旧数据请选择：" + old : "");
                dialog.SelectedPath = Directory.Exists(old) ? old : ExeDir;
                dialog.ShowNewFolderButton = true;
                if (dialog.ShowDialog()!=DialogResult.OK) return 0;
                root = dialog.SelectedPath;
            }
        }
        root = Path.GetFullPath(Path.Combine(ExeDir, Environment.ExpandEnvironmentVariables(root)));
        if (root.StartsWith(@"\\") || root == Path.GetPathRoot(root))
            throw new ArgumentException("请指定本机的专用子目录。");
        Directory.CreateDirectory(root);
        Directory.CreateDirectory(Path.Combine(root,"logs"));
        if (remember) {
            try { Remember(root,port,browser); }
            catch (Exception e) {
                Console.WriteLine("未能保存 config.ini，本次仍使用所选目录：" + e.Message);
            }
        }
        Console.WriteLine("工作目录：" + root);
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
        start.EnvironmentVariables["JIHE_PORT"] = port.ToString();
        start.EnvironmentVariables["TEMP"] = start.EnvironmentVariables["TMP"] =
            Directory.CreateDirectory(Path.Combine(root, "temp")).FullName;
        start.EnvironmentVariables["PYTHONNOUSERSITE"] = "1";
        start.EnvironmentVariables["PYTHONUTF8"] = "1";
        start.EnvironmentVariables.Remove("PYTHONHOME");
        start.EnvironmentVariables.Remove("PYTHONPATH");
        if (!browser || Array.IndexOf(args,"--no-browser") >= 0) start.Arguments += " --no-browser";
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
