using System;
using System.Diagnostics;
using System.IO;
using System.Reflection;
using System.Text;
using System.Windows.Forms;

// 仅启动磁盘上的源码；不嵌入 Python、业务代码、素材或用户数据。
internal static class SourceLauncher
{
    private static string QuoteArgument(string value)
    {
        // Windows 命令行规则：引号前、末尾的反斜杠必须成对转义。
        StringBuilder result = new StringBuilder("\"");
        int slashes = 0;
        foreach (char ch in value)
        {
            if (ch == '\\')
            {
                slashes++;
                continue;
            }
            result.Append('\\', ch == '"' ? slashes * 2 + 1 : slashes);
            result.Append(ch);
            slashes = 0;
        }
        result.Append('\\', slashes * 2);
        return result.Append('"').ToString();
    }

    [STAThread]
    private static int Main(string[] args)
    {
        try
        {
            string launcher = Path.GetFullPath(Assembly.GetExecutingAssembly().Location);
            string dist = Path.GetDirectoryName(launcher);
            string root = Directory.GetParent(dist).FullName;
            string python = Path.Combine(root, ".venv", "Scripts", "pythonw.exe");
            string script = Path.Combine(root, "桌宠.py");
            if (!File.Exists(python) || !File.Exists(script))
                throw new FileNotFoundException("请将启动器放在项目的 dist 目录，并保留桌宠.py、.venv 和素材。运行环境缺失时请运行安装.bat。");

            StringBuilder arguments = new StringBuilder(QuoteArgument(script));
            foreach (string arg in args)
                arguments.Append(' ').Append(QuoteArgument(arg));

            ProcessStartInfo info = new ProcessStartInfo(python, arguments.ToString());
            info.UseShellExecute = false;
            info.CreateNoWindow = true;
            info.WorkingDirectory = root;
            // 默认沿用原 exe 的 dist 数据，测试时允许显式隔离目录。
            if (String.IsNullOrEmpty(info.EnvironmentVariables["DFY_APP_DIR"]))
                info.EnvironmentVariables["DFY_APP_DIR"] = dist;
            if (String.IsNullOrEmpty(info.EnvironmentVariables["DFY_BUNDLE_DIR"]))
                info.EnvironmentVariables["DFY_BUNDLE_DIR"] = root;
            info.EnvironmentVariables["DFY_SOURCE_LAUNCHER"] = launcher;
            using (Process process = Process.Start(info))
            {
                if (process == null)
                    throw new InvalidOperationException("未能启动源码进程。");
            }
            return 0;
        }
        catch (Exception)
        {
            // 不输出环境变量或异常细节，避免泄漏配置与 Key。
            string message = "源码启动失败。请检查启动器位于项目的 dist 目录，且桌宠.py、.venv 和素材仍在原处；必要时运行安装.bat 修复环境。";
            if (Environment.GetEnvironmentVariable("DFY_TEST_MODE") != "1")
                MessageBox.Show(message, "大肥鱼桌宠", MessageBoxButtons.OK, MessageBoxIcon.Error);
            return 1;
        }
    }
}
