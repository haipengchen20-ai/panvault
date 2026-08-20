$ErrorActionPreference = 'Stop'
$root = Resolve-Path (Join-Path $PSScriptRoot '..')
$scriptPath = Join-Path $root 'scripts\Invoke-DailyGameShare.ps1'
$fake = Join-Path $PSScriptRoot 'fake-bdpan.cmd'
$output = & powershell.exe -NoProfile -ExecutionPolicy Bypass -File $scriptPath -DryRun -RunDate '2026-08-12' -BdpanCommand $fake
if ($LASTEXITCODE -ne 0) { throw "DryRun failed: $output" }
$result = ($output -join [Environment]::NewLine) | ConvertFrom-Json
if ($result.overallStatus -ne 'success') { throw "Expected success, got $($result.overallStatus)" }
if ($result.branches.'pc-games'.sourcePath -ne '电脑游戏更新合集/8月12号电脑游戏合集（内存不够？新用户用手机版保存领1TB内存）') { throw 'PC source selection was incorrect.' }
if ($result.branches.'pc-games'.targetPath -ne '电脑游戏更新合集/8月13号电脑游戏合集（内存不够？新用户用手机版保存领1TB内存）') { throw 'PC target naming was incorrect.' }
if ($result.branches.'switch-games'.copyStatus -ne 'planned') { throw 'Switch branch was not planned.' }
Write-Host 'All DailyGameShare integration tests passed.'
