[CmdletBinding()]
param(
    [switch]$DryRun,
    [datetime]$RunDate,
    [string]$ConfigPath,
    [string]$BdpanCommand = 'bdpan'
)

$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest
Import-Module (Join-Path $PSScriptRoot 'DailyGameShare.Core.psm1') -Force
if ([string]::IsNullOrWhiteSpace($ConfigPath)) {
    $ConfigPath = Join-Path $PSScriptRoot '..\config\daily-game-share.json'
}

function Invoke-Bdpan {
    param([Parameter(Mandatory)][string[]]$Arguments, [switch]$AllowPlainText)
    $output = & $BdpanCommand @Arguments 2>&1
    $exitCode = $LASTEXITCODE
    $text = ($output | ForEach-Object { $_.ToString() }) -join [Environment]::NewLine
    if ($exitCode -ne 0) { throw "bdpan command failed ($exitCode): $text" }
    if ($AllowPlainText) { return $text }
    try { $parsed = $text | ConvertFrom-Json } catch { throw "bdpan returned invalid JSON: $text" }
    if ($parsed.PSObject.Properties['code'] -and [int]$parsed.code -ne 0) {
        $message = if ($parsed.PSObject.Properties['error']) { [string]$parsed.error } else { 'Unknown bdpan error' }
        throw "bdpan error code $($parsed.code): $message"
    }
    return $parsed
}

function Write-StateAtomic {
    param([Parameter(Mandatory)][string]$Path, [Parameter(Mandatory)]$State)
    $directory = Split-Path -Parent $Path
    if (-not (Test-Path -LiteralPath $directory)) { New-Item -ItemType Directory -Path $directory | Out-Null }
    $temporary = "$Path.tmp-$([guid]::NewGuid().ToString('N'))"
    $json = $State | ConvertTo-Json -Depth 12
    [System.IO.File]::WriteAllText($temporary, $json, [System.Text.UTF8Encoding]::new($false))
    Move-Item -LiteralPath $temporary -Destination $Path -Force
}

function Get-ItemNames {
    param([Parameter(Mandatory)]$Listing)
    $items = if ($Listing -is [array]) { $Listing } elseif ($Listing.PSObject.Properties['items']) { $Listing.items } else { @($Listing) }
    foreach ($item in $items) {
        foreach ($property in @('Name', 'name')) {
            if ($item.PSObject.Properties[$property]) { $item.$property; break }
        }
    }
}

function Get-ShareFields {
    param([Parameter(Mandatory)]$Response)
    $link = $null; $code = $null
    foreach ($name in @('link','share_link','url','short_url')) { if ($Response.PSObject.Properties[$name]) { $link = $Response.$name; break } }
    foreach ($name in @('password','pwd','code','extract_code')) { if ($Response.PSObject.Properties[$name]) { $code = $Response.$name; break } }
    [pscustomobject]@{ Link = $link; Code = $code }
}

$config = Get-Content -Raw -Encoding UTF8 $ConfigPath | ConvertFrom-Json
if ($config.sharePeriodDays -ne 0) { throw 'This workflow is configured only for permanent shares (period 0).' }
foreach ($branch in $config.branches) {
    if (-not (Test-SafeRemotePath $branch.parentDirectory)) { throw "Unsafe parent directory: $($branch.parentDirectory)" }
}

if (-not $PSBoundParameters.ContainsKey('RunDate')) {
    try { $zone = [TimeZoneInfo]::FindSystemTimeZoneById('China Standard Time') }
    catch { $zone = [TimeZoneInfo]::FindSystemTimeZoneById($config.timeZone) }
    $RunDate = [TimeZoneInfo]::ConvertTimeFromUtc([datetime]::UtcNow, $zone)
}
$RunDate = $RunDate.Date
$targetDate = $RunDate.AddDays(1)
$projectRoot = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path
$statePath = Join-Path (Join-Path $projectRoot $config.stateDirectory) ($RunDate.ToString('yyyy-MM-dd') + '.json')

$state = [ordered]@{
    schemaVersion = 1
    runDate = $RunDate.ToString('yyyy-MM-dd')
    targetDate = $targetDate.ToString('yyyy-MM-dd')
    dryRun = [bool]$DryRun
    startedAt = [datetime]::UtcNow.ToString('o')
    completedAt = $null
    overallStatus = 'running'
    branches = [ordered]@{}
}

if ((-not $DryRun) -and (Test-Path -LiteralPath $statePath)) {
    $previous = Get-Content -Raw -Encoding UTF8 $statePath | ConvertFrom-Json
} else { $previous = $null }

if (-not (Get-Command $BdpanCommand -ErrorAction SilentlyContinue)) {
    $standardBdpanPath = Join-Path $env:LOCALAPPDATA 'bdpan\bdpan.exe'
    if ($BdpanCommand -eq 'bdpan' -and (Test-Path -LiteralPath $standardBdpanPath)) {
        $BdpanCommand = $standardBdpanPath
    } else {
        throw 'bdpan is not installed or not available on PATH.'
    }
}
if (-not $DryRun) {
    $identity = Invoke-Bdpan -Arguments @('whoami') -AllowPlainText
    if ($identity -match '未登录|not logged|expired|过期') { throw 'bdpan is not logged in or its token has expired. Run the Skill login.sh manually.' }
}

foreach ($branch in $config.branches) {
    $result = [ordered]@{
        label = $branch.label
        sourcePath = $null
        targetPath = $null
        copyStatus = 'pending'
        shareStatus = 'pending'
        shareLink = $null
        extractCode = $null
        status = 'running'
        error = $null
    }
    $state.branches[$branch.id] = $result
    try {
        $targetName = Get-TargetFolderName -RunDate $RunDate -Suffix $branch.suffix
        $targetPath = "$($branch.parentDirectory)/$targetName"
        if (-not (Test-SafeRemotePath $targetPath)) { throw "Unsafe target path: $targetPath" }
        $result.targetPath = $targetPath

        $priorBranch = $null
        if ($null -ne $previous -and $previous.branches.PSObject.Properties[$branch.id]) { $priorBranch = $previous.branches.($branch.id) }
        if ($null -ne $priorBranch -and $priorBranch.copyStatus -eq 'success') {
            $result.sourcePath = $priorBranch.sourcePath
            $result.copyStatus = 'success'
            if ($priorBranch.shareStatus -eq 'success') {
                $result.shareStatus = 'success'; $result.shareLink = $priorBranch.shareLink; $result.extractCode = $priorBranch.extractCode; $result.status = 'skipped'
                continue
            }
        }

        $listing = Invoke-Bdpan -Arguments @('ls', $branch.parentDirectory, '--json')
        $names = @(Get-ItemNames $listing)
        $source = Select-LatestSourceFolder -Names $names -Suffix $branch.suffix -RunDate $RunDate
        if ($null -eq $source) { throw "No valid dated source folder found in $($branch.parentDirectory)." }
        $sourcePath = "$($branch.parentDirectory)/$($source.Name)"
        $result.sourcePath = $sourcePath

        if ($DryRun) {
            $result.copyStatus = 'planned'; $result.shareStatus = 'planned'; $result.status = 'success'
            continue
        }

        $targetExists = $names -contains $targetName
        if ($result.copyStatus -ne 'success') {
            if ($targetExists) { $result.copyStatus = 'manual-review'; $result.shareStatus = 'blocked'; $result.status = 'skipped'; throw 'Target exists without an automation copy record; refusing to share it.' }
            Invoke-Bdpan -Arguments @('cp', $sourcePath, $targetPath, '--json') | Out-Null
            $verify = Invoke-Bdpan -Arguments @('ls', $targetPath, '--json')
            if ($null -eq $verify) { throw 'Copy verification returned no target data.' }
            $result.copyStatus = 'success'
            Write-StateAtomic -Path $statePath -State $state
        }

        $shareResponse = Invoke-Bdpan -Arguments @('share', $targetPath, '--period', '0', '--json')
        $share = Get-ShareFields $shareResponse
        if ([string]::IsNullOrWhiteSpace([string]$share.Link)) { throw 'Share response did not contain a link.' }
        $result.shareLink = $share.Link; $result.extractCode = $share.Code; $result.shareStatus = 'success'; $result.status = 'success'
    } catch {
        if ($result.status -eq 'running') { $result.status = if ($result.copyStatus -eq 'success') { 'partial-success' } else { 'failed' } }
        $result.error = $_.Exception.Message
    } finally {
        if (-not $DryRun) { Write-StateAtomic -Path $statePath -State $state }
    }
}

$statuses = @($state.branches.Values | ForEach-Object { $_.status })
$state.overallStatus = if ($statuses -notcontains 'failed' -and $statuses -notcontains 'partial-success') { 'success' } elseif ($statuses -contains 'success' -or $statuses -contains 'skipped') { 'partial-success' } else { 'failed' }
$state.completedAt = [datetime]::UtcNow.ToString('o')
if (-not $DryRun) { Write-StateAtomic -Path $statePath -State $state }
$state | ConvertTo-Json -Depth 12
if ($state.overallStatus -eq 'failed') { exit 1 }
