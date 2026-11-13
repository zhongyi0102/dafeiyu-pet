param(
    [Parameter(Mandatory = $true)]
    [string]$OutputPath
)

$ErrorActionPreference = 'Stop'
$launcherRoot = Split-Path -Parent $PSScriptRoot
$launcherOutput = [IO.Path]::GetFullPath($OutputPath)
if (Test-Path -LiteralPath $launcherOutput) {
    throw '输出文件已存在。请指定新的临时路径，验证通过后再替换正式启动器。'
}
$launcherCompiler = Join-Path $env:WINDIR 'Microsoft.NET\Framework64\v4.0.30319\csc.exe'
if (-not (Test-Path -LiteralPath $launcherCompiler)) {
    $launcherCompiler = Join-Path $env:WINDIR 'Microsoft.NET\Framework\v4.0.30319\csc.exe'
}
if (-not (Test-Path -LiteralPath $launcherCompiler)) {
    throw '缺少 Windows .NET Framework C# 编译器；本脚本不会自动安装依赖。'
}
$launcherOutputDir = Split-Path -Parent $launcherOutput
New-Item -ItemType Directory -Path $launcherOutputDir -Force | Out-Null
& $launcherCompiler /nologo /codepage:65001 /target:winexe /optimize+ /platform:anycpu `
    /reference:System.Windows.Forms.dll `
    "/win32icon:$(Join-Path $launcherRoot 'icon.ico')" `
    "/out:$launcherOutput" (Join-Path $PSScriptRoot 'SourceLauncher.cs')
if ($LASTEXITCODE -ne 0) {
    throw '源码启动器编译失败。'
}
Get-Item -LiteralPath $launcherOutput | Select-Object FullName, Length
