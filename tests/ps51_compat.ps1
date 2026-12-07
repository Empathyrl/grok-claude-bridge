# Static check that PowerShell files parse and avoid syntax/cmdlet features that
# Windows PowerShell 5.1 does not have. Run under pwsh:
#   pwsh -NoProfile -File tests/ps51_compat.ps1 file1.ps1 file2.ps1 ...
# This is an AST + rule check, not a run under real 5.1.
param([Parameter(ValueFromRemainingArguments = $true)][string[]]$Files)

$problems = New-Object System.Collections.ArrayList
$L = [System.Management.Automation.Language.Ast]

# cmdlet parameters / values that only exist in PowerShell 6+
$cmdRules = @(
    @{ Cmd = 'ForEach-Object'; Param = 'Parallel' },
    @{ Cmd = 'ConvertFrom-Json'; Param = 'AsHashtable' },
    @{ Cmd = 'ConvertFrom-Json'; Param = 'Depth' },
    @{ Cmd = 'ConvertFrom-Json'; Param = 'NoEnumerate' },
    @{ Cmd = 'ConvertTo-Json'; Param = 'EscapeHandling' },
    @{ Cmd = 'Get-Content'; Param = 'AsByteStream' },
    @{ Cmd = 'Set-Content'; Param = 'AsByteStream' },
    @{ Cmd = 'Add-Content'; Param = 'AsByteStream' },
    @{ Cmd = 'Join-Path'; Param = 'AdditionalChildPath' },
    @{ Cmd = 'Invoke-WebRequest'; Param = 'SkipCertificateCheck' },
    @{ Cmd = 'Invoke-RestMethod'; Param = 'SkipCertificateCheck' },
    @{ Cmd = 'Invoke-WebRequest'; Param = 'Resume' },
    @{ Cmd = 'Get-FileHash'; Param = 'Stream' }
)
$ps6Commands = @('Test-Json', 'Get-Error', 'Join-String', 'ConvertTo-CliXml', 'Get-Uptime', 'Remove-Alias')
$ps6Vars = @('IsWindows', 'IsLinux', 'IsMacOS', 'IsCoreCLR', 'PSStyle')

foreach ($f in $Files) {
    $tokens = $null; $errors = $null
    $ast = [System.Management.Automation.Language.Parser]::ParseFile($f, [ref]$tokens, [ref]$errors)
    foreach ($e in $errors) { [void]$problems.Add("${f}:$($e.Extent.StartLineNumber): parse error: $($e.Message)") }

    $nodes = $ast.FindAll({ $true }, $true)
    foreach ($n in $nodes) {
        $line = $n.Extent.StartLineNumber
        $t = $n.GetType().Name
        if ($t -eq 'TernaryExpressionAst') { [void]$problems.Add("${f}:${line}: ternary ?: is PowerShell 7+") }
        if ($t -eq 'PipelineChainAst') { [void]$problems.Add("${f}:${line}: && / || pipeline chains are PowerShell 7+") }
        if ($n -is [System.Management.Automation.Language.BinaryExpressionAst] -and "$($n.Operator)" -eq 'QuestionQuestion') {
            [void]$problems.Add("${f}:${line}: ?? is PowerShell 7+")
        }
        if ($n -is [System.Management.Automation.Language.AssignmentStatementAst] -and "$($n.Operator)" -eq 'QuestionQuestionEquals') {
            [void]$problems.Add("${f}:${line}: ??= is PowerShell 7+")
        }
        if (($n -is [System.Management.Automation.Language.MemberExpressionAst] -or
             $n -is [System.Management.Automation.Language.IndexExpressionAst]) -and $n.NullConditional) {
            [void]$problems.Add("${f}:${line}: ?. / ?[] is PowerShell 7+")
        }
        if ($n -is [System.Management.Automation.Language.VariableExpressionAst] -and $ps6Vars -contains $n.VariablePath.UserPath) {
            [void]$problems.Add("${f}:${line}: `$$($n.VariablePath.UserPath) does not exist in 5.1")
        }
        if ($n -is [System.Management.Automation.Language.CommandAst]) {
            $name = $n.GetCommandName()
            if ($ps6Commands -contains $name) { [void]$problems.Add("${f}:${line}: $name is PowerShell 6+") }
            foreach ($el in $n.CommandElements) {
                if ($el -is [System.Management.Automation.Language.CommandParameterAst]) {
                    foreach ($r in $cmdRules) {
                        if ($name -eq $r.Cmd -and $r.Param -like ($el.ParameterName + '*') -and $el.ParameterName.Length -ge 2) {
                            [void]$problems.Add("${f}:${line}: $name -$($el.ParameterName) is PowerShell 6+")
                        }
                    }
                }
                if ($el -is [System.Management.Automation.Language.StringConstantExpressionAst] -and
                    $el.Value -match '^(utf8NoBOM|utf8BOM)$') {
                    [void]$problems.Add("${f}:${line}: encoding '$($el.Value)' is PowerShell 6+")
                }
            }
            if ($name -eq 'Join-Path') {
                $positional = @($n.CommandElements | Select-Object -Skip 1 | Where-Object { -not ($_ -is [System.Management.Automation.Language.CommandParameterAst]) })
                if ($positional.Count -gt 2) { [void]$problems.Add("${f}:${line}: Join-Path with more than 2 parts is PowerShell 6+") }
            }
        }
        # .NET APIs missing from .NET Framework 4.x
        if ($n -is [System.Management.Automation.Language.InvokeMemberExpressionAst]) {
            $m = "$($n.Member)"
            $target = "$($n.Expression)"
            if ($m -eq 'GetRelativePath' -or ($target -match 'File\]$' -and $m -eq 'Move' -and $n.Arguments.Count -gt 2)) {
                [void]$problems.Add("${f}:${line}: $target::$m is not in .NET Framework")
            }
        }
    }
}

if ($problems.Count) {
    $problems | ForEach-Object { Write-Output $_ }
    exit 1
}
Write-Output ("OK: {0} file(s) parse and use no PowerShell 6+/7+ syntax or cmdlet parameters" -f $Files.Count)
exit 0
