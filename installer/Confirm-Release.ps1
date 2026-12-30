# Final consumer check for GitHub + OneDrive. Never invoke the installer or start a game.
[CmdletBinding()]
param(
    [Parameter(Mandatory=$true)][string]$Package,
    [Parameter(Mandatory=$true)][string]$PreviousUpdater,
    [Parameter(Mandatory=$true)][ValidatePattern('^[a-fA-F0-9]{64}$')][string]$PreviousUpdaterSha256,
    [Parameter(Mandatory=$true)][version]$BaseVersion
)
$ErrorActionPreference='Stop'
$archive=(Resolve-Path -LiteralPath $Package).Path
$folder=Split-Path -Parent $archive
$client=(Resolve-Path -LiteralPath $PreviousUpdater).Path
if ((Get-FileHash -LiteralPath $client).Hash -ne $PreviousUpdaterSha256) { throw 'Unexpected updater' }
$build=Get-Content -LiteralPath (Join-Path $folder 'build-info.json') -Raw -Encoding UTF8 | ConvertFrom-Json
$github=Get-Content -LiteralPath (Join-Path $folder 'github-published.json') -Raw -Encoding UTF8 | ConvertFrom-Json
if ($github.commit -cne $build.commit -or !$github.checked_updater -or $github.tag -cne "v$($build.version)") {
    throw 'GitHub release not verified'
}
$assembly=[Reflection.Assembly]::LoadFile($client)
$flags=[Reflection.BindingFlags]'NonPublic,Static'
$channel=$assembly.GetType('Channel',$true)
$delta=$assembly.GetType('Delta',$true)
$latest=$channel.GetMethod('Latest',$flags).Invoke($null,$null)
$sha=(Get-FileHash -LiteralPath $archive).Hash.ToLowerInvariant()
if ($latest.version -cne $build.version -or $latest.sha256 -cne $sha -or $latest.build -ne $build.build -or
    $latest.bytes -ne (Get-Item -LiteralPath $archive).Length) { throw 'OneDrive release mismatch' }
$expected=@($build.files.PSObject.Properties.Name | Where-Object { $_ -like 'delta-*.zip' })
if ($latest.deltas.Length -ne $expected.Count) { throw 'Patch count mismatch' }
foreach ($row in $latest.deltas) {
    $name="delta-$($row.from)-to-$($latest.version).zip"
    if ($row.version -cne $latest.version -or $name -cnotin $expected -or
        $row.sha256 -cne $build.files.$name.sha256 -or $row.bytes -ne $build.files.$name.bytes) {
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
$download=Join-Path $proof "readback-$([guid]::NewGuid().ToString('N')).zip"
$progress=[Action[int]]{param([int]$pct)}
$channel.GetMethod('Download',$flags).Invoke($null,[object[]]@($patch.PSObject.BaseObject,$download.PSObject.BaseObject,$progress))
if ((Get-FileHash -LiteralPath $download).Hash -ne $patch.sha256) { throw 'Downloaded delta mismatch' }
$receipt=@{commit=$build.commit;version=$latest.version;sha256=$sha;from=$patch.from;delta=$patch.sha256;bytes=$patch.bytes}
$receipt | ConvertTo-Json | Set-Content -LiteralPath (Join-Path $folder 'consumer-verified.json') -Encoding UTF8
& python -B -X utf8 (Join-Path $PSScriptRoot 'release_cleanup.py') $archive $sha --dual
if ($LASTEXITCODE) { throw 'Post-publication checks failed. Inspect release work files.' }
