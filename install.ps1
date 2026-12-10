# PhoneCam installer for Windows (PowerShell 5.1+).  Run:  powershell -ExecutionPolicy Bypass -File install.ps1
# Installs to %LOCALAPPDATA%\PhoneCam: venv (av, pyvirtualcam, numpy), scrcpy 5.0.1 (adb.exe + scrcpy-server),
# the app, the PhoneCam virtual camera (bundled Unity Capture filter, MIT; one UAC prompt) and a Start Menu
# shortcut.  OBS Studio is not needed.  Uninstall:  powershell -ExecutionPolicy Bypass -File install.ps1 -Uninstall
param([switch]$Uninstall)
$ErrorActionPreference = "Stop"
$Ver = "5.0.1"
$Zip = "scrcpy-win64-v$Ver.zip"
$Base = "https://github.com/Genymobile/scrcpy/releases/download/v$Ver"
$Root = Join-Path $env:LOCALAPPDATA "PhoneCam"
$Here = Split-Path -Parent $MyInvocation.MyCommand.Path
$UcCommit = "3ed54c325e0ad71afcf4f246c07e5e17b3d7f2d2"
$UcSums = @{ "UnityCaptureFilter64.dll" = "72812f5363d8ecb45632253f8c8c888844b1b62e27616f3c8cc21064ccde25e5";
             "UnityCaptureFilter32.dll" = "aa3ebdf03dea7f3aab3dd7b724751f49ed71672256b57c6a19aa6809cabf30ba" }

if ($Uninstall) {
    $App = Join-Path $Root "app"; $Py = Join-Path $Root "venv\Scripts\python.exe"
    if ((Test-Path $Py) -and (Test-Path (Join-Path $App "phonecam_core"))) {
        Push-Location $App
        try { & $Py -m phonecam_core.cli stop 2>$null; & $Py -m phonecam_core.cli vcam unregister } finally { Pop-Location }
    }
    Remove-Item -Force (Join-Path ([Environment]::GetFolderPath("Programs")) "PhoneCam.lnk") -ErrorAction SilentlyContinue
    Remove-Item -Recurse -Force $Root -ErrorAction SilentlyContinue
    Write-Host "PhoneCam removed (settings and pairings were in $Root)."
    exit 0
}

Write-Host "==> 1/6 Checking Python 3.12+"
$py = $null
try { $v = & py -3 -c "import sys;print('%d.%d' % sys.version_info[:2])" 2>$null; if ($LASTEXITCODE -eq 0) { $py = "py" } } catch {}
if (-not $py) { throw "Python 3.12+ not found. Install it from https://www.python.org/downloads/ (tick 'py launcher') and re-run." }
$parts = $v.Split(".")
if ([int]$parts[0] -lt 3 -or ([int]$parts[0] -eq 3 -and [int]$parts[1] -lt 12)) { throw "Python $v found, need 3.12 or newer." }

New-Item -ItemType Directory -Force -Path $Root | Out-Null

Write-Host "==> 2/6 Creating the virtual environment and installing av, pyvirtualcam, numpy"
$Venv = Join-Path $Root "venv"
if (-not (Test-Path (Join-Path $Venv "Scripts\python.exe"))) { & py -3 -m venv $Venv; if ($LASTEXITCODE -ne 0) { throw "venv failed" } }
& (Join-Path $Venv "Scripts\python.exe") -m pip install --disable-pip-version-check --upgrade av pyvirtualcam numpy
if ($LASTEXITCODE -ne 0) { throw "pip install failed" }

Write-Host "==> 3/6 Downloading scrcpy $Ver (adb + server) and verifying SHA256"
$Scrcpy = Join-Path $Root "scrcpy"
if (-not (Test-Path (Join-Path $Scrcpy "scrcpy-server"))) {
    $Tmp = Join-Path ([IO.Path]::GetTempPath()) ("phonecam-" + [guid]::NewGuid())
    New-Item -ItemType Directory -Force -Path $Tmp | Out-Null
    try {
        Invoke-WebRequest -Uri "$Base/$Zip" -OutFile (Join-Path $Tmp $Zip) -UseBasicParsing
        Invoke-WebRequest -Uri "$Base/SHA256SUMS.txt" -OutFile (Join-Path $Tmp "SHA256SUMS.txt") -UseBasicParsing
        $line = Get-Content (Join-Path $Tmp "SHA256SUMS.txt") | Where-Object { $_ -match [regex]::Escape($Zip) + '$' } | Select-Object -First 1
        if (-not $line) { throw "No checksum listed for $Zip" }
        $want = ($line -split '\s+')[0].ToLower()
        $got = (Get-FileHash (Join-Path $Tmp $Zip) -Algorithm SHA256).Hash.ToLower()
        if ($want -ne $got) { throw "SHA256 mismatch for $Zip (expected $want, got $got). Aborting." }
        Expand-Archive -Path (Join-Path $Tmp $Zip) -DestinationPath $Tmp -Force
        $inner = Get-ChildItem $Tmp -Directory | Where-Object { $_.Name -like "scrcpy-win64-*" } | Select-Object -First 1
        New-Item -ItemType Directory -Force -Path $Scrcpy | Out-Null
        Copy-Item -Recurse -Force (Join-Path $inner.FullName "*") $Scrcpy
    } finally { Remove-Item -Recurse -Force $Tmp -ErrorAction SilentlyContinue }
} else { Write-Host "    already installed" }

Write-Host "==> 4/6 Installing the app"
$App = Join-Path $Root "app"
New-Item -ItemType Directory -Force -Path $App | Out-Null
if (Test-Path (Join-Path $App "phonecam_core")) { Remove-Item -Recurse -Force (Join-Path $App "phonecam_core") }
Copy-Item -Recurse -Force (Join-Path $Here "phonecam_core") (Join-Path $App "phonecam_core")
Get-ChildItem (Join-Path $App "phonecam_core") -Recurse -Directory -Filter "__pycache__" | Remove-Item -Recurse -Force
Copy-Item -Force (Join-Path $Here "phonecam") (Join-Path $App "phonecam")
# phonecam.cmd: `phonecam start|stop|status` from a terminal
$Pyw = Join-Path $Venv "Scripts\pythonw.exe"
$Py = Join-Path $Venv "Scripts\python.exe"
Set-Content -Path (Join-Path $App "phonecam.cmd") -Value "@echo off`r`nset PYTHONPATH=$App;%PYTHONPATH%`r`n`"$Py`" -m phonecam_core.cli %*`r`n" -Encoding ASCII

Write-Host "==> 5/6 Creating the Start Menu shortcut"
$Menu = Join-Path ([Environment]::GetFolderPath("Programs")) "PhoneCam.lnk"
$sh = New-Object -ComObject WScript.Shell
$lnk = $sh.CreateShortcut($Menu)
$lnk.TargetPath = $Pyw
$lnk.Arguments = "-m phonecam_core.cli start --open-ui"
$lnk.WorkingDirectory = $App
$lnk.Description = "Use your Android phone as a webcam"
$lnk.Save()
# `python -m` puts the working directory (the app folder) on sys.path, so no global PYTHONPATH is needed

Write-Host "==> 6/6 Installing the PhoneCam virtual camera (Unity Capture filter, MIT; Windows asks for permission once)"
$Uc = Join-Path $App "unitycapture"
New-Item -ItemType Directory -Force -Path $Uc | Out-Null
foreach ($f in $UcSums.Keys) {
    $dst = Join-Path $Uc $f
    if (-not (Test-Path $dst) -or ((Get-FileHash $dst -Algorithm SHA256).Hash.ToLower() -ne $UcSums[$f])) {
        Invoke-WebRequest -Uri "https://raw.githubusercontent.com/schellingb/UnityCapture/$UcCommit/Install/$f" -OutFile $dst -UseBasicParsing
    }
    $got = (Get-FileHash $dst -Algorithm SHA256).Hash.ToLower()
    if ($got -ne $UcSums[$f]) { Remove-Item -Force $dst; throw "SHA256 mismatch for $f (got $got). Aborting." }
}
Copy-Item -Force (Join-Path $Here "packaging\windows\LICENSE-UnityCapture.txt") $Uc -ErrorAction SilentlyContinue
Push-Location $App
try { & $Py -m phonecam_core.cli vcam register } finally { Pop-Location }
if ($LASTEXITCODE -ne 0) {
    Write-Warning "The PhoneCam camera was not installed. PhoneCam can also use OBS Virtual Camera (OBS Studio 30+, click Start Virtual Camera once), or re-run this installer."
}
Write-Host ""
Write-Host "Done. Start 'PhoneCam' from the Start Menu (opens http://127.0.0.1:7748/), or run: $App\phonecam.cmd start"
Write-Host "On the phone: open the PhoneCam app and tap Start Wi-Fi camera, or use USB debugging. In Meet/Zoom choose 'PhoneCam'."
