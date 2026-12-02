param(
    [Parameter(Mandatory = $true)][string]$Root,
    [ValidateSet("install", "remove")][string]$Action = "install"
)

$ErrorActionPreference = "Stop"
$Root = (Resolve-Path -LiteralPath $Root).Path
$startup = [Environment]::GetFolderPath("Startup")
$link = Join-Path $startup "Home AI Admin.lnk"

if ($Action -eq "remove") {
    if (Test-Path -LiteralPath $link) {
        Remove-Item -LiteralPath $link -Force
    }
    exit 0
}

$bat = Join-Path $Root "start-windows.bat"
if (-not (Test-Path -LiteralPath $bat)) {
    exit 2
}

$shell = New-Object -ComObject WScript.Shell
$shortcut = $shell.CreateShortcut($link)
$shortcut.TargetPath = Join-Path $env:SystemRoot "System32\cmd.exe"
# Внутренние кавычки обязательны: путь к bat может содержать пробелы.
$shortcut.Arguments = '/c ""' + $bat + '" /nopause /nobrowser"'
$shortcut.WorkingDirectory = $Root
$shortcut.WindowStyle = 7
$shortcut.Description = "Home AI Admin"
$shortcut.Save()
exit 0
