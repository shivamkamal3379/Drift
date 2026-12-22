<#
  Drift installer for Windows.

  One line, from any PowerShell window (no git needed):
      irm https://raw.githubusercontent.com/shivamkamal3379/Drift/main/install.ps1 | iex

  Or from a clone:
      powershell -ExecutionPolicy Bypass -File .\install.ps1

  It gets the code (into %USERPROFILE%\Drift when run from the one-liner), makes sure
  Python 3.10+ is there, installs Drift into its own .venv, adds Start menu and desktop
  shortcuts, and starts Drift. The first start opens the setup window: connect the
  Claude Code CLI, an API key (saved to .env) or a local model, and the island appears
  at the top of your screen.
#>
param(
    [switch]$NoLaunch,          # install only, don't start Drift
    [switch]$NoVoice,           # don't download the voice model now (Drift does it when you first talk)
    [string]$Dir = "",          # where to put Drift for the one-line install
    [switch]$NoShortcuts        # skip the Start menu and desktop shortcuts
)

function Install-Drift {
    param([bool]$NoLaunch, [bool]$NoVoice, [string]$Dir, [bool]$NoShortcuts)
    $ErrorActionPreference = "Stop"
    $repo = "shivamkamal3379/Drift"

    function Say([string]$msg, [string]$color = "Gray") { Write-Host "  $msg" -ForegroundColor $color }
    Write-Host ""
    Write-Host "  Drift for Windows" -ForegroundColor Magenta
    Write-Host ""

    # ---- 1. the code ------------------------------------------------------
    $here = $PSCommandPath
    if ($here -and (Test-Path (Join-Path (Split-Path $here) "pyproject.toml"))) {
        $root = Split-Path $here
        Say "Using the checkout in $root"
    } else {
        if (-not $Dir) { $Dir = Join-Path $env:USERPROFILE "Drift" }
        $root = $Dir
        $git = Get-Command git -ErrorAction SilentlyContinue
        if (Test-Path (Join-Path $root ".git")) {
            Say "Updating $root"
            if ($git) { git -C $root pull --ff-only --quiet }
        } elseif ($git -and -not (Test-Path $root)) {
            Say "Downloading Drift to $root"
            git clone --quiet --depth 1 "https://github.com/$repo.git" $root
        } else {
            Say "Downloading Drift to $root"
            $zip = Join-Path $env:TEMP "drift-main.zip"
            Invoke-WebRequest "https://github.com/$repo/archive/refs/heads/main.zip" -OutFile $zip -UseBasicParsing
            $tmp = Join-Path $env:TEMP "drift-extract"
            if (Test-Path $tmp) { Remove-Item $tmp -Recurse -Force }
            Expand-Archive $zip $tmp -Force
            New-Item -ItemType Directory -Force $root | Out-Null
            Copy-Item -Path (Join-Path (Get-ChildItem $tmp)[0].FullName "*") -Destination $root -Recurse -Force
            Remove-Item $zip, $tmp -Recurse -Force
        }
    }
    Set-Location $root

    # ---- 2. Python --------------------------------------------------------
    function Find-Python {
        foreach ($c in @(@("py", "-3"), @("python"), @("python3"))) {
            $cmd = Get-Command $c[0] -ErrorAction SilentlyContinue
            if (-not $cmd) { continue }
            $a = @(); if ($c.Count -gt 1) { $a = $c[1..($c.Count - 1)] }
            try {
                $v = & $c[0] @a -c "import sys; print(sys.version_info >= (3, 10))" 2>$null
                if ($v -eq "True") { $r = @($c[0]) + $a; return , $r }
            } catch { }
        }
        return $null
    }
    $py = Find-Python
    if (-not $py) {
        $winget = Get-Command winget -ErrorAction SilentlyContinue
        if (-not $winget) { throw "Python 3.10+ is needed. Install it from https://www.python.org/downloads/ and run this again." }
        $ans = Read-Host "  Python 3.10+ was not found. Install Python 3.12 with winget now? [Y/n]"
        if ($ans -and $ans -notmatch '^[Yy]') { throw "Python 3.10+ is needed." }
        winget install -e --id Python.Python.3.12 --scope user
        $env:Path = [Environment]::GetEnvironmentVariable("Path", "User") + ";" + [Environment]::GetEnvironmentVariable("Path", "Machine")
        $py = Find-Python
        if (-not $py) { throw "Python was installed but isn't on PATH yet. Open a new PowerShell window and run this again." }
    }
    $pyExe = $py[0]; $pyArgs = @(); if ($py.Count -gt 1) { $pyArgs = $py[1..($py.Count - 1)] }
    Say ("Python: " + (& $pyExe @pyArgs -c "import sys; print(sys.version.split()[0])"))

    # ---- 3. venv + install -------------------------------------------------
    $venvPy = Join-Path $root ".venv\Scripts\python.exe"
    if (-not (Test-Path $venvPy)) {
        Say "Creating .venv"
        & $pyExe @pyArgs -m venv (Join-Path $root ".venv")
    }
    Say "Installing (a minute the first time)"
    $before = $ErrorActionPreference
    $ErrorActionPreference = "Continue"  # or PowerShell 5.1 treats any warning pip prints as a failure
    & $venvPy -m pip install --upgrade pip --quiet --disable-pip-version-check 2>$null
    $env:PYTHONWARNINGS = "ignore"      # setuptools prints a harmless note about editable installs
    & $venvPy -m pip install -e . --quiet --disable-pip-version-check
    $pipExit = $LASTEXITCODE
    Remove-Item Env:PYTHONWARNINGS
    $ErrorActionPreference = $before
    if ($pipExit -ne 0) { throw "pip install failed (see above)." }

    # ---- voice ------------------------------------------------------------
    if (-not $NoVoice) {
        Say "Getting the voice model (about 250 MB, only once)"
        & $venvPy -m drift --get-voice
        if ($LASTEXITCODE -ne 0) { Say "That didn't work now. Drift will try again when you first talk to it." "Yellow" }
    }

    # ---- 4. shortcuts -----------------------------------------------------
    $pythonw = Join-Path $root ".venv\Scripts\pythonw.exe"
    $shell = New-Object -ComObject WScript.Shell
    if (-not $NoShortcuts) {
    foreach ($folder in @([Environment]::GetFolderPath("Programs"), [Environment]::GetFolderPath("Desktop"))) {
        $s = $shell.CreateShortcut((Join-Path $folder "Drift.lnk"))
        $s.TargetPath = $pythonw
        $s.Arguments = "-m drift"
        $s.WorkingDirectory = $root
        $s.Description = "Drift: click the island and talk, it uses your PC"
        $s.IconLocation = "$env:SystemRoot\System32\shell32.dll,43"
        $s.Save()
    }
    Say "Added Drift to the Start menu and the desktop"
    }

    if (-not (Get-Command claude -ErrorAction SilentlyContinue)) {
        Say "Tip: no Claude Code CLI found. In setup you can paste an API key or use a local model instead." "Yellow"
    }

    # ---- 5. start ---------------------------------------------------------
    Write-Host ""
    if ($NoLaunch) {
        Say "Installed. Start Drift from the Start menu." "Green"
    } else {
        Start-Process -FilePath $pythonw -ArgumentList "-m", "drift" -WorkingDirectory $root
        Say "Drift is starting. Connect a model in the setup window, then click the island at the top of your screen." "Green"
    }
    Write-Host ""
}

Install-Drift -NoLaunch ([bool]$NoLaunch) -NoVoice ([bool]$NoVoice) -Dir "$Dir" -NoShortcuts ([bool]$NoShortcuts)
