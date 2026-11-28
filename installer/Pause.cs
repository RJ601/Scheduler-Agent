using System;
using System.Diagnostics;
using System.IO;
using System.IO.Compression;
using System.Net;
using System.Threading;
using System.Drawing;
using System.Windows.Forms;

static class Pause
{
    static readonly string Data = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), "Pause");
    static readonly string App = Path.Combine(Data, "app");
    const string Url = "http://127.0.0.1:17865/";

    [STAThread]
    static void Main()
    {
        try {
#if SETUP
            Install();
#else
            Launch();
#endif
        }
        catch (Exception error) {
            MessageBox.Show(error.Message, "Pause", MessageBoxButtons.OK, MessageBoxIcon.Error);
        }
    }

    static bool Running()
    {
        try {
            var request = (HttpWebRequest)WebRequest.Create(Url + "pause-health");
            request.Proxy = null;
            request.Timeout = 500;
            using (var response = request.GetResponse())
            using (var reader = new StreamReader(response.GetResponseStream()))
                return reader.ReadToEnd() == "Pause local app";
        }
        catch (WebException) { return false; }
    }

    static string FindEdge()
    {
        foreach (var folder in new[] {
            Environment.GetFolderPath(Environment.SpecialFolder.ProgramFilesX86),
            Environment.GetFolderPath(Environment.SpecialFolder.ProgramFiles),
            Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData)
        }) {
            string edge = Path.Combine(folder, "Microsoft", "Edge", "Application", "msedge.exe");
            if (File.Exists(edge)) return edge;
        }
        throw new InvalidOperationException("Microsoft Edge is required to open the Pause desktop window.");
    }

    static void OpenWindow()
    {
        var settings = new ProcessStartInfo(FindEdge(), "--app=" + Url +
            " --user-data-dir=\"" + Path.Combine(Data, "WindowProfile") + "\" --no-first-run --disable-sync");
        settings.UseShellExecute = false;
        Process.Start(settings);
    }

    static void CreateShortcut(object shell, Environment.SpecialFolder folder, string launcher)
    {
        var shortcut = shell.GetType().InvokeMember("CreateShortcut", System.Reflection.BindingFlags.InvokeMethod,
            null, shell, new object[] { Path.Combine(Environment.GetFolderPath(folder), "Pause.lnk") });
        shortcut.GetType().InvokeMember("TargetPath", System.Reflection.BindingFlags.SetProperty, null, shortcut, new object[] { launcher });
        shortcut.GetType().InvokeMember("IconLocation", System.Reflection.BindingFlags.SetProperty, null, shortcut, new object[] { launcher + ",0" });
        shortcut.GetType().InvokeMember("Save", System.Reflection.BindingFlags.InvokeMethod, null, shortcut, null);
    }

    static void Install()
    {
        if (!Environment.Is64BitOperatingSystem)
            throw new InvalidOperationException("Pause requires 64-bit Windows.");
        if (Running())
            throw new InvalidOperationException("Exit Pause using its system tray icon, then run setup again.");
        if (MessageBox.Show("Install Pause for this Windows account?", "Pause Setup",
            MessageBoxButtons.OKCancel, MessageBoxIcon.Information) != DialogResult.OK) return;

        Directory.CreateDirectory(App);
        using (var exe = File.OpenRead(Application.ExecutablePath))
        using (var payload = new MemoryStream()) {
            exe.Seek(-8, SeekOrigin.End);
            long length = new BinaryReader(exe).ReadInt64();
            if (length <= 0 || length > exe.Length - 8) throw new InvalidDataException("Invalid installer payload.");
            exe.Seek(-8 - length, SeekOrigin.End);
            var buffer = new byte[65536];
            while (length > 0) {
                int count = exe.Read(buffer, 0, (int)Math.Min(length, buffer.Length));
                if (count == 0) throw new EndOfStreamException();
                payload.Write(buffer, 0, count);
                length -= count;
            }
            payload.Position = 0;
            using (var archive = new ZipArchive(payload, ZipArchiveMode.Read))
            foreach (var entry in archive.Entries) {
                string target = Path.GetFullPath(Path.Combine(App, entry.FullName));
                if (!target.StartsWith(App + Path.DirectorySeparatorChar, StringComparison.OrdinalIgnoreCase))
                    throw new InvalidDataException("Invalid installer file path.");
                Directory.CreateDirectory(Path.GetDirectoryName(target));
                entry.ExtractToFile(target, true);
            }
        }

        string config = Path.Combine(Data, ".env");
        if (!File.Exists(config)) File.WriteAllText(config, "GEMINI_API_KEY=\r\n");
        var shell = Activator.CreateInstance(Type.GetTypeFromProgID("WScript.Shell"));
        string launcher = Path.Combine(App, "Pause.exe");
        CreateShortcut(shell, Environment.SpecialFolder.Programs, launcher);
        CreateShortcut(shell, Environment.SpecialFolder.DesktopDirectory, launcher);
        Process.Start(launcher);
    }

    static void Launch()
    {
        FindEdge();
        using (var mutex = new Mutex(false, @"Local\Pause.LocalApp." + Environment.UserName)) {
            try {
                if (!mutex.WaitOne(0)) {
                    if (Running()) OpenWindow();
                    return;
                }
            }
            catch (AbandonedMutexException) { }

            string root = AppDomain.CurrentDomain.BaseDirectory;
            var settings = new ProcessStartInfo(Path.Combine(root, "runtime", "node.exe"), "server.js");
            settings.WorkingDirectory = Path.Combine(root, "backend");
            settings.UseShellExecute = false;
            settings.CreateNoWindow = true;
            settings.EnvironmentVariables["PORT"] = "17865";
            settings.EnvironmentVariables["PAUSE_LOCAL_APP"] = "1";
            settings.EnvironmentVariables["PAUSE_DB_PATH"] = Path.Combine(Data, "pause.db");
            settings.EnvironmentVariables["PAUSE_ACCOUNTS_DIR"] = Path.Combine(Data, "accounts");
            settings.EnvironmentVariables["PAUSE_ENV_FILE"] = Path.Combine(Data, ".env");
            settings.EnvironmentVariables["PAUSE_GOOGLE_CREDENTIALS"] = Path.Combine(Data, "credentials.json");
            settings.EnvironmentVariables["PAUSE_PYTHON"] = Path.Combine(root, "runtime", "python", "python.exe");
            settings.EnvironmentVariables["PYTHONHOME"] = Path.Combine(root, "runtime", "python");
            settings.EnvironmentVariables["PYTHONNOUSERSITE"] = "1";
            settings.EnvironmentVariables.Remove("PYTHONPATH");
            settings.EnvironmentVariables.Remove("NODE_OPTIONS");

            using (var server = Process.Start(settings))
            try {
                for (int i = 0; i < 80 && !server.HasExited; i++) {
                    if (Running()) break;
                    Thread.Sleep(125);
                }
                if (server.HasExited || !Running())
                    throw new InvalidOperationException("Pause could not start. Check whether port 17865 is already in use.");
                OpenWindow();
                using (var icon = Icon.ExtractAssociatedIcon(Application.ExecutablePath))
                using (var tray = new NotifyIcon())
                using (var menu = new ContextMenuStrip())
                using (var timer = new System.Windows.Forms.Timer()) {
                    tray.Icon = icon;
                    tray.Text = "Pause";
                    tray.ContextMenuStrip = menu;
                    tray.Visible = true;
                    tray.DoubleClick += (sender, args) => OpenWindow();
                    menu.Items.Add("Open Pause", null, (sender, args) => OpenWindow());
                    menu.Items.Add("Open settings folder", null, (sender, args) => Process.Start(Data));
                    menu.Items.Add("Exit Pause", null, (sender, args) => Application.ExitThread());
                    timer.Interval = 1000;
                    timer.Tick += (sender, args) => { if (server.HasExited) Application.ExitThread(); };
                    timer.Start();
                    Application.Run();
                }
            }
            finally {
                if (!server.HasExited) server.Kill();
            }
        }
    }
}
