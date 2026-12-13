param(
    [string]$Package = "$PSScriptRoot\..\output\WoWS-Autopilot-Win64.zip",
    [string]$Output = "$PSScriptRoot\..\output\WoWS-Autopilot-Setup.exe"
)
$ErrorActionPreference = 'Stop'
$compiler = Join-Path $env:WINDIR 'Microsoft.NET\Framework64\v4.0.30319\csc.exe'
$packageFile = (Resolve-Path -LiteralPath $Package).Path
$pin = Join-Path $PSScriptRoot 'channel.json'
$refs = @('System.Web.Extensions','System.Windows.Forms','System.Drawing','System.IO.Compression','System.IO.Compression.FileSystem') | ForEach-Object { "/reference:$_.dll" }
& $compiler /nologo /target:winexe /platform:x64 /optimize+ /codepage:65001 /nowarn:0649 "/out:$Output" @refs "/resource:$packageFile,bundle" "/resource:$pin,channel" "$PSScriptRoot\Main.cs" "$PSScriptRoot\Setup.cs" "$PSScriptRoot\Channel.cs"
if ($LASTEXITCODE) { throw 'Installer compilation failed' }
Get-FileHash -LiteralPath $Output | Format-List
