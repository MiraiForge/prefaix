<#
.SYNOPSIS
  Cross-platform PowerShell installer for prefaix.

.DESCRIPTION
  Prefaix integrates with zsh, fish, and bash over Unix domain sockets.
  On Windows, this script delegates installation to WSL (Windows Subsystem for Linux).
  On macOS/Linux (PowerShell 7+), it runs the POSIX installer directly.

.EXAMPLE
  irm https://raw.githubusercontent.com/MiraiForge/prefaix/main/scripts/install.ps1 | iex

.EXAMPLE
  & ([scriptblock]::Create((irm https://raw.githubusercontent.com/MiraiForge/prefaix/main/scripts/install.ps1))) -Setup

.EXAMPLE
  $env:PREFAIX_CHANNEL = "canary"
  irm https://raw.githubusercontent.com/MiraiForge/prefaix/main/scripts/install.ps1 | iex

.EXAMPLE
  $env:PREFAIX_VERSION = "v0.1.0-beta.1"
  irm https://raw.githubusercontent.com/MiraiForge/prefaix/main/scripts/install.ps1 | iex
#>
param(
  [string]$Channel = $env:PREFAIX_CHANNEL,
  [switch]$Canary,
  [string]$Version = $env:PREFAIX_VERSION,
  [string]$InstallDir = $env:PREFAIX_INSTALL_DIR,
  [switch]$FromSource,
  [string]$Ref = $env:PREFAIX_GIT_REF,
  [string]$Repo = $env:PREFAIX_REPO,
  [string]$Distro = $env:PREFAIX_WSL_DISTRO,
  [switch]$Setup,
  [switch]$Yes,
  [switch]$Help
)

$ErrorActionPreference = 'Stop'

function Test-Truthy {
  param([string]$Value)
  if ([string]::IsNullOrWhiteSpace($Value)) {
    return $false
  }
  return @('1', 'true', 'yes') -contains $Value.Trim().ToLowerInvariant()
}

function Show-PrefaixInstallUsage {
  @"
prefaix installer (Windows PowerShell -> WSL)

Usage:
  irm https://raw.githubusercontent.com/MiraiForge/prefaix/main/scripts/install.ps1 | iex
  & ([scriptblock]::Create((irm https://raw.githubusercontent.com/MiraiForge/prefaix/main/scripts/install.ps1))) [options]

Options:
  -Channel <name>       Release channel: stable (default) or canary (nightly)
  -Canary               Shorthand for -Channel canary (installs rolling nightly)
  -Version <tag>        Install a specific release tag (e.g. v0.1.0-beta.1 or canary)
  -InstallDir <path>    Install directory inside WSL/Unix (default: ~/.local/bin)
  -FromSource           Build from source instead of downloading a release binary
  -Ref <git-ref>        Git branch, tag, or commit when building from source (default: main)
  -Repo <owner/name>    GitHub repository (default: MiraiForge/prefaix)
  -Distro <name>        Target WSL distribution (default: your default Linux distro)
  -Setup                Run `prefaix setup` inside WSL after installation
  -Yes                  Pass `--yes` to `prefaix setup` (requires -Setup)
  -Help                 Show this help text

Environment overrides (useful with `irm ... | iex`):
  PREFAIX_CHANNEL, PREFAIX_VERSION, PREFAIX_INSTALL_DIR, PREFAIX_FROM_SOURCE,
  PREFAIX_GIT_REF, PREFAIX_REPO, PREFAIX_WSL_DISTRO, PREFAIX_SETUP, PREFAIX_YES
"@ | Write-Host
}

function Get-PrefaixInstallScript {
  param(
    [string]$Repository,
    [string]$ScriptRef
  )

  if (-not [string]::IsNullOrWhiteSpace($env:PREFAIX_INSTALL_SH) -and (Test-Path -LiteralPath $env:PREFAIX_INSTALL_SH)) {
    return [System.IO.File]::ReadAllText($env:PREFAIX_INSTALL_SH)
  }

  $url = "https://raw.githubusercontent.com/$Repository/$ScriptRef/scripts/install.sh"
  try {
    [Net.ServicePointManager]::SecurityProtocol = [Net.ServicePointManager]::SecurityProtocol -bor [Net.SecurityProtocolType]::Tls12
  } catch {
    # PowerShell 7+ on modern .NET manages TLS versions automatically.
  }

  Write-Host "==> Fetching prefaix installer from $url..."
  $headers = @{ 'User-Agent' = 'prefaix-installer' }
  $response = Invoke-WebRequest -Uri $url -Headers $headers -UseBasicParsing
  if ($response.Content -is [byte[]]) {
    return [System.Text.Encoding]::UTF8.GetString($response.Content)
  }
  return [string]$response.Content
}

function Get-WslDistros {
  $prevUtf8 = $env:WSL_UTF8
  $env:WSL_UTF8 = '1'
  try {
    $raw = & wsl.exe -l -q 2>$null
  } finally {
    if ($null -eq $prevUtf8) {
      Remove-Item Env:WSL_UTF8 -ErrorAction SilentlyContinue
    } else {
      $env:WSL_UTF8 = $prevUtf8
    }
  }

  $distros = @()
  foreach ($line in $raw) {
    $clean = ([string]$line -replace "`0", '').Trim()
    if ([string]::IsNullOrWhiteSpace($clean)) {
      continue
    }
    if ($clean -match '^docker-desktop(-data)?$') {
      continue
    }
    $distros += $clean
  }
  return $distros
}

function Install-Prefaix {
  if ($Help) {
    Show-PrefaixInstallUsage
    return
  }

  if ([string]::IsNullOrWhiteSpace($Repo)) {
    $Repo = 'MiraiForge/prefaix'
  }
  if ($Repo -notmatch '^[A-Za-z0-9._-]+/[A-Za-z0-9._-]+$' -or $Repo -match '(^|/)\.\.?(/|$)') {
    throw "Invalid repository name (expected owner/repo): $Repo"
  }

  $scriptRef = if ([string]::IsNullOrWhiteSpace($env:PREFAIX_SCRIPT_REF)) { 'main' } else { $env:PREFAIX_SCRIPT_REF }
  $useFromSource = $FromSource.IsPresent -or (Test-Truthy $env:PREFAIX_FROM_SOURCE)
  $useSetup = $Setup.IsPresent -or (Test-Truthy $env:PREFAIX_SETUP)
  $useYes = $Yes.IsPresent -or (Test-Truthy $env:PREFAIX_YES)

  $forwardArgs = @('--repo', $Repo)
  if ($Canary.IsPresent) {
    $forwardArgs += '--canary'
  } elseif (-not [string]::IsNullOrWhiteSpace($Channel)) {
    $forwardArgs += @('--channel', $Channel)
  }
  if (-not [string]::IsNullOrWhiteSpace($Version)) {
    $forwardArgs += @('--version', $Version)
  }
  if (-not [string]::IsNullOrWhiteSpace($InstallDir)) {
    $forwardArgs += @('--dir', $InstallDir)
  }
  if ($useFromSource) {
    $forwardArgs += '--from-source'
  }
  if (-not [string]::IsNullOrWhiteSpace($Ref)) {
    $forwardArgs += @('--ref', $Ref)
  }
  if ($useSetup) {
    $forwardArgs += '--setup'
  }
  if ($useYes) {
    $forwardArgs += '--yes'
  }

  # Support PowerShell 7+ users running this script on macOS or Linux directly.
  if ($IsLinux -or $IsMacOS) {
    $scriptContent = (Get-PrefaixInstallScript -Repository $Repo -ScriptRef $scriptRef) -replace "`r`n", "`n" -replace "`r", "`n"
    $tmpPath = [System.IO.Path]::Combine([System.IO.Path]::GetTempPath(), "prefaix-install-$([System.Guid]::NewGuid().ToString('N')).sh")
    try {
      [System.IO.File]::WriteAllText($tmpPath, $scriptContent, (New-Object System.Text.UTF8Encoding($false)))
      & /bin/sh $tmpPath @forwardArgs
      if ($LASTEXITCODE -ne 0) {
        throw "Prefaix installer exited with code $LASTEXITCODE."
      }
    } finally {
      if (Test-Path -LiteralPath $tmpPath) {
        Remove-Item -LiteralPath $tmpPath -Force -ErrorAction SilentlyContinue
      }
    }
    return
  }

  Write-Host "==> Prefaix runs in zsh, fish, or bash. On Windows, it installs into WSL."

  $wslCmd = Get-Command wsl.exe -ErrorAction SilentlyContinue
  if ($null -eq $wslCmd) {
    Write-Host ""
    Write-Host "WSL (Windows Subsystem for Linux) is not installed on this machine." -ForegroundColor Yellow
    Write-Host "Install WSL from an Administrator PowerShell window, reboot, then re-run this installer:"
    Write-Host "  wsl --install" -ForegroundColor Cyan
    Write-Host ""
    throw "WSL is required to run prefaix on Windows."
  }

  $distros = @(Get-WslDistros)
  if ($distros.Count -eq 0) {
    Write-Host ""
    Write-Host "No usable WSL Linux distribution was found." -ForegroundColor Yellow
    Write-Host "Install a distribution (for example Ubuntu), complete its first-time user setup, then re-run:"
    Write-Host "  wsl --install -d Ubuntu" -ForegroundColor Cyan
    Write-Host ""
    throw "No WSL Linux distribution found."
  }

  $targetDistro = $null
  if (-not [string]::IsNullOrWhiteSpace($Distro)) {
    foreach ($candidate in $distros) {
      if ($candidate -ieq $Distro) {
        $targetDistro = $candidate
        break
      }
    }
    if ($null -eq $targetDistro) {
      $available = $distros -join ', '
      throw "WSL distribution '$Distro' was not found. Available distributions: $available"
    }
  } else {
    $targetDistro = $distros[0]
  }

  $scriptContent = (Get-PrefaixInstallScript -Repository $Repo -ScriptRef $scriptRef) -replace "`r`n", "`n" -replace "`r", "`n"

  Write-Host "==> Running installer inside WSL distribution '$targetDistro'..."

  $tempFile = [System.IO.Path]::Combine([System.IO.Path]::GetTempPath(), "prefaix-install-$([System.Guid]::NewGuid().ToString('N')).sh")
  try {
    [System.IO.File]::WriteAllText($tempFile, $scriptContent, (New-Object System.Text.UTF8Encoding($false)))

    $wslScriptPath = $null
    $prevUtf8 = $env:WSL_UTF8
    $env:WSL_UTF8 = '1'
    try {
      $pathOut = & wsl.exe -d $targetDistro -- wslpath -u $tempFile 2>$null
      $pathText = (($pathOut | Out-String) -replace "`0", '').Trim()
      if ($LASTEXITCODE -eq 0 -and -not [string]::IsNullOrWhiteSpace($pathText)) {
        & wsl.exe -d $targetDistro -- test -r $pathText 2>$null
        if ($LASTEXITCODE -eq 0) {
          $wslScriptPath = $pathText
        }
      }
    } finally {
      if ($null -eq $prevUtf8) {
        Remove-Item Env:WSL_UTF8 -ErrorAction SilentlyContinue
      } else {
        $env:WSL_UTF8 = $prevUtf8
      }
    }

    if ($null -ne $wslScriptPath) {
      & wsl.exe -d $targetDistro -- sh $wslScriptPath @forwardArgs
    } else {
      # Fallback when Windows drives are not automounted in /etc/wsl.conf.
      $prevOutEnc = $OutputEncoding
      $OutputEncoding = New-Object System.Text.UTF8Encoding($false)
      try {
        $scriptContent | & wsl.exe -d $targetDistro -- sh -c 'tmp=$(mktemp); trap "rm -f \"\$tmp\"" EXIT INT TERM; tr -d "\r" > "$tmp"; sh "$tmp" "$@" </dev/null' -- @forwardArgs
      } finally {
        $OutputEncoding = $prevOutEnc
      }
    }

    if ($LASTEXITCODE -ne 0) {
      throw "Prefaix installation inside WSL distribution '$targetDistro' failed (exit code $LASTEXITCODE)."
    }
  } finally {
    if (Test-Path -LiteralPath $tempFile) {
      Remove-Item -LiteralPath $tempFile -Force -ErrorAction SilentlyContinue
    }
  }

  Write-Host ""
  Write-Host "Open your WSL shell to start using prefaix:" -ForegroundColor Green
  Write-Host "  wsl -d $targetDistro" -ForegroundColor Cyan
}

Install-Prefaix
