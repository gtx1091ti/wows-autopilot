# Final consumer check for GitHub + OneDrive. Never invoke the installer or start a game.
[CmdletBinding()]
param(
    [Parameter(Mandatory=$true)][string]$Package,
    [Parameter(Mandatory=$true)][string]$PreviousUpdater,
    [Parameter(Mandatory=$true)][ValidatePattern('^[a-fA-F0-9]{64}$')][string]$PreviousUpdaterSha256,
    [Parameter(Mandatory=$true)][version]$BaseVersion,
    [string]$Rclone, [string]$Config, [string]$Remote,
    [switch]$PreviewOnly
)
$ErrorActionPreference='Stop'
$archive=(Resolve-Path -LiteralPath $Package).Path
$folder=Split-Path -Parent $archive
$client=(Resolve-Path -LiteralPath $PreviousUpdater).Path
if ((Get-FileHash -LiteralPath $client).Hash -ne $PreviousUpdaterSha256) { throw 'Unexpected updater' }
$planFile=Join-Path $folder 'onedrive-plan.json'
$compact=Test-Path -LiteralPath $planFile
if($compact) {
    if(!$Rclone -or !$Config -or $Remote -notmatch '^[\w-]+:WoWS-Mod-Releases/Autopilot$') {
        throw 'Use the same -Rclone, -Config and -Remote as Publish.ps1.'
    }
    $plan=Get-Content -LiteralPath $planFile -Raw -Encoding UTF8 | ConvertFrom-Json
    $links=Get-Content -LiteralPath (Join-Path $folder 'onedrive-links.json') -Raw -Encoding UTF8 | ConvertFrom-Json
}
$dual=Test-Path -LiteralPath (Join-Path $folder 'build-info.json')
if($dual) {
    $build=Get-Content -LiteralPath (Join-Path $folder 'build-info.json') -Raw -Encoding UTF8 | ConvertFrom-Json
    $github=Get-Content -LiteralPath (Join-Path $folder 'github-published.json') -Raw -Encoding UTF8 | ConvertFrom-Json
    if ($github.commit -cne $build.commit -or !$github.checked_updater -or $github.tag -cne "v$($build.version)") {
        throw 'GitHub release not verified'
    }
} elseif (!$compact) {
    throw 'Missing release inventory'
} else {
    $build=@{ version=$plan.version; commit=$null }
}
$assembly=[Reflection.Assembly]::LoadFile($client)
$flags=[Reflection.BindingFlags]'NonPublic,Static'
$channel=$assembly.GetType('Channel',$true)
$delta=$assembly.GetType('Delta',$true)
$latest=$channel.GetMethod('Latest',$flags).Invoke($null,$null)
$sha=(Get-FileHash -LiteralPath $archive).Hash.ToLowerInvariant()
if ($latest.version -cne $build.version -or $latest.sha256 -cne $sha -or ($dual -and $latest.build -ne $build.build) -or
    $latest.bytes -ne (Get-Item -LiteralPath $archive).Length) { throw 'OneDrive release mismatch' }
if ($compact) {
    if ($plan.version -cne $latest.version -or $plan.assets.'WoWS-Autopilot-Win64.zip'.sha256 -cne $sha -or
        $links.'WoWS-Autopilot-Win64.zip' -cne $latest.url) { throw 'Full package is not the planned download' }
    $expected=@($plan.routes.PSObject.Properties | ForEach-Object { "delta-$($_.Name)-to-$($latest.version).zip" })
    if ($dual) {
        $canonical=@($build.files.PSObject.Properties.Name | Where-Object { $_ -like 'delta-*.zip' })
        if (@(Compare-Object -ReferenceObject $canonical -DifferenceObject $expected).Count) { throw 'Missing direct baseline' }
    }
} else {
    $expected=@($build.files.PSObject.Properties.Name | Where-Object { $_ -like 'delta-*.zip' })
}
if ($latest.deltas.Length -ne $expected.Count) { throw 'Patch count mismatch' }
foreach ($row in $latest.deltas) {
    $name="delta-$($row.from)-to-$($latest.version).zip"
    if ($compact) {
        $file=$plan.routes.($row.from)
        $artifact=$plan.assets.$file
        if (!$file -or $links.$file -cne $row.url) { throw 'Unexpected patch link' }
    } else { $artifact=$build.files.$name }
    if ($row.version -cne $latest.version -or $name -cnotin $expected -or
        $row.sha256 -cne $artifact.sha256 -or $row.bytes -ne $artifact.bytes) {
        throw 'Patch metadata mismatch'
    }
    $expected=@($expected | Where-Object { $_ -cne $name })
}
$baseText=$BaseVersion.ToString()
$patch=$delta.GetMethod('Select',$flags).Invoke($null,[object[]]@($latest.PSObject.BaseObject,$baseText.PSObject.BaseObject))
if (!$patch -or $expected.Count) { throw 'Incomplete delta coverage' }
$proof=Join-Path $folder 'remote-proof'
if (!(Test-Path -LiteralPath $proof)) { New-Item -Path $proof -ItemType Directory | Out-Null }
if ((Get-Item -LiteralPath $proof -Force).Attributes -band [IO.FileAttributes]::ReparsePoint) { throw 'Unexpected proof link' }
$downloads=@($patch)
if ($compact) {
    $others=@($latest.deltas | Where-Object { $_.sha256 -cne $patch.sha256 } | Group-Object sha256 | ForEach-Object { $_.Group[0] })
    $downloads+=$others
    if ($downloads.Count -gt 4) { throw 'Shared delta limit exceeded' }
}
foreach($candidate in $downloads){
    $download=Join-Path $proof "readback-$([guid]::NewGuid().ToString('N')).zip"
    $progress=[Action[int]]{param([int]$pct)}
    $channel.GetMethod('Download',$flags).Invoke($null,[object[]]@($candidate.PSObject.BaseObject,$download.PSObject.BaseObject,$progress))
    if ((Get-FileHash -LiteralPath $download).Hash -ne $candidate.sha256) { throw 'Downloaded delta mismatch' }
    Write-Output "Read back $($candidate.from) to $($latest.version), $($candidate.bytes) bytes"
}
$receipt=@{commit=$build.commit;version=$latest.version;sha256=$sha;from=$patch.from;delta=$patch.sha256;bytes=$patch.bytes}
$receipt | ConvertTo-Json | Set-Content -LiteralPath (Join-Path $folder 'consumer-verified.json') -Encoding UTF8
if ($compact) {
    $record=@{version=$latest.version;plan=(Get-FileHash $planFile).Hash.ToLowerInvariant()
        catalog=(Get-FileHash (Join-Path $folder 'latest.json')).Hash.ToLowerInvariant()
        verified=$true;patches=$downloads.Count;routes=$latest.deltas.Length}
    $record | ConvertTo-Json | Set-Content -LiteralPath (Join-Path $folder 'channel-readback.json') -Encoding UTF8
    $storage=Join-Path $PSScriptRoot 'onedrive_storage.py'
    & python -B -X utf8 $storage preview $archive --rclone $Rclone --config $Config --remote $Remote
    if ($LASTEXITCODE) { throw 'Could not verify the removal list' }
    if (!$PreviewOnly) {
        & python -B -X utf8 $storage prune $archive --rclone $Rclone --config $Config --remote $Remote
        if ($LASTEXITCODE) { throw 'Review the latest OneDrive contents before retrying' }
    }
}
if ($PreviewOnly) { return }
$extra=@()
if ($dual) { $extra+='--dual' }
& python -B -X utf8 (Join-Path $PSScriptRoot 'release_cleanup.py') $archive $sha @extra
if ($LASTEXITCODE) { throw 'Post-publication checks failed. Inspect release work files.' }
