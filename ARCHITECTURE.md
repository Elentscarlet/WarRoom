# Warroom 架构设计

Warroom 是一款基于 **Godot 4.7 客户端 + Python 权威服务端** 的二战战略桌游电子版（当前版本见根目录 [VERSION](VERSION)）。

- **Godot 客户端（`warroom/`）**：负责主菜单、可横向循环的等距圆柱投影平面棋盘、2.5D 兵牌渲染（剪影/符号双模式）、战斗交互面板、本地存档管理、音效与临时地图边界编辑器。
- **Python 服务端（`server/warroom_server/`）**：负责房间管理、剧本加载、8 阶段核心规则判定、战斗掷骰与命中分配会话、全量状态序列化与 WebSocket 广播。单人模式由客户端自动拉起内置 `warroom-server.exe`（开发态回退到本机 Python）；多人模式由房主承载服务端，其他玩家通过局域网 IP 与端口接入。

---

## 目录结构

```text
Warroom/
├── ARCHITECTURE.md                       架构文档
├── VERSION                               单一版本号数据源（SemVer，如 1.0.0）
├── warroom/                              Godot 4.7 客户端项目
│   ├── project.godot                     Godot 工程配置（含同步后的 config/version）
│   ├── export_presets.cfg                Windows Desktop 导出预设
│   ├── assets/                           地形底图、国旗、资源图标、透明兵种剪影、音效等
│   ├── shaders/
│   │   └── flat_map_border.gdshader      平面地块边界着色器
│   ├── data/                             客户端与服务端共用的 JSON 配置数据
│   │   ├── board_tiles.json              191 个陆地/海域/岛屿/不可通行地块的多边形、中心点与邻接关系
│   │   ├── common.json                   国家、公共产能、冲突产能与胜利点配置
│   │   ├── units.json                    兵种属性、造价、掷骰颜色与阵营配置
│   │   ├── ports.json                    港口与相邻海域映射
│   │   ├── railways.json                 铁路连通边配置
│   │   ├── straits.json                  海峡通行与控制权约束
│   │   ├── convoys.json                  护航航线配置
│   │   ├── neutrals.json                 中立国/亲同盟中立国守军与配置
│   │   ├── eastern_front.json            剧本：东线战场
│   │   ├── war_in_europe.json            剧本：欧洲战场
│   │   ├── war_in_the_pacific.json       剧本：太平洋战场
│   │   └── global_war.json               剧本：全球战争
│   ├── scenes/
│   │   ├── main_menu.tscn                启动菜单（单人/联机/大厅/读档入口）
│   │   └── flat_map.tscn                 主对局棋盘场景
│   └── scripts/
│       ├── main_menu.gd                  主菜单、选国国旗卡片、联机大厅与存档开房
│       ├── flat_map.gd                   棋盘渲染、平移缩放、点选交互、指令预检查与地图边界编辑器
│       ├── flat_map_overlay.gd           地块填充/描边多片网格（LOD 与横向无缝循环）
│       ├── flat_map_hud.gd               全阶段 HUD、战报、生产表、资源/预计收入与编辑工具栏
│       ├── battle_board.gd               战斗面板 UI 与交互控制
│       ├── battle_combat.gd              客户端战斗展示辅助逻辑
│       ├── island_marker.gd              岛屿圆标几何生成
│       ├── unit_symbols.gd               兵种符号绘制
│       ├── save_manager.gd               本地手动/快速(F5)/自动存档管理
│       ├── audio/
│       │   └── sound_manager.gd          音效播放管理
│       └── network/
│           └── game_client.gd            WebSocketPeer 客户端、自动拉起本地服务端与协议封装
├── server/                               Python 权威服务端与单元测试
│   ├── warroom_server/
│   │   ├── __init__.py                   服务端包版本（__version__，与 VERSION 同步）
│   │   ├── __main__.py                   CLI 入口（--host / --port / --data-dir / --version）
│   │   ├── transport.py                  WebSocket 服务、房间/大厅管理、消息分发与权限校验
│   │   ├── scenarios.py                  剧本加载、数据校验与初始 MatchState 构建
│   │   └── game/
│   │       ├── models.py                 Country / Unit / Tile / Resources 等不可变数据模型
│   │       ├── phases.py                 8 阶段枚举（Phase）、官员职责与阶段推进校验
│   │       ├── state.py                  MatchState 全量对局状态与快照导出
│   │       ├── engine.py                 GameEngine 状态机协调器（单步提交并递增 version）
│   │       ├── economy.py                阶段 1：经济结算、冲突产能与禁油规则
│   │       ├── movement.py               阶段 3–4：移动、铁路、压制拆分/留守、舰载机与中立国激活
│   │       ├── combat_session.py         阶段 5：交互式战斗会话、分批掷骰、命中分配、巡洋护航、战略轰炸与海上突袭
│   │       ├── refit.py                  阶段 6：战后整补、空军返航着陆、滞空清除与舰载机归舰
│   │       ├── morale.py                 阶段 7：士气压力结算、区域惩罚、弃资/逃兵与国家瓦解
│   │       ├── production.py             阶段 8：兵种生产、油/钢/民消耗与港口海域部署
│   │       └── save_load.py              对局存档序列化、反序列化与格式校验
│   └── tests/                            服务端单元测试（unittest）
│       ├── test_scenarios.py
│       ├── test_economy.py
│       ├── test_movement.py
│       ├── test_combat_session.py
│       ├── test_engine_and_server.py
│       ├── test_save_load.py
│       └── test_audit_fixes.py
└── packaging/                            版本号管理与 Windows 一体化打包
    ├── bump_version.ps1                  单一版本源同步与递增脚本（patch/minor/major/-Set）
    ├── build_release.ps1                 单测 → PyInstaller → Godot 导出 → 版本化 Zip 归档
    ├── server_entry.py                   PyInstaller 服务端打包入口
    ├── warroom-server.spec               PyInstaller 打包配置（含内置 data 目录）
    └── README_RELEASE.txt                发行包说明
```

---

## 对局流程与 8 阶段循环

```mermaid
flowchart LR
    S[选模式 / 建房 / 读档] --> L[认领国家与确认剧本] --> P1
    subgraph Round[大轮循环]
        P1[1. 经济 ECONOMY] --> P2[2. 战略规划 PLANNING]
        P2 --> P3[3. 移动 MOVEMENT]
        P3 --> P4[4. 舰载机 CARRIER_AIRCRAFT]
        P4 --> P5[5. 战斗 COMBAT]
        P5 --> P6[6. 整补部署 REFIT_DEPLOY]
        P6 --> P7[7. 士气 MORALE]
        P7 --> P8[8. 生产 PRODUCTION]
    end
    P8 -->|未达终局，下一轮| P1
    P8 -->|达成终局条件| E[对局结束]
```

每轮严格按 `Phase(IntEnum)` 顺序推进：

1. **经济（`ECONOMY`）**：根据当前控制地块结算油、钢、民用物资收入并累加库存；冲突地块或原属已瓦解国家的地块按 `conflict_production` 结算，受 `can_gain_oil` 限制的国家不获得石油。
2. **战略规划（`PLANNING`）**：各国秘密提交行动指令（最多 9 条）与石油出价，决定本轮行动顺位（出价相同则随机抽签）；客户端提供实时指令预检查（红色提示、不阻断提交）。
3. **移动（`MOVEMENT`）**：按行动顺位依次执行移动指令，支持陆军 1 格/己方及盟友铁路移动、出海 2 格/登陆 1 格、海军 2 格（含海峡控制判定）、空军 2 格（可飞越不可通行地块但不可停落）；支持途中/起点压制拆分与多兵种自选留守；入侵中立国自动激活守军。
4. **舰载机（`CARRIER_AIRCRAFT`）**：含航母（`CV`）的舰队可在冲突标记放置前向所在或相邻合法地块派遣舰载战斗机（不可派遣至不可通行地块）。
5. **战斗（`COMBAT`）**：逐冲突地块运行交互式战斗会话（`CombatSession`），支持空战/地面或海战、10 颗骰子分批交替掷骰、布阵姿态、彩色/黑白命中分配、巡洋舰护航、潜艇下潜、战后维修、战略轰炸与海上护航突袭，并按轮归档战报。
6. **整补与部署（`REFIT_DEPLOY`）**：已行动空军在 2 格内寻找可着陆的友方/亲同盟地块或航母（可飞越不可通行地块但不可降落其上），无法着陆者清除；支持部队重组与拆分。
7. **士气（`MORALE`）**：按伤亡与国土沦陷累计压力值，超过上限触发士气下滑、资源丢弃、逃兵或国家瓦解判定。
8. **生产（`PRODUCTION`）**：消耗库存生产新部队，陆空军部署于可生产本土，海军自动部署至港口相邻海域并与同海域舰队合并。

基础模式由调度官（`scheduler`）推进阶段；启用可选官员时按 `OfficerAssignments` 分配规划官、战斗官与经济官职责。

---

## 通信、权威状态与存档

- **WebSocket + JSON 协议**：客户端通过 `WebSocketPeer`（`game_client.gd`）连接服务端 `transport.py`。所有对局操作发往服务端校验，服务端执行成功后递增 `MatchState.version` 并广播最新快照。
- **隐藏信息隔离**：战略规划阶段未公开的出价与指令在快照发送前按玩家/国家视角过滤。
- **稳定 ID 映射**：地图点击与路径计算统一使用 `board_tiles.json` 中的稳定地块 ID（如 `R1`、`A-4`、`IMP_HT`），部队使用 `(country_id, unit_id)` 唯一键索引。
- **存档系统（`save_load.py` + `save_manager.gd`）**：
  - 服务端支持完整 `MatchState` 的导出与反序列化校验（含 `format_version` 与 `match_id`）。
  - 客户端支持手动存档、`F5` 快速存档、每大轮自动存档（保留最近 3 份）、重命名与删除；单人模式可直接从主菜单读档入局，多人模式支持房主从存档创建房间并在大厅重新认领国家。

---

## 共用数据与地图编辑器

- **共用数据目录**：`warroom/data/` 同时服务于 Godot 客户端和 Python 服务端（打包时由 `warroom-server.spec` 打入服务端 `_internal/warroom/data/`）。
- **四套完整剧本**：东线战场（`eastern_front.json`）、欧洲战场（`war_in_europe.json`）、太平洋战场（`war_in_the_pacific.json`）与全球战争（`global_war.json`）。
- **内置边界编辑器**：单人模式下可通过右上角「编辑」开启，支持选中地块青色高亮与相邻地块琥珀色区分高亮、顶点拖拽/联动邻点/自动吸附/边中点加点/框选删点、`Ctrl+Z` 撤销，以及导出带时间戳的 `board_tiles.edited_*.json` 副本。

---

## 版本管理与 Windows 打包

- **单一版本源**：根目录 [VERSION](VERSION) 维护当前语义化版本号（`MAJOR.MINOR.PATCH`）。运行 `packaging/bump_version.ps1` 会自动同步到：
  - `VERSION`
  - `warroom/project.godot`（`config/version`，主菜单界面自动读取展示）
  - `warroom/export_presets.cfg`（Windows `file_version` / `product_version`）
  - `server/warroom_server/__init__.py`（`__version__`，服务端启动日志与 `--version` 输出）
- **一体化构建流程（`packaging/build_release.ps1`）**：
  1. 同步版本号（可选 `-Version X.Y.Z`）
  2. 运行 `python -m unittest discover -s server/tests`
  3. 使用 PyInstaller 构建独立 `warroom-server.exe`
  4. 使用 Godot 无头导出 `Warroom.exe` 与 `Warroom.pck`
  5. 组装 `dist/Warroom/`（含 `server/`、`README.txt`、`VERSION.txt`）并压缩为 `dist/Warroom-v<version>-Windows-x64.zip`
