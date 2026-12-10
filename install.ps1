# Blob Assistant — one-command installer for Windows 10/11 (PowerShell).
#
#   irm https://raw.githubusercontent.com/siyahkarga/blob-assistant/main/install.ps1 | iex
#
# Options (environment variables):
#   BLOB_ASSISTANT_DIR   install folder (default: %LOCALAPPDATA%\BlobAssistant\app)
#   BLOB_ASSISTANT_REPO  GitHub repo (default: siyahkarga/blob-assistant)
#   BLOB_NO_START=1      do not start after install
$ErrorActionPreference = "Stop"

$Repo   = if ($env:BLOB_ASSISTANT_REPO) { $env:BLOB_ASSISTANT_REPO } else { "siyahkarga/blob-assistant" }
$AppDir = if ($env:BLOB_ASSISTANT_DIR) { $env:BLOB_ASSISTANT_DIR } else { Join-Path $env:LOCALAPPDATA "BlobAssistant\app" }
function Say($m) { Write-Host "> $m" -ForegroundColor Red }
function Refresh-Path {
  $env:Path = [Environment]::GetEnvironmentVariable("Path", "Machine") + ";" + [Environment]::GetEnvironmentVariable("Path", "User")
}
function Has($cmd) { [bool](Get-Command $cmd -ErrorAction SilentlyContinue) }

Write-Host ""
Write-Host "  Blob Assistant installer - by blobidea.com"
Write-Host "  Install folder : $AppDir"
Write-Host "  Your data      : $HOME\.my_assistant (never inside the install folder)"
Write-Host ""

# 1. Prerequisites (winget)
if (-not (Has "git")) {
  Say "Installing Git..."
  winget install --id Git.Git -e --silent --accept-package-agreements --accept-source-agreements | Out-Null
  Refresh-Path
}
$Py = $null
foreach ($cand in @("py -3.12", "py -3.11", "py -3.10", "python")) {
  $exe, $arg = $cand.Split(" ", 2)
  if (Has $exe) {
    $ok = & $exe @($arg | Where-Object { $_ }) -c "import sys; print(sys.version_info >= (3, 10))" 2>$null
    if ($ok -eq "True") { $Py = $cand; break }
  }
}
if (-not $Py) {
  Say "Installing Python 3.12..."
  winget install --id Python.Python.3.12 -e --silent --accept-package-agreements --accept-source-agreements | Out-Null
  Refresh-Path
  $Py = "py -3.12"
}
$PyExe, $PyArg = $Py.Split(" ", 2)
$PyArgs = @($PyArg | Where-Object { $_ })

# 2. Program files
if (Test-Path (Join-Path $AppDir ".git")) {
  Say "Updating existing installation..."
  git -C $AppDir fetch --tags --force -q origin
} else {
  Say "Downloading Blob Assistant..."
  New-Item -ItemType Directory -Force -Path (Split-Path $AppDir) | Out-Null
  git clone -q "https://github.com/$Repo.git" $AppDir
}
$LatestTag = (git -C $AppDir tag --sort=-v:refname | Select-Object -First 1)
if ($LatestTag) { git -C $AppDir checkout -q --force $LatestTag; Say "Version: $LatestTag" }

# 3. Python environment
$Venv = Join-Path $AppDir ".venv"
$VPy = Join-Path $Venv "Scripts\python.exe"
if (-not (Test-Path $VPy)) { Say "Creating Python environment..."; & $PyExe @PyArgs -m venv $Venv }
Say "Installing Python packages (this can take a few minutes)..."
& $VPy -m pip install -q --upgrade pip
& $VPy -m pip install -q -r (Join-Path $AppDir "requirements.txt")
$chrome = Test-Path "$env:ProgramFiles\Google\Chrome\Application\chrome.exe"
if (-not $chrome) { Say "Installing a browser for the agent (Chromium)..."; & $VPy -m playwright install chromium | Out-Null }

# 4. Personal folder + install marker
New-Item -ItemType Directory -Force -Path "$HOME\.my_assistant\personas", "$HOME\.my_assistant\playbooks" | Out-Null
New-Item -ItemType File -Force -Path (Join-Path $AppDir ".blob_install") | Out-Null

# 5. Desktop + Start menu shortcuts
$VPyw = Join-Path $Venv "Scripts\pythonw.exe"
$Ctl  = Join-Path $AppDir "scripts\my_assistant_ctl.py"
$Icon = Join-Path $AppDir "integrations\desktop\blob-assistant.ico"
$Shell = New-Object -ComObject WScript.Shell
$StartMenu = Join-Path ([Environment]::GetFolderPath("Programs")) "Blob Assistant"
New-Item -ItemType Directory -Force -Path $StartMenu | Out-Null
function New-Shortcut($Path, $ArgsText) {
  $s = $Shell.CreateShortcut($Path)
  $s.TargetPath = $VPyw
  $s.Arguments = "`"$Ctl`" $ArgsText"
  $s.WorkingDirectory = $AppDir
  $s.IconLocation = $Icon
  $s.Save()
}
New-Shortcut (Join-Path ([Environment]::GetFolderPath("Desktop")) "Blob Assistant.lnk") "open"
New-Shortcut (Join-Path $StartMenu "Blob Assistant.lnk") "open"
New-Shortcut (Join-Path $StartMenu "Blob Assistant - Shut down everything.lnk") "stop"
Say "Shortcuts created (Desktop and Start menu). Right-click the Start menu entry to pin it to the taskbar."

if (-not (Has "ollama")) { Say "Tip: for local models install Ollama -> https://ollama.com/download (remote APIs work without it)." }

Say "Done."
if ($env:BLOB_NO_START -ne "1") { Start-Process -FilePath $VPyw -ArgumentList "`"$Ctl`" open" -WorkingDirectory $AppDir }
