# Grok Claude Bridge (GCB) - bootstrap for Windows (Windows PowerShell 5.1 or PowerShell 7).
#   irm https://raw.githubusercontent.com/Empathyrl/grok-claude-bridge/main/get.ps1 | iex
#   & ([scriptblock]::Create((irm https://raw.githubusercontent.com/Empathyrl/grok-claude-bridge/main/get.ps1))) -Yes -Project C:\code\app -WebhookUrl https://...
# Parameters: -Project DIR  -WebhookUrl URL  -Version REF  -Chat [-ChatUser NAME]  -Uninstall [-Purge]  -Yes
# -Chat also installs the optional Bridge Chat page (a local shared-chat web page, Windows only).
# The secret comes only from the GCB_SECRET environment variable or a hidden prompt.
# Works with the default execution policy and without admin rights: the installer
# is loaded as a script block, never run as a .ps1 file. ASCII-only source.
param(
    [string]$Project,
    [string]$WebhookUrl,
    [string]$Version,
    [switch]$Chat,
    [string]$ChatUser,
    [switch]$Uninstall,
    [switch]$Purge,
    [switch]$Yes
)

function Invoke-GcbBootstrap {
    param([string]$Project, [string]$WebhookUrl, [string]$Version, [switch]$Chat, [string]$ChatUser, [switch]$Uninstall, [switch]$Purge, [switch]$Yes)
    $ErrorActionPreference = 'Stop'
    $ProgressPreference = 'SilentlyContinue'   # the progress bar makes downloads very slow in 5.1

    $placeholder = 'REPO_RAW' + '_BASE'
    $base = $env:GCB_BASE_URL
    if (-not $base) { $base = 'https://raw.githubusercontent.com/Empathyrl/grok-claude-bridge/main' }
    if ($base -eq $placeholder) {
        Write-Host "GCB error: this copy of get.ps1 still contains the placeholder $placeholder."
        Write-Host 'The person hosting GCB must replace it with the raw URL of their repository.'
        return
    }
    $base = $base.TrimEnd('/')
    $isLocal = $base -match '^http://(127\.0\.0\.1|localhost)(:\d+)?(/|$)'   # local tests only
    if (-not ($base.StartsWith('https://') -or $isLocal)) { Write-Host 'GCB error: download URL must start with https://'; return }
    if ($Version -and $Version -ne 'latest') {
        if ($Version -notmatch '^[A-Za-z0-9_-][A-Za-z0-9._-]*$') { Write-Host 'GCB error: -Version must be a git tag or commit id'; return }
        # The download base URL ends with the branch; swap it for the pinned ref.
        $base = $base.Substring(0, $base.LastIndexOf('/')) + '/' + $Version
    }

    if (-not $Uninstall -and -not (Get-Command claude -ErrorAction SilentlyContinue)) {
        Write-Host "Claude Code ('claude') was not found on your PATH."
        Write-Host 'Install it first: https://docs.claude.com/en/docs/claude-code/setup'
        Write-Host 'Then open a new PowerShell window and run this installer again. Nothing was changed.'
        return
    }

    try {
        [Net.ServicePointManager]::SecurityProtocol = [Net.ServicePointManager]::SecurityProtocol -bor [Net.SecurityProtocolType]::Tls12
    } catch { }

    $tmp = [System.IO.Path]::Combine([System.IO.Path]::GetTempPath(), 'gcb-' + [Guid]::NewGuid().ToString('N'))
    [void][System.IO.Directory]::CreateDirectory($tmp)
    try {
        Write-Host "Downloading Grok Claude Bridge from $base ..."
        $files = @('ask-bot.ps1', 'check-inbox.ps1', 'watch-inbox.ps1', 'gcb-install.ps1')
        $chatFiles = @('chat-install.ps1', 'chat/bridge_chat.py', 'chat/stream_fmt.py', 'chat/watch-claude.ps1',
                       'chat/start-bridge-chat.bat', 'chat/watch-claude.bat', 'chat/create-shortcut.ps1', 'chat/README.md')
        $chatDir = [System.IO.Path]::Combine($env:LOCALAPPDATA, 'GrokClaudeBridge-Chat')
        # Uninstall only needs the chat installer when the chat page is actually installed.
        if ($Chat -and -not $Uninstall) { $files = $files + $chatFiles }
        elseif ($Uninstall -and [System.IO.Directory]::Exists($chatDir)) { $files = $files + @('chat-install.ps1') }
        try {
            Invoke-WebRequest -UseBasicParsing -Uri "$base/SHA256SUMS" -OutFile ([System.IO.Path]::Combine($tmp, 'SHA256SUMS'))
        } catch { Write-Host 'GCB error: could not download SHA256SUMS'; return }
        $sums = @{}
        foreach ($line in [System.IO.File]::ReadAllLines([System.IO.Path]::Combine($tmp, 'SHA256SUMS'))) {
            $m = [regex]::Match($line, '^([0-9A-Fa-f]{64})\s+\*?(\S+)\s*$')
            if ($m.Success) { $sums[$m.Groups[2].Value] = $m.Groups[1].Value.ToLowerInvariant() }
        }
        foreach ($f in $files) {
            $out = [System.IO.Path]::Combine($tmp, $f.Replace('/', '\'))
            [void][System.IO.Directory]::CreateDirectory([System.IO.Path]::GetDirectoryName($out))
            try { Invoke-WebRequest -UseBasicParsing -Uri "$base/$f" -OutFile $out } catch { Write-Host "GCB error: could not download $f"; return }
            $got = (Get-FileHash -Algorithm SHA256 -LiteralPath $out).Hash.ToLowerInvariant()
            if (-not $sums.ContainsKey($f) -or $sums[$f] -ne $got) {
                Write-Host "GCB error: checksum mismatch for $f. Nothing was installed."
                return
            }
        }
        Write-Host 'Checksums OK.'

        $code = [System.IO.File]::ReadAllText([System.IO.Path]::Combine($tmp, 'gcb-install.ps1'))
        $installer = [scriptblock]::Create($code)
        & $installer -SourceDir $tmp -Project $Project -WebhookUrl $WebhookUrl -Version $Version -Uninstall:$Uninstall -Purge:$Purge -Yes:$Yes

        if (($Chat -and -not $Uninstall) -or ($Uninstall -and [System.IO.Directory]::Exists($chatDir))) {
            $chatCode = [System.IO.File]::ReadAllText([System.IO.Path]::Combine($tmp, 'chat-install.ps1'))
            $chatInstaller = [scriptblock]::Create($chatCode)
            & $chatInstaller -SourceDir $tmp -Project $Project -UserName $ChatUser -Uninstall:$Uninstall -Yes:$Yes
        }
    } finally {
        try { [System.IO.Directory]::Delete($tmp, $true) } catch { }
    }
}

Invoke-GcbBootstrap -Project $Project -WebhookUrl $WebhookUrl -Version $Version -Chat:$Chat -ChatUser $ChatUser -Uninstall:$Uninstall -Purge:$Purge -Yes:$Yes
