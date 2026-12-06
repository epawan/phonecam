# PhoneCam installer for Windows (PowerShell 5.1+).  Run:  powershell -ExecutionPolicy Bypass -File install.ps1
# Installs to %LOCALAPPDATA%\PhoneCam: venv (av, pyvirtualcam, numpy), scrcpy 5.0.1 (adb.exe + scrcpy-server),
# the app, and a Start Menu shortcut.  OBS Studio (for the OBS Virtual Camera) must be installed separately.
$ErrorActionPreference = "Stop"
$Ver = "5.0.1"
$Zip = "scrcpy-win64-v$Ver.zip"
$Base = "https://github.com/Genymobile/scrcpy/releases/download/v$Ver"
$Root = Join-Path $env:LOCALAPPDATA "PhoneCam"
$Here = Split-Path -Parent $MyInvocation.MyCommand.Path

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

Write-Host "==> 6/6 Checking for OBS Virtual Camera"
$clsid = "{A3FCE0F5-3493-419F-958A-ABA1250EC20B}"
$found = (Test-Path "HKLM:\SOFTWARE\Classes\CLSID\$clsid") -or (Test-Path "HKLM:\SOFTWARE\Classes\WOW6432Node\CLSID\$clsid") -or (Test-Path "HKLM:\SOFTWARE\Classes\Wow6432Node\CLSID\$clsid")
if (-not $found) {
    Write-Warning "OBS Virtual Camera not found. Install OBS Studio 30+ from https://obsproject.com, open it once, click 'Start Virtual Camera' once (this registers the camera), then close OBS."
}

Write-Host ""
Write-Host "Done. Start 'PhoneCam' from the Start Menu (opens http://127.0.0.1:7748/), or run: $App\phonecam.cmd start"
Write-Host "On the phone: enable Developer options > USB debugging, plug in USB, accept the prompt."
