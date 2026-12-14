# 当前运行架构（WP2 离线接线，2026-12-07）

依据：[架构决定](ARCHITECTURE_DECISION.md)。本页描述实际调用。WP2 的正式本舰预测链已完成离线接线，训练场验证待进行。

```mermaid
flowchart TD
  P[TelemetryProbe 全量帧/投影/事件] --> W[WorldBuilder 世界状态]
  W --> O[MotionObserver 本舰状态估计]
  O --> B[CombatLoop]
  B --> D[DirectorTrainingBridge / Node worker]
  D --> J[BattleDirector / SustainedPlanner]
  J --> M[board_planner.js 本舰运动预测]
  S --> O
  S --> V
  K[同一 v8 参数与隐藏状态] --> M
  J --> B
  B --> V[navigation_validation 执行前航迹检查]
  B --> F[武器与支援执行器]
  V --> G[TrainingExecutionGate]
  F --> G
  G --> I[BoundedInput / SendInput]
  T[独立航行训练] --> H[HeadingTrial / RouteTrial]
  H --> S[ShipMotionModel + propulsion]
  H --> I
```

| 正式/实验路径 | 实际入口及调用证据 | 观测与本舰预测 | 地图与执行 |
|---|---|---|---|
| 非对称单局 | `tools/run_asymmetric_battle.py:main` → `run_director_training.main(battle_mode='asymmetric')` → `CombatRuntime` → `CombatLoop` | `WorldBuilder`、`MotionObserver`；`DirectorTrainingBridge` 的 Node worker 返回操纵建议 | 绑定场景的 public map；`validate_navigation` 再检查；`TrainingExecutionGate` → `BoundedInput` |
| 训练交战 | `tools/run_director_training.py:main`，构造 provider、武器协调器及 `CombatLoop` | 同上；训练范围和预算与非对称配置不同 | 同上，输入类别由计划授权 |
| 默认/特殊局部规划分支 | `combat_loop.py:prepare` 中无 provider 分支，以及非 director 的鱼雷覆盖分支 | `ControlRolloutPlanner(self.params, dynamics=motion_model)` | 调用方的边界/圆形障碍检查；不代表正式 director 路径每帧都会使用它 |
| 正式战略预测 | `director_training_bridge.py:DirectorWorker` → `tools/director_training_worker.cjs` → `battle_director.js` → `sustained_tactics.js` | `SustainedPlanner` 构造 `board_planner.js:create`，`advance()` 调用 `physics.step`；正式 worker 要求 sharedMotion，转入 shared_motion.js 的同方程实现 | public map 圆形障碍；输出 suggested controls，随后进入 Python 执行检查 |
| 正式执行前预测 | `run_director_training.py` 中 `navigation_validator` 闭包 → `navigation_validation.py:validate_navigation` | 状态时效推进、继承障碍下的对照航迹与候选航迹共用 `shared_motion.advance` | 边界、圆形岛屿、可见船、鱼雷检查；不是训练的定向船体栅格净空查询 |
| 独立航行/航向训练 | `tools/run_navigation_calibration.py:main` → `HeadingTrial` / `RouteTrial` | `motion_parameters(profile,candidate)` → `HeadingCaptureController` → `ShipMotionModel`；路线由 `RouteHelmController` 控制 | 同帧尺寸/裁剪绑定、小地图地形栅格、船体净空与误差范围；直接有界键盘执行 |
| 离线模拟 | `tools/simulate_training_route.py`、`full_battle_environment.js` 等 | Python 路线模拟已接因果观测器；JS 环境有独立运动实现，不能视为正式模型验证 | 具体模拟器使用的地图和扰动必须随报告注明 |

**接口与来源。** 探针帧携带 session、battle_serial、sequence、game_clock、采集时间和 build；`WorldBuilder` 产生世界状态，`MotionSample.for_world()` 校验它与决策帧的绑定。战略建议带来源序号；执行前重新核对观察时效、窗口、控制反馈与授权。正式 host 以 load_shared_motion 绑定 v8 候选和配装，Python 与 JS 之间传输模型身份和运动隐藏状态；方程一致性由逐步积分测试校验。

**输入职责。** `CombatRuntime` 区分观测更新与连续执行；镜头/投影服务于武器执行，航行和威胁判断使用结构化世界状态。`ControlFeedback` 管理单步指令与确认；`TrainingExecutionGate` 管理范围和预算；`BoundedInput` 执行键鼠并遵守停止、失焦条件。

**追溯与结果。** 每次运行保存 `director-frames.jsonl`、`director-training.jsonl`、计划、源码快照索引、探针日志、输入及摘要。WP0 新增 `battle_outcome.write_outcome`，正式 host 的 `finalize_with_outcome` 在摘要落盘后生成 `battle-outcome.json`；生成异常写入 `battle-outcome-error.json`，仍继续归档定稿。历史记录回填至 `output/battle-outcomes/<capture>/battle-outcome.json`，不修改已封存目录。缺少胜负、伤害、收益或成本证据时记录 `unknown/null`。

**当前缺口。** 独立旧训练入口 run_training_combat、run_combined_training 和历史 replay_foundation_combat、replay_director_navigation_execution、replay_engagement_line、replay_execution_contract、replay_manual_aim_in_combat、evaluate_contact_memory、review_training_combat 仍可调用默认积分器。旧 JS 独立模拟仍可不带 sharedMotion。正式 director 主机不采用这些入口。终局事件与有界收尾属于 WP1；意图与逃生机制分别属于后续 WP7、WP8。所有实机运行须另备计划并由用户确认，桌面操作遵守 `output/wp-reports/feedback.md` 的锁规程。

证据定位：[host](tools/run_director_training.py)、[CombatLoop](wows_autopilot/combat_loop.py)、[战略桥](wows_autopilot/director_training_bridge.py)、[JS 预测调用](wows_autopilot/sustained_tactics.js)、[执行前验证](wows_autopilot/navigation_validation.py)、[训练共享模型](wows_autopilot/motion_dynamics.py)、[结果 schema](schemas/battle-outcome.schema.json)。
