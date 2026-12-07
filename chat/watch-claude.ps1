# Shows claude-live.log live: what Claude Code is doing in Bridge Chat runs.
# Opened by the "Watch Claude" button / shortcut. Close the window to stop watching.
param(
    [string]$Log = (Join-Path $PSScriptRoot 'claude-live.log'),
    [string]$PidFile = (Join-Path $PSScriptRoot 'watch.pid')
)
$ErrorActionPreference = 'Continue'
try { $Host.UI.RawUI.WindowTitle = 'Claude live - Bridge Chat' } catch {}
try { [Console]::OutputEncoding = [System.Text.Encoding]::UTF8 } catch {}
try { Set-Content -LiteralPath $PidFile -Value $PID -Encoding ASCII } catch {}

Write-Host '==================================================' -ForegroundColor DarkCyan
Write-Host ' Claude live - Bridge Chat' -ForegroundColor Cyan
Write-Host ' Shows what Claude is doing, as it happens.' -ForegroundColor Gray
Write-Host " Log: $Log" -ForegroundColor DarkGray
Write-Host ' Close this window to stop watching.' -ForegroundColor DarkGray
Write-Host '==================================================' -ForegroundColor DarkCyan
Write-Host ''

if (-not (Test-Path -LiteralPath $Log)) {
    try { New-Item -ItemType File -Path $Log | Out-Null } catch {}
}

Get-Content -LiteralPath $Log -Wait -Tail 40 -Encoding UTF8 | ForEach-Object {
    $line = [string]$_
    $kind = ''
    if ($line -match '^\[\d\d:\d\d:\d\d\] ([A-Z]+)') { $kind = $Matches[1] }
    elseif ($line.StartsWith('===')) { $kind = 'HEAD' }
    $color = switch ($kind) {
        'EDIT'  { 'Yellow' }
        'RUN'   { 'Cyan' }
        'READ'  { 'Gray' }
        'FIND'  { 'Gray' }
        'SAY'   { 'White' }
        'FAIL'  { 'Red' }
        'ERROR' { 'Red' }
        'DONE'  { 'Green' }
        'START' { 'Magenta' }
        'NOTE'  { 'Magenta' }
        'TOOL'  { 'Magenta' }
        'THINK' { 'DarkGray' }
        'HEAD'  { 'DarkCyan' }
        default { 'Gray' }
    }
    Write-Host $line -ForegroundColor $color
}
