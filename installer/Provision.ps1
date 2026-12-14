param($Iso, $Parent, $Name, $Plan, $MemoryGB, $Cores, $Center, $Installer, $Report, $StageGuest)
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
$target = Join-Path $Parent $Name
$vhd = Join-Path $target 'system.vhdx'
$Report.Invoke('检查 Hyper-V、网络、分区显卡和客户端', 2)
if (!(Get-Command New-VM -ErrorAction SilentlyContinue)) {throw '请先在 Windows 功能中启用 Hyper-V 和管理工具并重新启动。'}
if ((Get-Service vmms).Status -ne 'Running') {throw '请先启动 Hyper-V 虚拟机管理服务。'}
if ((Test-Path -LiteralPath $target) -or (Get-VM | Where-Object Name -eq $Name)) {throw '此名称或目录已使用，请选择新的名称。'}
if (Get-Process -Name WorldOfWarships64 -ErrorAction SilentlyContinue) {throw '复制前请退出游戏。'}
$network = Get-VMSwitch | Where-Object { $_.Id -eq 'c08cb7b8-9b3c-408e-8e30-5e16a3aeb444' -or $_.Name -eq 'Default Switch' } | Select-Object -First 1
if (!$network) {throw '找不到 Hyper-V 默认交换机。'}
$gpu = Get-VMHostPartitionableGpu | Where-Object Name -match 'VEN_10DE' | Select-Object -First 1
if (!$gpu) {throw '找不到可分区的 NVIDIA 显卡，请检查硬件与驱动。'}
$drivers = @(Get-CimInstance Win32_PnPSignedDriver | Where-Object {
    $_.DeviceClass -eq 'DISPLAY' -and $_.DeviceID -and $gpu.Name.Replace('#','\').IndexOf($_.DeviceID,[StringComparison]::OrdinalIgnoreCase) -ge 0
})
if ($drivers.Count -ne 1) {throw '无法唯一匹配分区显卡与当前 NVIDIA 驱动。'}
$driver = $drivers[0]
$classKey = (Get-ItemProperty -LiteralPath ("HKLM:\SYSTEM\CurrentControlSet\Enum\" + $driver.DeviceID)).Driver
$display = Get-ItemProperty -LiteralPath ("HKLM:\SYSTEM\CurrentControlSet\Control\Class\" + $classKey)
if ($display.InfPath -ne $driver.InfName -or $display.DriverVersion -ne $driver.DriverVersion) {throw '显卡驱动版本发生变化，请重新检查。'}
$repo = "$env:SystemRoot\System32\DriverStore\FileRepository\"
$stores = @($display.UserModeDriverName | Where-Object { $_.StartsWith($repo,[StringComparison]::OrdinalIgnoreCase) } |
    ForEach-Object { $_.Substring($repo.Length).Split('\')[0] } | Sort-Object -Unique)
if ($stores.Count -ne 1 -or $stores[0] -notmatch '^nv[\w.]+_amd64_[a-f0-9]+$') {throw '未找到匹配的 NVIDIA 驱动目录。'}
if ($Center) {
    $signature = Get-AuthenticodeSignature -LiteralPath $Center
    if ($signature.Status -ne 'Valid' -or $signature.SignerCertificate.Subject -notmatch 'Wargaming') { throw '请选择带有效 Wargaming 签名的启动器安装包。' }
}
$Report.Invoke('检查 Windows 11 专业版映像', 5)
$isoMounted = $false
$diskMounted = $false
try {
    $media = Get-DiskImage -ImagePath $Iso
    if (!$media.Attached) {
        $media = Mount-DiskImage -ImagePath $Iso -PassThru
        $isoMounted = $true
    }
    $letter = ($media | Get-Volume).DriveLetter
    if (!$letter) {throw 'Windows ISO 没有可读卷。'}
    $image = @("$($letter):\sources\install.wim","$($letter):\sources\install.esd") | Where-Object {Test-Path -LiteralPath $_} | Select-Object -First 1
    if (!$image) {throw '未找到 install.wim 或 install.esd。'}
    $index = $null
    foreach ($row in Get-WindowsImage -ImagePath $image) {
        $info = Get-WindowsImage -ImagePath $image -Index $row.ImageIndex
        if ($info.EditionId -eq 'Professional' -and $info.Architecture -eq 9 -and ([version]$info.Version).Build -ge 22000) {
            $index = $row.ImageIndex
            break
        }
    }
    if (!$index) {throw '需要包含 Windows 11 Pro x64 的安装镜像。'}
    $Report.Invoke('创建新的动态虚拟硬盘', 8)
    New-Item -ItemType Directory -Path $target -ErrorAction Stop | Out-Null
    $capacity = [Math]::Max([long](320GB),[long]($Plan.Bytes + 100GB))
    New-VHD -Path $vhd -SizeBytes $capacity -Dynamic | Out-Null
    $attachment = Mount-VHD -Path $vhd -Passthru
    $diskMounted = $true
    $disk = $attachment | Get-Disk
    if ($disk.BusType -ne 'File Backed Virtual' -or $disk.Location -ne $vhd -or
        $disk.Number -ne (Get-VHD -Path $vhd).DiskNumber -or $disk.PartitionStyle -ne 'RAW' -or
        $disk.IsBoot -or $disk.IsSystem) { throw '无法确认新建虚拟磁盘的身份。' }
    $disk | Initialize-Disk -PartitionStyle GPT
    $efi = New-Partition -DiskNumber $disk.Number -Size 260MB -GptType '{c12a7328-f81f-11d2-ba4b-00a0c93ec93b}'
    $efi | Format-Volume -FileSystem FAT32 -Confirm:$false | Out-Null
    New-Partition -DiskNumber $disk.Number -Size 16MB -GptType '{e3c9e316-0b5c-4db8-817d-f92df00215ae}' | Out-Null
    $windows = New-Partition -DiskNumber $disk.Number -UseMaximumSize
    $windows | Format-Volume -FileSystem NTFS -Confirm:$false | Out-Null
    function Get-NewVolumeRoot($Partition) {
        if (!$Partition.DriveLetter) {$Partition | Add-PartitionAccessPath -AssignDriveLetter}
        $volume = Get-Partition -DiskNumber $disk.Number -PartitionNumber $Partition.PartitionNumber
        if (!$volume.DriveLetter -or $volume.DiskNumber -ne $disk.Number) { throw '新磁盘分区校验失败。' }
        return "$($volume.DriveLetter):"
    }
    $W = Get-NewVolumeRoot $windows
    $S = Get-NewVolumeRoot $efi
    $Report.Invoke('正在展开 Windows 11，可能需要数分钟', 13)
    Expand-WindowsImage -ImagePath $image -Index $index -ApplyPath "$W\" -CheckIntegrity | Out-Null
    $Report.Invoke('写入 UEFI 启动文件', 30)
    $boot = Start-Process -FilePath "$env:SystemRoot\System32\bcdboot.exe" -ArgumentList @("$W\Windows",'/s',$S,'/f','UEFI') -PassThru -Wait -WindowStyle Hidden
    if ($boot.ExitCode -ne 0 -or !(Test-Path "$S\EFI\Microsoft\Boot\bootmgfw.efi")) {throw 'UEFI 引导文件写入失败。'}
    $Report.Invoke('复制与宿主显卡匹配的驱动', 34)
    $guestRepo = "$W\Windows\System32\HostDriverStore\FileRepository"
    New-Item -ItemType Directory -Path $guestRepo -Force | Out-Null
    foreach ($store in $stores) {
        Copy-Item -LiteralPath (Join-Path $repo $store) -Destination $guestRepo -Recurse -Force
    }
    foreach ($arch in 'System32','SysWOW64') {
        Get-ChildItem -LiteralPath "$env:SystemRoot\$arch" -Filter 'nv*.dll' -File |
            Where-Object { $_.VersionInfo.CompanyName -like 'NVIDIA*' } |
            Copy-Item -Destination "$W\Windows\$arch" -Force
    }
    $Report.Invoke('准备复制游戏', 40)
    $Plan.Transfer("$W\Games\World_of_Warships",$Report)
    $Report.Invoke('正在部署求解器、运行环境与首次登录向导', 84)
    $StageGuest.Invoke("$W\")
    $desktop = "$W\Users\Public\Desktop"
    Copy-Item -LiteralPath $Installer -Destination "$desktop\WoWS-Autopilot-Setup.exe"
    if ($Center) {Copy-Item -LiteralPath $Center -Destination "$desktop\Wargaming-Game-Center.exe"}
} finally {
    try { if ($diskMounted) {Dismount-VHD -Path $vhd} }
    finally { if ($isoMounted) {Dismount-DiskImage -ImagePath $Iso | Out-Null} }
}
$Report.Invoke('注册第二代虚拟机并配置安全启动、TPM、1080p 和显卡分区', 93)
$vm = New-VM -Name $Name -Generation 2 -MemoryStartupBytes ($MemoryGB * 1GB) -VHDPath $vhd -Path $target -SwitchName $network.Name
Set-VM -VM $vm -ProcessorCount $Cores -StaticMemory -AutomaticCheckpointsEnabled $false -GuestControlledCacheTypes $true -LowMemoryMappedIoSpace 1GB -HighMemoryMappedIoSpace 32GB
Set-VMFirmware -VM $vm -EnableSecureBoot On -SecureBootTemplate MicrosoftWindows
Set-VMKeyProtector -VM $vm -NewLocalKeyProtector
Enable-VMTPM -VM $vm
Set-VMVideo -VM $vm -ResolutionType Single -HorizontalResolution 1920 -VerticalResolution 1080
Add-VMGpuPartitionAdapter -VM $vm -InstancePath $gpu.Name
Set-VMGpuPartitionAdapter -VM $vm -MinPartitionVRAM 500000000 -MaxPartitionVRAM 500000000 -OptimalPartitionVRAM 500000000 -MinPartitionEncode ([UInt64]::Parse("9223372036854775808")) -MaxPartitionEncode ([UInt64]::Parse("9223372036854775808")) -OptimalPartitionEncode ([UInt64]::Parse("9223372036854775808")) -MinPartitionDecode 500000000 -MaxPartitionDecode 500000000 -OptimalPartitionDecode 500000000 -MinPartitionCompute 500000000 -MaxPartitionCompute 500000000 -OptimalPartitionCompute 500000000
Start-VM -VM $vm
$Report.Invoke('已启动虚拟机，请在连接窗口完成 Windows 首次设置。', 100)
