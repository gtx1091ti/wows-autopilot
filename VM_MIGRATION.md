# 战舰世界求解器阶段交接与 Windows 虚拟机迁移

基线为 2026-12-10 的工作区。正式路径是 Windows 交互式桌面上的施里芬非对称战斗，支持的客户端 build 为 `13699633`。本次交付用于迁移和测试。当前目标已暂停，开局命令留到用户启动来宾机实测时使用。

## 正在使用的链路

**环境分工**：本机是唯一开发工作区。开发、调试、训练和回放调优均在本机完成。虚拟机仅用于部署本机打包的版本，验证或运行脱离开发环境的完全无人值守接管。发现问题后，将对应版本标识、日志和战斗回放带回本机修复，再部署新包。

| 环节 | 正式入口 | 工作内容与边界 |
|---|---|---|
| 单局编排 | `tools/run_asymmetric_battle.py`、`tools/prepare_asymmetric_battle.py`、`tools/run_director_training.py` | 启动一次有额度的采集，绑定当前战斗、地图、船体、窗口和探针源码指纹。正式模式由训练宿主内的 asymmetric 分支运行。 |
| 客户端采集 | `sandbox/TelemetryProbe/Main.py`、`fields.json` | 采集可见舰船、地图、UI 组件、投影和事件。原始观测、决策与键鼠回执可按局归档。 |
| 战略与战术 | `tools/director_training_worker.cjs` → `battle_director.js` → `sustained_tactics.js` | 选择战线、目标、攻击舷、航向和船钟，推演地形、来雷及侧面暴露。失联舰只参与有限的风险判断。 |
| 船体运动 | `motion_runtime.py`、`motion_dynamics.py`、`shared_motion.js`、`motion_observer.py` | 正式非对称加载 `controlled-motion-candidate-v9.json`，训练宿主默认 v8。使用舰体、引擎、实装修正、舵效和经验项，Python/JS 共用参数。自由等船已有部分结构化数据，完整闭环实测仍以施里芬为准。 |
| 执行 | `combat_loop.py`、`combat_runtime.py`、`training_execution.py`、`windows_input.py` | 本机验证后由单一输入所有者发键。船钟与舵分别等待确认。镜头、主炮、副炮点选及消耗品各有执行条件。校准文件含有显示和鼠标响应假设。 |
| 监督与回放 | `tools/serve_battle_status.py`、`assets/battle-status.html`、`sandbox_replay_codec.py` | 来宾机内实时沙盘端口 8766，每局保存压缩沙盘、原始帧、策略、输入与源码快照。新版本将成功发键后的预测写入输入回执。 |

最新已核对的宿主机北方水域一局为 264,321 伤害、4 次击毁、505 次副炮命中，日常补给箱经验为 40,866 / 37,000。该局完成后又修改了沙盘预测、在途输入取时和回放评分。上述战绩属于归档版本。新代码的实机误差需要来宾机重新测量。

| 能力 | 已有证据 | 来宾机要复核的关键点 |
|---|---|---|
| 本舰连续预测 | 北方水域 `asymmetric-battle-20261210T115012178046Z` 的 384 个 15 秒窗口，按实际操控回放，位置误差中位 14.60 米、P95 54.09 米，航向误差 P95 3.87°。 | 按来宾机真实发送回执评分，分开统计指令保持、暂缓及改令。该回放使用事后已知操控。 |
| 输入与改令 | 同局 390 个船钟/舵成功按键都找到挡位确认。连续回舵、双轴及回执绑定另有单元测试和归档对照。 | 记录接受方案、成功发键、挡位确认和舵叶偏转这四个时刻，尤其检查失焦与低帧率时的行为。 |
| 火力与选敌 | 实战中有主副炮输出、消耗品回执、首炮时间和目标切换记录。部分局次仍出现贴近失联大船、转向中侧面暴露。 | 观察镜头跟随、视野切换、副炮锁定和主炮实际装填反馈，并以本局结果结算。 |
| 岸线与多舰复用 | 实际地图尺寸独立绑定；首尾净空补偿、不同船体的像素距离有离线核验。 | 航行守卫、炮组与装填、舰船身份等正式链路仍绑定施里芬；其他船须独立核对配置、操舵和岸距。 |

离线研究用的核验工具在 `tools/`，不参与逐帧决策。速度吸附候选、按短窗反推引擎推力和统一 0.12 秒时差补偿均有适用条件。迁移使用正式入口自行选择的版本。完整历史材料留在宿主的 `evidence/telemetry/trials/`、`output/wp-plans/`、`output/wp-reports/`。

## 搬运范围

1. **游戏**：在 Windows 来宾机中安装游戏和启动器，或在客户端关闭后复制完整游戏安装目录，再由启动器定位并校验文件。游戏包与求解器 ZIP 分开搬运。核对 `bin\13699633\bin64\WorldOfWarships64.exe`、同 build 的资源，以及 `res_mods\PnFModsLoader.py`。游戏若已强制升级，当前 build 的数据、UI 解释和探针需要重新验证。
2. **求解器**：解压 ZIP 到新的可写目录，路径要短（如 `C:\wows`，建议不超过 60 个字符）。归档内部路径很长，未开启 Windows 长路径支持时，深目录会让整局归档写入失败。包中含正式源代码、地图/距离场、船体与武器资源、v8/v9、校准、沙盘，以及主炮锁定和测距加载器实际复核的三份历史帧。请保留这些证据的相对位置和内容。`vm-runtime-manifest.json` 记录每个文件的 SHA-256。
3. **来宾机独有状态**：新建 Python 环境、重新绑定窗口、重新加载探针并生成本机暂停回执。复制游戏目录时，排除旧的 `res_mods\PnFMods\TelemetryProbe` 子目录；其余用户模组及共享加载器单独按原安装方式保留。ZIP 已排除宿主活动计划、窗口绑定、锁、整局归档和探针运行状态。若需要继续做历史离线回放，可另行复制相应的完整局目录。

## 来宾机安装与离线验收

如使用文件搬运，可以在关闭游戏及更新器后，将安装目录复制到空的中转盘目录。例中 F 盘仅作中转，请按实际位置填写。此命令不删除目标文件，跳过目录联接、旧探针和历史录像。复制完成后，来宾机通过启动器定位复制的游戏，再登录账号。

```powershell
$gameSource = 'D:\Games\World_of_Warships'
$gameCopy = 'F:\VM-transfer\World_of_Warships'
robocopy "$gameSource" "$gameCopy" /E /XJ /R:2 /W:2 /XD TelemetryProbe replays
if ($LASTEXITCODE -ge 8) { throw "游戏文件复制失败，robocopy 返回 $LASTEXITCODE" }
```

宿主已使用 Windows x64、Python 3.13.12、Node.js 24.14.1。下列 PowerShell 命令从解压后的项目根目录执行。按实际游戏位置修改第一行。运行器、探针路径和窗口绑定共用此变量，新开终端时也要设置。

```powershell
$env:WOWS_GAME_ROOT = 'E:\Games\World_of_Warships'
$env:PYTHONUTF8 = '1'
py -3.13 -m venv .venv-runtime
.\.venv-runtime\Scripts\python -m pip install -r requirements-runtime-vm.txt
.\.venv-runtime\Scripts\python tools/vm_runtime.py verify
```

可选的港口识别使用单独的 OCR 环境，正式宿主按 `.venv\Scripts\python.exe` 调用它。手动点击加入战斗时可以跳过。

```powershell
py -3.13 -m venv .venv
.\.venv\Scripts\python -m pip install -r requirements-vision-lock.txt
```

安装依赖需要来宾机能访问相应包源，或自行提供匹配的 Windows x64 wheels。ZIP 中没有 Python、Node、虚拟显卡驱动或完整游戏安装文件。历史研究脚本按原实验布局保存，重跑完整历史测试套件还需要对应归档。

## 部署探针和绑定窗口

1. 关闭来宾机游戏，在新安装目录执行下列命令。若目标已有同名探针，先核对来源；安装器会拒绝覆盖。新装探针以暂停状态加载，等待本机新采集。

```powershell
.\.venv-runtime\Scripts\python tools/install_telemetry_probe.py --game "$env:WOWS_GAME_ROOT" --build 13699633 --start-paused
```

2. 在来宾机内启动客户端进入港口。使用 1920×1080 客户区和与原标定一致的游戏镜头、鼠标灵敏度。在虚拟显示器上核对真实客户区像素、DPI 和实际视角响应。先运行下列命令，然后在五秒内将游戏切回前台。

```powershell
& { Start-Sleep -Seconds 5; .\.venv-runtime\Scripts\python tools/bind_foreground_game.py }
```

   只读在线检查也需要游戏前台：

```powershell
& { Start-Sleep -Seconds 5; .\.venv-runtime\Scripts\python tools/vm_runtime.py verify --client }
```

3. 在来宾机第二个终端运行沙盘。`--listen 0.0.0.0` 让宿主机也能看；服务只读，并且只响应本机和内网（私有地址）来源：

```powershell
.\.venv-runtime\Scripts\python tools/serve_battle_status.py --port 8766 --listen 0.0.0.0
```

   来宾机防火墙放行入站 TCP 8766（仅专用网络）。宿主机浏览器打开 `http://<来宾机IP>:8766/`，来宾机 IP 用 `ipconfig` 查看（Hyper-V Default Switch 每次开机可能变）。宿主机的 127.0.0.1 指向宿主自己。

## 失焦/最小化运行条件（本次迁移的目的）

游戏在来宾机里始终是前台，宿主机桌面完全空出来。下列条件缺一项，输入端就会因 `InputFocusUnavailable` 暂停，或游戏停止渲染：

- **只用 VMConnect 基本会话，不用增强会话，也不要远程桌面连进来宾机。** 增强会话和远程桌面都走 RDP，窗口最小化或断开后来宾机桌面会停止绘制或被锁定。基本会话的窗口可以最小化，也可以直接关掉，来宾机控制台会话不受影响。
- **来宾机**：设自动登录；关闭锁屏、屏保、关闭显示器和睡眠；实测期间暂停 Windows 更新；虚拟显示器 1920×1080、缩放 100%。
- **宿主机**：可以锁屏，但不能睡眠或休眠（虚拟机会被挂起）。宿主机上的游戏客户端必须关闭，同一账号不能两边同时在线。宿主机显卡驱动升级后，要重新把驱动复制进来宾机（显卡分区的要求）。
- **首次验证先只观测**：关掉 VMConnect 窗口后跑一局只观测的训练，核对探针采样间隔、瞄准地形与镜头数据和窗口在前台时一致，再让控制器发键。

## 首轮验收

仅在开始实测时执行。港口选择施里芬及非对称模式。先运行以下命令，等控制台输出本局 capture ID 后，在游戏内点一次“加入战斗”。训练房若要分别检验收角、停车或开火，使用其专属计划与入口。

```powershell
.\.venv-runtime\Scripts\python tools/run_asymmetric_battle.py --execute --next-battle --queue-wait-seconds 240
```

首轮核对四项：

- 源码与准备阶段：暂停回执中的 `loaded_source_sha256` 与本包探针一致；本局显示正确的地图、舰船 ID 和 v9 模型哈希。
- 操控与延迟：船钟及舵的每个成功回执对应到本舰观测，核对来宾机的采样间隔、实际帧率与回执耗时。宿主测得的按键延迟不能直接视为来宾机网络延迟。
- 镜头与沙盘：切换视野、投影和点选位置匹配；沙盘帧号持续增加，地图尺寸及航迹与本局一致。摄像机误差或 DPI 不吻合时应先在训练房重标定。
- 结果：`evidence/telemetry/trials/<capture_id>/` 中出现 `director-training-summary.json` 和 `battle-archive-manifest.json`；核对 completion、failure、输入和回执，再用下列命令评分本局真正发布的预测。缺少预测、缺少观测或中途改令应在报告中体现。

```powershell
.\.venv-runtime\Scripts\python tools/score_published_helm_forecasts.py evidence/telemetry/trials/<capture_id> output/vm-first-forecast.json
```

把命令中的 `<capture_id>` 替换为实际目录名。手动接管可按 Escape，先确认控制器已释放输入。需要重新打包时，在维护工作区执行 `python tools/vm_runtime.py pack 新文件名.zip`。
