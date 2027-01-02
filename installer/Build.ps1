param(
    [string]$Package = "$PSScriptRoot\..\output\WoWS-Autopilot-Win64.zip",
    [string]$Output = "$PSScriptRoot\..\output\WoWS-Autopilot-Setup.exe",
    [switch]$UpdaterOnly
)
$ErrorActionPreference = 'Stop'
$compiler = Join-Path $env:WINDIR 'Microsoft.NET\Framework64\v4.0.30319\csc.exe'
$bundle = @()
if (!$UpdaterOnly) {
    $packageFile = (Resolve-Path -LiteralPath $Package).Path
    $bundle = @("/resource:$packageFile,bundle")
}
$pin = Join-Path $PSScriptRoot 'channel.json'
$refs = @('System.Web.Extensions','System.Windows.Forms','System.Drawing','System.IO.Compression','System.IO.Compression.FileSystem') | ForEach-Object { "/reference:$_.dll" }
& $compiler /nologo /target:winexe /platform:x64 /optimize+ /codepage:65001 /nowarn:0649 "/out:$Output" @refs @bundle "/resource:$pin,channel" "$PSScriptRoot\Main.cs" "$PSScriptRoot\Setup.cs" "$PSScriptRoot\Channel.cs" "$PSScriptRoot\Delta.cs" "$PSScriptRoot\TaskPanel.cs" "$PSScriptRoot\ResearchPage.cs"
if ($LASTEXITCODE) { throw 'Installer compilation failed' }
if (!$UpdaterOnly) {
    $stream = [IO.File]::OpenRead((Resolve-Path -LiteralPath $Output).Path)
    $sha = [Security.Cryptography.SHA256]::Create()
    try { Write-Output ([BitConverter]::ToString($sha.ComputeHash($stream)).Replace('-','')) }
    finally { $sha.Dispose(); $stream.Dispose() }
}
