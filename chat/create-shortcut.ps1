# Creates two Desktop shortcuts:
#   "Bridge Chat"               -> start-bridge-chat.bat (the chat page)
#   "Bridge Chat - Watch Claude" -> watch-claude.bat     (live window of Claude's work)
# Re-running it updates the shortcuts in place; it never makes duplicates.
# Works from any install folder: the shortcuts point at the folder this script is in.
$ErrorActionPreference = 'Stop'
$here = $PSScriptRoot
$desktop = [Environment]::GetFolderPath('Desktop')
if ($env:GCB_DESKTOP_DIR) { $desktop = $env:GCB_DESKTOP_DIR }   # test-only override
$shell = New-Object -ComObject WScript.Shell

function Set-BridgeShortcut([string]$Name, [string]$Target, [string]$Description, [string]$Icon) {
    $lnkPath = Join-Path $desktop ($Name + '.lnk')
    $lnk = $shell.CreateShortcut($lnkPath)
    $lnk.TargetPath = $Target
    $lnk.WorkingDirectory = $here
    $lnk.Description = $Description
    $lnk.IconLocation = $Icon
    $lnk.Save()
    Write-Output "Shortcut ready: $lnkPath"
}

Set-BridgeShortcut 'Bridge Chat' (Join-Path $here 'start-bridge-chat.bat') `
    'Bridge Chat - shared chat with your Grok bot and Claude' "$env:SystemRoot\System32\shell32.dll,160"
Set-BridgeShortcut 'Bridge Chat - Watch Claude' (Join-Path $here 'watch-claude.bat') `
    'Bridge Chat - watch what Claude is doing, live' "$env:SystemRoot\System32\shell32.dll,22"
