Set-StrictMode -Version Latest

function Get-TargetFolderName {
    [CmdletBinding()]
    param(
        [Parameter(Mandatory)][datetime]$RunDate,
        [Parameter(Mandatory)][string]$Suffix
    )

    $targetDate = $RunDate.Date.AddDays(1)
    if ($RunDate.Month -eq 12 -and $RunDate.Day -eq 31) {
        return '{0}年{1}月{2}号{3}' -f $targetDate.Year, $targetDate.Month, $targetDate.Day, $Suffix
    }
    return '{0}月{1}号{2}' -f $targetDate.Month, $targetDate.Day, $Suffix
}

function ConvertFrom-DatedFolderName {
    [CmdletBinding()]
    param(
        [Parameter(Mandatory)][string]$Name,
        [Parameter(Mandatory)][string]$Suffix,
        [Parameter(Mandatory)][datetime]$RunDate
    )

    $escapedSuffix = [regex]::Escape($Suffix)
    $match = [regex]::Match($Name, "^(?:(?<year>\d{4})年)?(?<month>\d{1,2})月(?<day>\d{1,2})号$escapedSuffix$")
    if (-not $match.Success) { return $null }

    $month = [int]$match.Groups['month'].Value
    $day = [int]$match.Groups['day'].Value
    if ($match.Groups['year'].Success) {
        $year = [int]$match.Groups['year'].Value
        $date = [datetime]::new($year, $month, $day)
    } else {
        $date = [datetime]::new($RunDate.Year, $month, $day)
        if ($date.Date -gt $RunDate.Date) {
            $date = [datetime]::new($RunDate.Year - 1, $month, $day)
        }
    }

    [pscustomobject]@{ Name = $Name; Date = $date.Date }
}

function Select-LatestSourceFolder {
    [CmdletBinding()]
    param(
        [Parameter(Mandatory)][AllowEmptyCollection()][string[]]$Names,
        [Parameter(Mandatory)][string]$Suffix,
        [Parameter(Mandatory)][datetime]$RunDate
    )

    $candidates = foreach ($name in $Names) {
        $parsed = ConvertFrom-DatedFolderName -Name $name -Suffix $Suffix -RunDate $RunDate
        if ($null -ne $parsed -and $parsed.Date -le $RunDate.Date) { $parsed }
    }
    $candidates | Sort-Object Date -Descending | Select-Object -First 1
}

function Test-SafeRemotePath {
    [CmdletBinding()]
    param([Parameter(Mandatory)][string]$Path)

    if ([string]::IsNullOrWhiteSpace($Path)) { return $false }
    if ($Path.StartsWith('/') -or $Path.StartsWith('\') -or $Path.StartsWith('~')) { return $false }
    if ($Path -match '(^|[\\/])\.\.([\\/]|$)') { return $false }
    if ($Path -match '^[A-Za-z]:') { return $false }
    return $true
}

Export-ModuleMember -Function Get-TargetFolderName, ConvertFrom-DatedFolderName, Select-LatestSourceFolder, Test-SafeRemotePath
