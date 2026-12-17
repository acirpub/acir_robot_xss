[CmdletBinding()]
param(
    [string]$Python = "python",
    [switch]$SkipInstall
)

$ErrorActionPreference = "Stop"
$ToolDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$RepoRoot = (Resolve-Path (Join-Path $ToolDir "..\..")).Path
$DistRoot = Join-Path $ToolDir "dist"
$WorkRoot = Join-Path $ToolDir "build"
$Name = "XiaosuansuanHardwareTest"

if (-not $SkipInstall) {
    & $Python -m pip install -r (Join-Path $ToolDir "requirements-windows.txt")
    if ($LASTEXITCODE -ne 0) { throw "Failed to install build requirements" }
}

& $Python -m pip install -e $RepoRoot --no-deps
if ($LASTEXITCODE -ne 0) { throw "Failed to install acir_robot_xss source" }

if (Test-Path -LiteralPath $DistRoot) { Remove-Item -LiteralPath $DistRoot -Recurse -Force }
if (Test-Path -LiteralPath $WorkRoot) { Remove-Item -LiteralPath $WorkRoot -Recurse -Force }

& $Python -m PyInstaller `
    --noconfirm `
    --clean `
    --windowed `
    --onedir `
    --name $Name `
    --distpath $DistRoot `
    --workpath $WorkRoot `
    --specpath $WorkRoot `
    --paths $RepoRoot `
    --paths (Join-Path $RepoRoot "src") `
    --collect-all sounddevice `
    --collect-all cv2 `
    --hidden-import yaml `
    (Join-Path $ToolDir "main.py")
if ($LASTEXITCODE -ne 0) { throw "PyInstaller build failed" }

$Output = Join-Path $DistRoot $Name
Copy-Item -LiteralPath (Join-Path $ToolDir "configs") -Destination (Join-Path $Output "configs") -Recurse
Copy-Item -LiteralPath (Join-Path $ToolDir "README.md") -Destination (Join-Path $Output "README.md")
New-Item -ItemType Directory -Force -Path (Join-Path $Output "logs"), (Join-Path $Output "test_results") | Out-Null

Write-Host ""
Write-Host "Build completed: $Output" -ForegroundColor Green
Write-Host ("Executable: " + (Join-Path $Output ($Name + ".exe")))

