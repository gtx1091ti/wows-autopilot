# WoWS Autopilot

支持 Windows x64、中文客户端 `13699633`，可按计划在非对称战斗和联合作战中换船、切换模式并连续值守。

## 安装与更新

**[下载完整安装器](https://github.com/gtx1091ti/wows-autopilot/releases/download/v1.0.25/WoWS-Autopilot-Setup.exe)** · **[下载小型更新器](https://github.com/gtx1091ti/wows-autopilot/releases/download/v1.0.25/WoWS-Autopilot-Update.exe)**（1.0.25，增量更新使用 OneDrive）

- **首次安装**　退出游戏，运行安装器，选择包含 `bin` 的游戏根目录，点击「一键安装」。安装后值守服务和沙盘会自动启动。
- **更新**　停止值守并退出游戏，运行游戏目录下的 `WoWSAutopilot\Update.cmd` 或小型更新器，点击「检查更新」。优先增量更新，本地文件无法复用时会下载完整包。

## 启动值守

| 入口 | 操作 |
| --- | --- |
| 游戏内 | 在港口点击「自动任务」→「每日计划」，选择模式、舰船和局数，点「确定」后点「开始」。 |
| 游戏外 | 先进入港口，再打开安装器或更新器的「任务控制」，添加船卡、设置顺序和局数，点「开始任务」。 |

若面板显示「未连接值守服务」，先在游戏所在的 Windows 桌面运行 `WoWSAutopilot\Start.cmd` 并保留窗口。连接恢复后再点「开始」。

切换入口前退出游戏，在「任务控制」里切换后重开游戏。两种入口的计划独立保存。

首次建议先跑 **1 局**，关闭「登录后自动值守」和「完成后退出游戏」。确认舰船可用、舰长已就位。游戏、启动器和服务使用同一 Windows 用户及相同权限，值守时保持游戏在前台。

- **Insert** 为默认接管键，可在「设置 → 控制 → 战舰」修改。战斗中按一次暂停，再按恢复。**本局按过接管键就不再自动排下一局。**
- 港口、排队或结算时按接管键可停止任务。已提交的匹配需在游戏中手动取消。**F12** 紧急停止。

## 虚拟机与沙盘

在虚拟机内安装、更新、启动游戏和值守，日志也在虚拟机内取。保持来宾桌面登录、未锁屏且画面持续刷新。Hyper-V 建议使用基本会话，同一游戏账号不要在宿主机同时登录。

在游戏所在电脑点「打开沙盘」或访问 [本机沙盘](http://127.0.0.1:8766/)，可实时查看舰船位置、航迹、目标、决策和操作。选历史对局点「载入回放」，可拖动时间线、逐帧或倍速播放。点「回到实时」恢复跟随。

如已配置 SSH，可在宿主机运行以下命令，将 `wows-guest` 换成自己的 SSH 别名或 `用户名@虚拟机地址`。保持终端打开，访问 [虚拟机沙盘](http://127.0.0.1:8767/)。

```sh
ssh -N -o ExitOnForwardFailure=yes -L 127.0.0.1:8767:127.0.0.1:8766 wows-guest
```

## 日志与回放

除安装日志外，以下路径均相对于游戏根目录。反馈问题时请附上出错时间和对应文件。

| 用途 | 位置 |
| --- | --- |
| 启动过程和任务状态 | `WoWSAutopilot\output\auto-task-start.log`、同目录的 `auto-task-status.json` |
| 异常和后台服务 | `WoWSAutopilot\output\auto-task-errors.log`、同目录的 `portable-service.log`。没有异常时可能没有错误日志。 |
| 点按钮无反应 | `bin\<版本号>\res_mods\PnFMods\AutoTask` 下的 `auto-task-start.json`，局外入口另附 `external-start.json`。 |
| 安装失败 | 报错窗口标出的 `install.log` |
| 沙盘回放 | `replays\WoWSAutopilot\*.jsonl.zst`，也可点安装器的「回放文件夹」。兼容旧版 `.jsonl.gz`。 |
| 游戏原生录像 | `replays\*.wowsreplay`，用对应版本的游戏客户端播放。 |
