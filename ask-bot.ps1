# Grok Claude Bridge (GCB) - ask-bot for Windows.
#   powershell -NoProfile -ExecutionPolicy Bypass -File "%LOCALAPPDATA%\GrokClaudeBridge\ask-bot.ps1" "message"
#   ... or pipe the message in on stdin (best for quotes and several lines).
# Fire-and-forget: at most 5 seconds, always exits 0, prints one status line.
# Windows PowerShell 5.1 compatible. Source is ASCII-only on purpose.
param([Parameter(ValueFromRemainingArguments = $true)][string[]]$Message)

function ConvertTo-GcbAsciiJsonString([string]$s) {
    $sb = New-Object System.Text.StringBuilder
    [void]$sb.Append('"')
    foreach ($ch in $s.ToCharArray()) {
        $c = [int]$ch
        if ($ch -eq [char]'"') { [void]$sb.Append('\"') }
        elseif ($ch -eq [char]'\') { [void]$sb.Append('\\') }
        elseif ($c -eq 10) { [void]$sb.Append('\n') }
        elseif ($c -eq 13) { [void]$sb.Append('\r') }
        elseif ($c -eq 9) { [void]$sb.Append('\t') }
        elseif ($c -lt 32 -or $c -gt 126) { [void]$sb.Append('\u' + $c.ToString('x4')) }
        else { [void]$sb.Append($ch) }
    }
    [void]$sb.Append('"')
    return $sb.ToString()
}

function Find-GcbProject {
    $p = $env:CLAUDE_PROJECT_DIR
    if ($p -and [System.IO.Directory]::Exists($p)) { return [System.IO.Path]::GetFullPath($p) }
    $start = (Get-Location).ProviderPath
    $d = $start
    while ($d) {
        if ([System.IO.File]::Exists([System.IO.Path]::Combine($d, 'BOT-CLAUDE-CHAT.md'))) { return $d }
        $d = [System.IO.Path]::GetDirectoryName($d)
    }
    return $start
}

function Send-GcbAsk {
    $utf8 = New-Object System.Text.UTF8Encoding $false
    $msg = ''
    if ($Message -and $Message.Count -gt 0) {
        $msg = [string]::Join(' ', $Message)
    } elseif ([Console]::IsInputRedirected) {
        $reader = New-Object System.IO.StreamReader([Console]::OpenStandardInput(), $utf8)
        $msg = $reader.ReadToEnd()
    }
    if (-not $msg.Trim()) { return 'failed: empty message' }

    $proj = Find-GcbProject
    $stamp = [DateTime]::UtcNow.ToString('yyyy-MM-ddTHH:mm:ssZ', [Globalization.CultureInfo]::InvariantCulture)
    $arrow = [string][char]0x2192
    try {
        [System.IO.File]::AppendAllText([System.IO.Path]::Combine($proj, 'BOT-CLAUDE-CHAT.md'),
            "### [$stamp] Claude $arrow Bot`n`n$msg`n`n", $utf8)
    } catch { }

    if (-not $env:LOCALAPPDATA) { return 'failed: LOCALAPPDATA is not set' }
    $cfgPath = [System.IO.Path]::Combine($env:LOCALAPPDATA, 'GrokClaudeBridge', 'config.json')
    if (-not [System.IO.File]::Exists($cfgPath)) { return 'failed: not configured (run the GCB installer)' }
    try { $cfg = ConvertFrom-Json ([System.IO.File]::ReadAllText($cfgPath)) } catch { return 'failed: config unreadable (re-run the installer)' }
    $url = [string]$cfg.webhook_url
    $secret = [string]$cfg.secret
    $isHttps = $url.StartsWith('https://') -and $url.Length -gt 8
    $isLocal = $url -match '^http://(127\.0\.0\.1|localhost)(:\d+)?(/|$)'
    if ($url -match '[\s"\\]' -or -not ($isHttps -or $isLocal)) { return 'failed: webhook URL must start with https://' }
    if (-not $secret -or $secret -match '[\r\n]') { return 'failed: no secret configured (re-run the installer)' }

    $body = '{"text":' + (ConvertTo-GcbAsciiJsonString ('ASK: ' + $msg)) +
        ',"project":' + (ConvertTo-GcbAsciiJsonString $proj) + '}'

    try {
        try {
            [Net.ServicePointManager]::SecurityProtocol = [Net.ServicePointManager]::SecurityProtocol -bor [Net.SecurityProtocolType]::Tls12
        } catch { }
        Add-Type -AssemblyName System.Net.Http
        $client = New-Object System.Net.Http.HttpClient
        $client.Timeout = [TimeSpan]::FromSeconds(5)
        $req = New-Object System.Net.Http.HttpRequestMessage ([System.Net.Http.HttpMethod]::Post), $url
        [void]$req.Headers.TryAddWithoutValidation('Authorization', 'Bearer ' + $secret)
        $content = New-Object System.Net.Http.ByteArrayContent (, $utf8.GetBytes($body))
        $content.Headers.ContentType = New-Object System.Net.Http.Headers.MediaTypeHeaderValue 'application/json'
        $req.Content = $content
        $task = $client.SendAsync($req)
        if (-not $task.Wait(5000)) { return 'failed: timeout after 5s' }
        $code = [int]$task.Result.StatusCode
        if ($code -ge 200 -and $code -lt 300) { return 'sent' }
        return "failed: HTTP $code"
    } catch {
        $e = $_.Exception
        while ($e.InnerException) { $e = $e.InnerException }
        if ($e -is [System.Threading.Tasks.TaskCanceledException] -or $e -is [System.TimeoutException]) { return 'failed: timeout after 5s' }
        $reason = ($e.Message -replace '\s+', ' ')
        if ($secret) { $reason = $reason.Replace($secret, '***') }
        if ($reason.Length -gt 100) { $reason = $reason.Substring(0, 100) }
        return "failed: $reason"
    }
}

try { $status = Send-GcbAsk } catch { $status = 'failed: unexpected error' }
[Console]::Out.WriteLine($status)
exit 0
