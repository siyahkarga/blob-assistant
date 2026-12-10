# Blob Assistant - one-command installer for Windows 10/11 (PowerShell).
#
#   irm https://raw.githubusercontent.com/siyahkarga/blob-assistant/main/install.ps1 | iex
#
# Options (environment variables):
#   BLOB_ASSISTANT_DIR   install folder (default: %LOCALAPPDATA%\BlobAssistant\app)
#   BLOB_ASSISTANT_REPO  GitHub repo (default: siyahkarga/blob-assistant)
#   BLOB_NO_START=1      do not start after install
$ErrorActionPreference = "Stop"
$ProgressPreference = "SilentlyContinue"
[Net.ServicePointManager]::SecurityProtocol = [Net.ServicePointManager]::SecurityProtocol -bor [Net.SecurityProtocolType]::Tls12

$Repo   = if ($env:BLOB_ASSISTANT_REPO) { $env:BLOB_ASSISTANT_REPO } else { "siyahkarga/blob-assistant" }
$AppDir = if ($env:BLOB_ASSISTANT_DIR) { $env:BLOB_ASSISTANT_DIR } else { Join-Path $env:LOCALAPPDATA "BlobAssistant\app" }
$Started = Get-Date

function Say($m)  { Write-Host "  > $m" -ForegroundColor Green }
function Info($m) { Write-Host "    $m" -ForegroundColor DarkGray }
function Fail($m) { Write-Host ""; Write-Host "  x $m" -ForegroundColor Red; throw $m }
function Refresh-Path {
  $env:Path = [Environment]::GetEnvironmentVariable("Path", "Machine") + ";" + [Environment]::GetEnvironmentVariable("Path", "User")
}
function Has($cmd) { [bool](Get-Command $cmd -ErrorAction SilentlyContinue) }

# Clicking into a classic console window pauses the script until a key is pressed (QuickEdit).
# Turn that off for this window so the installer never seems to hang.
try {
  Add-Type -Namespace Blob -Name Console -MemberDefinition @'
[DllImport("kernel32.dll")] public static extern System.IntPtr GetStdHandle(int h);
[DllImport("kernel32.dll")] public static extern bool GetConsoleMode(System.IntPtr h, out uint m);
[DllImport("kernel32.dll")] public static extern bool SetConsoleMode(System.IntPtr h, uint m);
'@
  $h = [Blob.Console]::GetStdHandle(-10); $mode = 0
  if ([Blob.Console]::GetConsoleMode($h, [ref]$mode)) { [void][Blob.Console]::SetConsoleMode($h, ($mode -band (-bnot 0x40)) -bor 0x80) }
} catch { }

Write-Host ""
Write-Host "  Blob Assistant installer - by blobidea.com" -ForegroundColor White
Info "Install folder : $AppDir"
Info "Your data      : $HOME\.my_assistant (never inside the install folder)"
Info "Takes about 3-5 minutes. Please keep this window open."
Write-Host ""

# 1. Git ---------------------------------------------------------------------
if (-not (Has "git")) {
  if (-not (Has "winget")) { Fail "Git is missing and winget is not available. Install Git from https://git-scm.com and run this again." }
  Say "Installing Git (winget)..."
  winget install --id Git.Git -e --silent --accept-package-agreements --accept-source-agreements
  Refresh-Path
  if (-not (Has "git")) { $env:Path += ";$env:ProgramFiles\Git\cmd" }
  if (-not (Has "git")) { Fail "Git was installed but cannot be found yet. Close this window, open a new PowerShell and run the command again." }
}

# 2. Python 3.10+ -------------------------------------------------------------
function Find-Python {
  $cands = @()
  if (Has "py") { $cands += ,@("py", "-3.12"); $cands += ,@("py", "-3.13"); $cands += ,@("py", "-3.11"); $cands += ,@("py", "-3.10"); $cands += ,@("py", "-3") }
  foreach ($v in @("312", "313", "311", "310")) {
    foreach ($base in @($(if ($env:LOCALAPPDATA) { "$env:LOCALAPPDATA\Programs\Python" }), $env:ProgramFiles)) {
      if (-not $base) { continue }
      $exe = Join-Path $base "Python$v\python.exe"
      if (Test-Path $exe) { $cands += ,@($exe) }
    }
  }
  $real = Get-Command python -ErrorAction SilentlyContinue
  if ($real -and $real.Source -notlike "*WindowsApps*") { $cands += ,@($real.Source) }   # skip the Microsoft Store stub
  foreach ($c in $cands) {
    $exe = $c[0]; $pre = @($c | Select-Object -Skip 1)
    $old = $ErrorActionPreference; $ErrorActionPreference = "Continue"
    try {
      $out = & $exe @pre -c "import sys, venv; print('%d.%d|%s' % (sys.version_info[0], sys.version_info[1], sys.executable))" 2>$null
    } catch { $out = $null }
    $ErrorActionPreference = $old
    if ($LASTEXITCODE -eq 0 -and $out -match '^3\.(\d+)\|(.+)$' -and [int]$Matches[1] -ge 10) { return $Matches[2].Trim() }
  }
  return $null
}

$Py = Find-Python
if (-not $Py) {
  if (-not (Has "winget")) { Fail "Python 3.10+ is missing and winget is not available. Install Python 3.12 from https://python.org and run this again." }
  Say "Installing Python 3.12 (winget)..."
  winget install --id Python.Python.3.12 -e --silent --accept-package-agreements --accept-source-agreements
  Refresh-Path
  $Py = Find-Python
  if (-not $Py) { Fail "Python was installed but cannot be found yet. Close this window, open a new PowerShell and run the command again." }
}
Say "Python: $Py"

# 3. Program files -------------------------------------------------------------
$old = $ErrorActionPreference; $ErrorActionPreference = "Continue"
if (Test-Path (Join-Path $AppDir ".git")) {
  Say "Updating the existing installation..."
  git -C $AppDir fetch --tags --force -q origin 2>&1 | Out-Host
} else {
  Say "Downloading Blob Assistant..."
  New-Item -ItemType Directory -Force -Path (Split-Path $AppDir) | Out-Null
  git clone -q "https://github.com/$Repo.git" $AppDir 2>&1 | Out-Host
}
$LatestTag = (git -C $AppDir tag --sort=-v:refname | Select-Object -First 1)
if ($LatestTag) { git -C $AppDir checkout -q --force $LatestTag 2>&1 | Out-Host; Say "Version: $LatestTag" }
$ErrorActionPreference = $old
if (-not (Test-Path (Join-Path $AppDir "main.py"))) { Fail "Download failed. Check the internet connection and run the command again." }

# 4. Python environment ---------------------------------------------------------
$Venv = Join-Path $AppDir ".venv"
$VPy = Join-Path $Venv "Scripts\python.exe"
if (-not (Test-Path $VPy)) { Say "Creating the Python environment..."; & $Py -m venv $Venv }
Say "Installing Python packages (about 150 MB, 1-3 minutes)..."
$old = $ErrorActionPreference; $ErrorActionPreference = "Continue"
& $VPy -m pip install --disable-pip-version-check -q --upgrade pip 2>&1 | Out-Null
& $VPy -m pip install --disable-pip-version-check --progress-bar on -r (Join-Path $AppDir "requirements.txt") 2>&1 |
  ForEach-Object { $l = "$_"; if ($l -match '^(Collecting|Installing collected|Successfully installed|ERROR)') { Info ($l.Substring(0, [Math]::Min(110, $l.Length))) } }
$pipOk = ($LASTEXITCODE -eq 0)
$ErrorActionPreference = $old
if (-not $pipOk) { Fail "Installing the Python packages failed (see the lines above)." }

# The agent's browser: Microsoft Edge / Chrome are used when present; otherwise fetch Playwright's Chromium
$hasBrowser = @(
  "${env:ProgramFiles(x86)}\Microsoft\Edge\Application\msedge.exe",
  "$env:ProgramFiles\Microsoft\Edge\Application\msedge.exe",
  "$env:ProgramFiles\Google\Chrome\Application\chrome.exe",
  "$env:LOCALAPPDATA\Google\Chrome\Application\chrome.exe"
) | Where-Object { $_ -and (Test-Path $_) }
if (-not $hasBrowser) {
  Say "Installing a browser for the agent (Chromium, ~150 MB)..."
  & $VPy -m playwright install chromium 2>&1 | Out-Null
}

# 5. Personal folder + install marker ---------------------------------------------
New-Item -ItemType Directory -Force -Path "$HOME\.my_assistant\personas", "$HOME\.my_assistant\playbooks" | Out-Null
New-Item -ItemType File -Force -Path (Join-Path $AppDir ".blob_install") | Out-Null

# 6. Desktop + Start menu shortcuts --------------------------------------------------
$VPyw = Join-Path $Venv "Scripts\pythonw.exe"
$Ctl  = Join-Path $AppDir "scripts\my_assistant_ctl.py"
$Icon = Join-Path $AppDir "integrations\desktop\blob-assistant.ico"
$Shell = New-Object -ComObject WScript.Shell
$StartMenu = Join-Path ([Environment]::GetFolderPath("Programs")) "Blob Assistant"
New-Item -ItemType Directory -Force -Path $StartMenu | Out-Null
function New-Shortcut($Path, $ArgsText) {
  $s = $Shell.CreateShortcut($Path)
  $s.TargetPath = $VPyw
  $s.Arguments = "-X utf8 `"$Ctl`" $ArgsText"
  $s.WorkingDirectory = $AppDir
  $s.IconLocation = $Icon
  $s.Save()
}
New-Shortcut (Join-Path ([Environment]::GetFolderPath("Desktop")) "Blob Assistant.lnk") "open"
New-Shortcut (Join-Path $StartMenu "Blob Assistant.lnk") "open"
New-Shortcut (Join-Path $StartMenu "Blob Assistant - Shut down everything.lnk") "stop"
Say "Shortcuts created on the Desktop and in the Start menu (right-click -> Pin to taskbar)."

if (-not (Has "ollama")) { Info "Tip: for local models install Ollama -> https://ollama.com/download (remote APIs work without it)." }

$mins = [Math]::Round(((Get-Date) - $Started).TotalMinutes, 1)
Write-Host ""
Write-Host "  Done in $mins min. Blob Assistant opens in a moment." -ForegroundColor Green
Write-Host ""
if ($env:BLOB_NO_START -ne "1") { Start-Process -FilePath $VPyw -ArgumentList "-X utf8 `"$Ctl`" open" -WorkingDirectory $AppDir }
