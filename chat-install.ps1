# Grok Claude Bridge (GCB) - installer for the optional Bridge Chat page (Windows).
# Started by get.ps1 -Chat (loaded as a script block, so no execution policy problems).
# Installs to %LOCALAPPDATA%\GrokClaudeBridge-Chat, writes chat.json, creates two desktop
# shortcuts. -Uninstall removes all of that. It never touches your project files.
# Windows PowerShell 5.1 compatible. Source is ASCII-only on purpose.
param(
    [string]$SourceDir,
    [string]$Project,
    [string]$UserName,
    [string]$BotName,
    [switch]$Uninstall,
    [switch]$Yes
)

function Invoke-GcbChatInstall {
    param([string]$SourceDir, [string]$Project, [string]$UserName, [string]$BotName, [switch]$Uninstall, [switch]$Yes)
    $ErrorActionPreference = 'Stop'
    if (-not $env:LOCALAPPDATA) { Write-Host 'GCB chat error: LOCALAPPDATA is not set.'; return }
    $dest = [System.IO.Path]::Combine($env:LOCALAPPDATA, 'GrokClaudeBridge-Chat')
    $utf8 = New-Object System.Text.UTF8Encoding $false
    $desktop = [Environment]::GetFolderPath('Desktop')
    if ($env:GCB_DESKTOP_DIR) { $desktop = $env:GCB_DESKTOP_DIR }   # test-only override
    $links = @('Bridge Chat.lnk', 'Bridge Chat - Watch Claude.lnk')

    if ($Uninstall) {
        foreach ($l in $links) {
            $p = [System.IO.Path]::Combine($desktop, $l)
            if ([System.IO.File]::Exists($p)) { [System.IO.File]::Delete($p); Write-Host "Removed shortcut: $l" }
        }
        if ([System.IO.Directory]::Exists($dest)) {
            try { [System.IO.Directory]::Delete($dest, $true); Write-Host "Removed $dest" }
            catch { Write-Host "GCB chat: could not remove $dest (is Bridge Chat still running? close its window and try again)." }
        } else { Write-Host 'GCB chat: Bridge Chat was not installed.' }
        return
    }

    # The bridge itself must be installed first: the chat page reuses its webhook config.
    $cfg = [System.IO.Path]::Combine($env:LOCALAPPDATA, 'GrokClaudeBridge', 'config.json')
    if (-not [System.IO.File]::Exists($cfg)) {
        Write-Host 'GCB chat: the bridge is not configured yet (no webhook config found). Bridge Chat was not installed.'
        Write-Host 'Run the installer again once the bridge install above has finished.'
        return
    }
    # Project folder: -Project, else the most recently installed project from projects.txt.
    if (-not $Project) {
        $pl = [System.IO.Path]::Combine($env:LOCALAPPDATA, 'GrokClaudeBridge', 'projects.txt')
        if ([System.IO.File]::Exists($pl)) {
            foreach ($line in [System.IO.File]::ReadAllLines($pl)) { if ($line.Trim()) { $Project = $line.Trim() } }
        }
    }
    if (-not $Project -or -not [System.IO.Directory]::Exists($Project)) {
        Write-Host 'GCB chat: could not find the project folder. Run with -Project C:\path\to\project.'
        return
    }
    $Project = [System.IO.Path]::GetFullPath($Project)

    # Python is the only runtime Bridge Chat needs.
    $py = $null
    foreach ($c in @('py -3', 'python')) {
        try {
            $parts = $c.Split(' ')
            $args2 = @()
            if ($parts.Length -gt 1) { $args2 += $parts[1] }
            $args2 += @('-c', 'import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)')
            & $parts[0] @args2 2>$null
            if ($LASTEXITCODE -eq 0) { $py = $c; break }
        } catch { }
    }
    if (-not $py) {
        Write-Host 'GCB chat: Bridge Chat needs Python 3.10 or newer (python.org, tick the py launcher). Installing the files anyway.'
    }

    $names = @('bridge_chat.py', 'stream_fmt.py', 'watch-claude.ps1', 'start-bridge-chat.bat',
               'watch-claude.bat', 'create-shortcut.ps1', 'README.md')
    [void][System.IO.Directory]::CreateDirectory($dest)
    foreach ($n in $names) {
        $src = [System.IO.Path]::Combine($SourceDir, 'chat', $n)
        if (-not [System.IO.File]::Exists($src)) { Write-Host "GCB chat error: $n is missing from the download."; return }
        [System.IO.File]::Copy($src, [System.IO.Path]::Combine($dest, $n), $true)
    }

    # chat.json: keep what is there unless this run supplies a value.
    $jp = [System.IO.Path]::Combine($dest, 'chat.json')
    $old = $null
    if ([System.IO.File]::Exists($jp)) { try { $old = ConvertFrom-Json ([System.IO.File]::ReadAllText($jp)) } catch { } }
    if (-not $UserName -and $old -and $old.user) { $UserName = [string]$old.user }
    if (-not $BotName -and $old -and $old.bot) { $BotName = [string]$old.bot }
    if (-not $UserName -and -not $Yes) {
        $first = ($env:USERNAME -split '[._ -]')[0]
        $ans = Read-Host "Your name as shown in the chat [$first]"
        if ($ans.Trim()) { $UserName = $ans.Trim() }
    }
    $obj = [ordered]@{ project = $Project }
    if ($UserName) { $obj['user'] = $UserName }
    if ($BotName) { $obj['bot'] = $BotName }
    [System.IO.File]::WriteAllText($jp, ((ConvertTo-Json $obj) + "`n"), $utf8)

    try {
        # A child process with its own execution policy, so the default policy does not block the .ps1 file.
        & powershell.exe -NoProfile -ExecutionPolicy Bypass -File ([System.IO.Path]::Combine($dest, 'create-shortcut.ps1'))
    } catch { Write-Host "GCB chat: could not create the desktop shortcuts ($($_.Exception.Message)). Use start-bridge-chat.bat in $dest." }

    Write-Host ''
    Write-Host 'Bridge Chat installed.'
    Write-Host "  Folder:  $dest"
    Write-Host "  Project: $Project"
    Write-Host '  Open it: double-click "Bridge Chat" on your desktop (or start-bridge-chat.bat), then go to http://127.0.0.1:8790'
    Write-Host '  Your Grok routine needs the shared-chat rule from BOT-SETUP.md ("Messages from the shared chat page").'
}

Invoke-GcbChatInstall -SourceDir $SourceDir -Project $Project -UserName $UserName -BotName $BotName -Uninstall:$Uninstall -Yes:$Yes
