# 港口与第三方模组兼容性

本次静态核对使用客户端 13699633。判断依据是文件注册项、同名界面类和交互区域。模组包可选项很多，下面的风险不表示每个版本都存在冲突。

| 位置 | 风险及建议 |
|---|---|
| `gui/uss_settings.xml` | 多个安装程序共用的注册表。若后装的模组覆盖它，游戏内入口可能消失。先安装其他模组，再修复本程序。局外模式不需要本程序的这两项注册。 |
| `gui/unbound/mods/AutoTask/port.xml` | 本程序重定义 `PortSwitcher`。其他模组若也定义它，可能遮挡或替换顶部按钮。局外模式取消该注册，并移除内容完全匹配的自有界面文件。 |
| `gui/unbound/flash/AutoTaskPort.swf` | 独立的港口界面资源。路径重复、被清理或注册丢失会影响游戏内入口。局外模式不依赖它。 |
| `PnFModsLoader.py` 和 `PnFMods/{AutoTask,PortObserver,TelemetryProbe}` | 两种入口都依赖。安装器保留已有加载文件。清理整个 res_mods 或同名目录被覆盖后要修复。 |
| 港口横幅、紧凑船栏、多排船栏 | 可能移动、遮挡或裁切船名，影响自动准备。局外入口可避开按钮冲突，但仍需实际船卡可见。 |
| 镜头倍率和缩放模组 | 可能改变视野与原标定的关系。局外入口无法消除这类影响，建议先用原版镜头验证。 |
| 小地图、战斗统计、队伍面板 | 不直接重定义本程序的港口类。若其浮层覆盖交互位置，仍可能影响鼠标选中。 |

阿斯兰的[模组更新记录](https://aslain.com/index.php?/topic/2020-download-%E2%98%85-world-of-warships-%E2%98%85-modpack/&comment=144480&do=findComment)列有 OlliN 港口界面与紧凑船栏等可选项。[镜头与界面更新记录](https://aslain.com/index.php?/topic/2020-download-%E2%98%85-world-of-warships-%E2%98%85-modpack/&comment=145514&do=findComment)也涉及多种镜头模组。本次未安装整套阿斯兰进行逐项实测。

从项目目录执行只读检查，路径替换为实际游戏根目录。

```powershell
python -B tools/audit_port_mods.py "D:\Games\World_of_Warships"
```

工具检查当前版本的注册项、已注册 XML 的同名顶层类和三个组件文件。它不会修改游戏，也不会判断编译后 SWF 的行为、视觉遮挡或其他安装器未来的清理操作。

## 同型舰

[官方活动页](https://worldofwarships.asia/zh-sg/content/nian-paradox/)将冯·祖克霍夫列为以施里芬为基础的舰船。当前版本的本地参数也将 `PGSB930_Pinata_Schliefen` 的 `originShipName` 指向 `PGSB210_Schlieffen`。两舰共用操控模型，分别保留实际 ID 3319740208 和 4074714928。任务不允许在同一局中更换身份。仅用于机器人的 `PGSB920_Schlieffen` 不在允许名单。
