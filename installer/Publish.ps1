param(
    [Parameter(Mandatory=$true)][string]$Rclone,
    [Parameter(Mandatory=$true)][string]$Config,
    [Parameter(Mandatory=$true)][string]$Remote,
    [Parameter(Mandatory=$true)][string]$Package,
    [Parameter(Mandatory=$true)][version]$Version,
    [Parameter(Mandatory=$true)][int]$Build,
    [string[]]$BasePackages = @(),
    [string]$PreviousUpdater,
    [ValidatePattern('^[a-fA-F0-9]{64}$')][string]$PreviousUpdaterSha256,
    [version]$BaseVersion
)
$ErrorActionPreference='Stop'
if($Remote -notmatch '^[\w-]+:WoWS-Mod-Releases/Autopilot$'){throw 'Use the dedicated Autopilot channel.'}
function Invoke-Cloud([string[]]$Options) {
    $reply = & $Rclone --config $Config @Options
    if($LASTEXITCODE){throw ('OneDrive operation failed: '+$Options[0])}
    return $reply
}
function Get-Share([string]$Path) {
    $link = Invoke-Cloud @('link',$Path,'--onedrive-link-type','view','--onedrive-link-scope','anonymous')
    if ($link -notmatch '^https://(1drv.ms|onedrive.live.com)/'){throw 'Invalid public link'}
    return $link.Trim()
}
Add-Type -AssemblyName System.Security
$private = Join-Path $env:LOCALAPPDATA 'WoWS-Mod-Publisher'
$lock = [IO.File]::Open((Join-Path $private 'publish.lock'),'OpenOrCreate','ReadWrite','None')
$rsa = [Security.Cryptography.RSACryptoServiceProvider]::new(3072)
$rsa.PersistKeyInCsp = $false
try {
    $raw = [Security.Cryptography.ProtectedData]::Unprotect([IO.File]::ReadAllBytes((Join-Path $private 'signing-key.dpapi')),$null,[Security.Cryptography.DataProtectionScope]::CurrentUser)
    $rsa.FromXmlString([Text.Encoding]::UTF8.GetString($raw))
    $pin = Get-Content (Join-Path $PSScriptRoot 'channel.json') -Raw | ConvertFrom-Json
    if ($rsa.ToXmlString($false) -cne $pin.key) {throw 'Publisher mismatch'}
    $Package=(Resolve-Path -LiteralPath $Package).Path
    $folder=Split-Path $Package -Parent
    $buildPath=Join-Path $folder 'build-info.json'
    if (Test-Path -LiteralPath $buildPath) {
        $metadata=Get-Content -LiteralPath $buildPath -Raw -Encoding UTF8 | ConvertFrom-Json
        $github=Get-Content -LiteralPath (Join-Path $folder 'github-published.json') -Raw -Encoding UTF8 | ConvertFrom-Json
        if (!$github.checked_updater -or $github.commit -cne $metadata.commit -or
                $github.tag -cne "v$Version" -or $metadata.build -ne $Build) {
            throw 'Verify GitHub and build metadata before switching the channel'
        }
    }
    $planner=Join-Path $PSScriptRoot 'onedrive_storage.py'
    if ($BasePackages.Count) {
        & python -B -X utf8 (Join-Path $PSScriptRoot 'make_delta.py') $Package @BasePackages
        if ($LASTEXITCODE) { throw 'Direct upgrade generation failed' }
    }
    & python -B -X utf8 $planner plan $Package
    if ($LASTEXITCODE) { throw 'Invalid shared upgrades' }
    $plan=Get-Content -LiteralPath (Join-Path $folder 'onedrive-plan.json') -Raw -Encoding UTF8 | ConvertFrom-Json
    if ($plan.version -cne $Version.ToString()) { throw 'Wrong release version' }
    & python -B -X utf8 $planner snapshot $Package --rclone $Rclone --config $Config --remote $Remote
    if ($LASTEXITCODE) { throw 'Cannot inventory existing channel' }
    $before=Get-Content -LiteralPath (Join-Path $folder 'onedrive-before.json') -Raw -Encoding UTF8 | ConvertFrom-Json
    $previous=$null
    if ($before.files.'latest.json') {
        $previous=(Invoke-Cloud @('cat',"$Remote/latest.json")) | ConvertFrom-Json
        $oldBytes=[Convert]::FromBase64String($previous.payload)
        if (!$rsa.VerifyData($oldBytes,[Convert]::FromBase64String($previous.signature),
                [Security.Cryptography.HashAlgorithmName]::SHA256,[Security.Cryptography.RSASignaturePadding]::Pkcs1)) {
            throw 'Invalid previous signature'
        }
        $prior=[Text.Encoding]::UTF8.GetString($oldBytes) | ConvertFrom-Json
        if ($prior.channel -cne 'wows-autopilot' -or [version]$prior.version -gt $Version -or
                ($prior.version -ceq $plan.version -and $prior.sha256 -cne $plan.assets.'WoWS-Autopilot-Win64.zip'.sha256)) {
            throw 'Channel changed or attempt to replace a release in place'
        }
        $required=@($prior.deltas | Where-Object { $_ } | ForEach-Object { $_.from })
        if ([version]$prior.version -lt $Version) { $required+=$prior.version }
        foreach ($base in $required) {
            if (!$plan.routes.$base) { throw "Missing upgrade from $base" }
        }
    }
    # Resolve the old reader and its recorded digest before changing the live catalog.
    if (!$BaseVersion) {
        $BaseVersion=@($plan.routes.PSObject.Properties.Name | ForEach-Object { [version]$_ } |
            Sort-Object -Descending | Select-Object -First 1)[0]
    }
    if (!$BaseVersion -or !$plan.routes.($BaseVersion.ToString())) { throw 'Missing previous updater route' }
    $previousFolder=Join-Path (Split-Path $folder -Parent) "release-$BaseVersion"
    if (!$PreviousUpdater) { $PreviousUpdater=Join-Path $previousFolder 'WoWS-Autopilot-Update.exe' }
    if (!$PreviousUpdaterSha256) {
        $previousInfo=Get-Content -LiteralPath (Join-Path $previousFolder 'build-info.json') -Raw -Encoding UTF8 | ConvertFrom-Json
        $PreviousUpdaterSha256=$previousInfo.files.'WoWS-Autopilot-Update.exe'.sha256
    }
    if ((Get-FileHash -LiteralPath $PreviousUpdater).Hash -ne $PreviousUpdaterSha256) { throw 'Previous updater changed' }
    $links=@{}
    foreach ($property in $plan.assets.PSObject.Properties) {
        $item=$property.Value
        $local=Join-Path $folder $property.Name
        if ((Get-FileHash -LiteralPath $local).Hash -ne $item.sha256) { throw 'Local file changed' }
        $path="$Remote/$($item.object)"
        Invoke-Cloud @('copyto',$local,$path,'--immutable','--checksum') | Out-Null
        $links[$property.Name]=Get-Share $path
    }
    $full=$plan.assets.'WoWS-Autopilot-Win64.zip'
    $hash=$full.sha256
    $entry=@{channel='wows-autopilot';schema=1;version=$Version.ToString();build=$Build;
             sha256=$hash;bytes=$full.bytes;url=$links[$full.file]}
    $deltas=@()
    foreach ($route in $plan.routes.PSObject.Properties) {
        $p=$plan.assets.($route.Value)
        $deltas+=@{from=$route.Name;version=$plan.version;sha256=$p.sha256;bytes=$p.bytes;url=$links[$p.file]}
    }
    $entry.deltas=$deltas
    $links | ConvertTo-Json | Set-Content -LiteralPath (Join-Path $folder 'onedrive-links.json') -Encoding UTF8
    if ($previous) {
        $now=(Invoke-Cloud @('cat',"$Remote/latest.json")) | ConvertFrom-Json
        if ($now.signature -cne $previous.signature -or $now.payload -cne $previous.payload) { throw 'Previous catalog has changed' }
    }
    $bytes = [Text.Encoding]::UTF8.GetBytes(($entry | ConvertTo-Json -Depth 5 -Compress))
    $signature=$rsa.SignData($bytes,[Security.Cryptography.HashAlgorithmName]::SHA256,[Security.Cryptography.RSASignaturePadding]::Pkcs1)
    $envelope=@{payload=[Convert]::ToBase64String($bytes);signature=[Convert]::ToBase64String($signature)}
    $catalog=Join-Path (Split-Path $Package -Parent) 'latest.json'
    [IO.File]::WriteAllText($catalog,($envelope | ConvertTo-Json -Compress),[Text.UTF8Encoding]::new($false))
    Invoke-Cloud @('copyto',$catalog,"$Remote/latest.json") | Out-Null
    $link=Get-Share "$Remote/latest.json"
    if ($pin.url -and $pin.url -cne $link) {throw 'Channel share changed'}
    $live = (Invoke-Cloud @('cat',"$Remote/latest.json")) | ConvertFrom-Json
    if ($live.payload -cne $envelope.payload -or $live.signature -cne $envelope.signature) {
        throw 'OneDrive catalog readback mismatch'
    }
    & (Join-Path $PSScriptRoot 'Confirm-Release.ps1') -Package $Package -PreviousUpdater $PreviousUpdater `
        -PreviousUpdaterSha256 $PreviousUpdaterSha256 -BaseVersion $BaseVersion -Rclone $Rclone -Config $Config -Remote $Remote
    if (!$? -or !(Test-Path -LiteralPath (Join-Path $folder 'onedrive-verified.json'))) {
        throw 'Channel verification incomplete'
    }
    $link
} finally {
    $rsa.Dispose()
    $lock.Dispose()
}
