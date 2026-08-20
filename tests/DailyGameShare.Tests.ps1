$ErrorActionPreference = 'Stop'

$modulePath = Join-Path $PSScriptRoot '..\scripts\DailyGameShare.Core.psm1'
Import-Module $modulePath -Force

$failures = [System.Collections.Generic.List[string]]::new()

function Assert-Equal {
    param([string]$Name, $Actual, $Expected)
    if ($Actual -ne $Expected) {
        $failures.Add("$Name`: expected [$Expected], got [$Actual]")
    }
}

function Assert-Throws {
    param([string]$Name, [scriptblock]$Action)
    try {
        & $Action
        $failures.Add("$Name`: expected an exception")
    } catch { }
}

$suffix = '电脑游戏合集（内存不够？新用户用手机版保存领1TB内存）'

Assert-Equal 'normal target name' `
    (Get-TargetFolderName -RunDate ([datetime]'2026-08-12') -Suffix $suffix) `
    '8月13号电脑游戏合集（内存不够？新用户用手机版保存领1TB内存）'

Assert-Equal 'month rollover' `
    (Get-TargetFolderName -RunDate ([datetime]'2026-08-31') -Suffix $suffix) `
    '9月1号电脑游戏合集（内存不够？新用户用手机版保存领1TB内存）'

Assert-Equal 'year rollover includes year' `
    (Get-TargetFolderName -RunDate ([datetime]'2026-12-31') -Suffix $suffix) `
    '2027年1月1号电脑游戏合集（内存不够？新用户用手机版保存领1TB内存）'

Assert-Equal 'unqualified December date after new year maps backward' `
    ((ConvertFrom-DatedFolderName -Name "12月31号$suffix" -Suffix $suffix -RunDate ([datetime]'2027-01-01')).Date.ToString('yyyy-MM-dd')) `
    '2026-12-31'

Assert-Equal 'explicit year is retained' `
    ((ConvertFrom-DatedFolderName -Name "2027年1月1号$suffix" -Suffix $suffix -RunDate ([datetime]'2027-01-02')).Date.ToString('yyyy-MM-dd')) `
    '2027-01-01'

$latest = Select-LatestSourceFolder -Names @(
    "8月11号$suffix",
    "8月12号$suffix",
    'unrelated',
    "8月13号$suffix"
) -Suffix $suffix -RunDate ([datetime]'2026-08-12')
Assert-Equal 'latest source excludes future date' $latest.Name "8月12号$suffix"

Assert-Equal 'safe relative path' (Test-SafeRemotePath -Path '电脑游戏更新合集/8月13号测试') $true
Assert-Equal 'reject parent traversal' (Test-SafeRemotePath -Path '../secret') $false
Assert-Equal 'reject absolute API path' (Test-SafeRemotePath -Path '/apps/bdpan/secret') $false
Assert-Equal 'reject home path' (Test-SafeRemotePath -Path '~/secret') $false
Assert-Throws 'invalid calendar date' { ConvertFrom-DatedFolderName -Name "2月30号$suffix" -Suffix $suffix -RunDate ([datetime]'2026-03-01') }

if ($failures.Count -gt 0) {
    $failures | ForEach-Object { Write-Error $_ }
    exit 1
}

Write-Host 'All DailyGameShare core tests passed.'
