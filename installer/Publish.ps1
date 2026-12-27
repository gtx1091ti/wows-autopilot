param(
    [Parameter(Mandatory=$true)][string]$Rclone,
    [Parameter(Mandatory=$true)][string]$Config,
    [Parameter(Mandatory=$true)][string]$Remote,
    [Parameter(Mandatory=$true)][string]$Package,
    [Parameter(Mandatory=$true)][version]$Version,
    [Parameter(Mandatory=$true)][int]$Build,
    [string[]]$BasePackages = @()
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
    $hash = (Get-FileHash $Package -Algorithm SHA256).Hash.ToLowerInvariant()
    $path = "$Remote/packages/$hash.zip"
    Invoke-Cloud @('copyto',$Package,$path) | Out-Null
    $entry = @{channel='wows-autopilot';schema=1;version=$Version.ToString();build=$Build;sha256=$hash;bytes=(Get-Item $Package).Length;url=(Get-Share $path)}
    if($BasePackages.Count) {
        $folder = Split-Path $Package -Parent
        $deltas = @()
        Add-Type -AssemblyName System.IO.Compression.FileSystem
        foreach($basePackage in $BasePackages) {
            $zip=[IO.Compression.ZipFile]::OpenRead((Resolve-Path -LiteralPath $basePackage).Path)
            try {
                $reader=[IO.StreamReader]::new($zip.GetEntry('WoWSAutopilot/version.txt').Open())
                try { $old=[version]$reader.ReadToEnd() } finally { $reader.Dispose() }
            } finally { $zip.Dispose() }
            if($old -ge $Version){throw 'Invalid base version'}
            $file=Join-Path $folder "delta-$old-to-$Version.zip"
            if(Test-Path -LiteralPath $file){throw 'Use a clean output directory for publication'}
            & python -B (Join-Path $PSScriptRoot 'make_delta.py') $Package $basePackage
            if($LASTEXITCODE -ne 0 -or !(Test-Path -LiteralPath $file)){throw 'Delta generation failed'}
            $length=(Get-Item -LiteralPath $file).Length
            if($length -ge $entry.bytes){continue}
            $digest=(Get-FileHash -LiteralPath $file -Algorithm SHA256).Hash.ToLowerInvariant()
            $cloud="$Remote/packages/$digest.zip"
            Invoke-Cloud @('copyto',$file,$cloud) | Out-Null
            $deltas+=@{from=$old.ToString();version=$Version.ToString();sha256=$digest;bytes=$length;url=(Get-Share $cloud)}
        }
        $entry.deltas=$deltas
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
    $marker=Join-Path (Split-Path -Parent $Package) 'release-work.json'
    if (Test-Path -LiteralPath $marker) {
        # Multi-channel releases finish only after the consumer verifies the upgrade.
        if (!(Test-Path -LiteralPath (Join-Path (Split-Path -Parent $Package) 'build-info.json'))) {
            & python -B -X utf8 (Join-Path $PSScriptRoot 'release_cleanup.py') $Package $hash
            if ($LASTEXITCODE) { throw 'Post-publication checks failed. Inspect release work files.' }
        }
    }
    $link
} finally {
    $rsa.Dispose()
    $lock.Dispose()
}
