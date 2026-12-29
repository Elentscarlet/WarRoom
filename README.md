# Warroom

**Warroom 桌游的电子版（自制）**

[下载发行版](https://github.com/Elentscarlet/WarRoom/releases) · [开始游戏](#开始游戏) · [多人联机](#多人联机) · [版本更新](#版本更新) · [开发与部署](#开发与部署)

## 开始游戏

1. 在 GitHub Releases 中选择 Windows x64 发行包，如 `Warroom-v1.0.7-patch3-Windows-x64.zip`。如果只有源码，请按下方的[开发与部署](#开发与部署)说明运行。
2. 完整解压后，双击 `Warroom.exe`。请将 `Warroom.pck` 和 `server/` 保留在程序旁边。发行包已包含本地结算服务，无需另装 Python。
3. 选择「单人模式」，再选择剧本。第一次游玩推荐从「东线战场」开始，只需关注德国和苏联两国的行动。

东线战场可以选择德国或苏联，再选「强化学习 AI」「DeepSeek AI」「Gemini AI」或「双人手动」。本地强化学习无需密钥。你仍需打开冲突地块、分配命中、推进战斗并确认各阶段。v1.0.7-patch3 和 patch2 使用 V3.3，patch1 使用 V3.2。详见 [AI 版本一览](AI_VERSIONS.md)。

| 剧本 | 轴心国 | 同盟国 |
| --- | --- | --- |
| 东线战场 | 德国 | 苏联 |
| 欧洲战场 | 德国、意大利 | 苏联、英国、美国 |
| 太平洋战场 | 日本 | 中国、英国、美国 |
| 全球战争 | 德国、意大利、日本 | 苏联、英国、美国、中国 |

### 对局回放

v1.0.8 起，在终局战报或大厅历史战报中打开「对局回放」。左侧菜单可按回合和阶段跳转，右侧菜单可定位各国单场最大伤亡和关键失地。用进度条、上一步和下一步查阅单条记录，或点击播放自动推进。

回放记录公开竞价、行动顺位、已完成行动国家的移动结果、战斗结算与各批骰子，以及生产结束时的库存和压力。中途投降不会公开尚未揭示的命令。旧战报仅能回看原先保存的战役，旧存档此前回合的行动也无法补录。回放不还原棋盘快照，无法从某一步接管对局。

### 东线单人模式使用 DeepSeek

1. 用记事本打开 `server/deepseek.ini`。如果是新克隆的源码，先将 [deepseek.example.ini](server/deepseek.example.ini) 复制为同目录的 `deepseek.ini`。在 `[deepseek]` 下的 `api_key =` 右侧粘贴密钥，不加引号，保存为 UTF-8。请勿直接编辑示例文件。
2. 选择「单人模式」→「东线战场」，选国后选择「DeepSeek AI」。选择「强化学习 AI」或「双人手动」不会请求远程模型。
3. 德国确认规划、每处双方参战的战场姿态以及生产后，本机服务端分别请求一次 [DeepSeek 对话接口](https://api-docs.deepseek.com/zh-cn/api/create-chat-completion)。每次决策先提供本局规则、东线地图、实时兵力、资源、战斗参数及行动记录。模型根据地图与当前驻军自主决策，服务端收到命令后才检查路线、兵种和压制限制。模型为苏联自由编写最多 9 条移动指令并决定石油出价，士气惩罚可能降低指令上限。每支部队只能下令一次，可同时安排多线攻防、铁路调动和空军支援。若任一指令非法，整份计划改由离线策略生成。战斗准备时，模型按本场参战数量分配苏军姿态，同一兵种可以拆分。德方姿态不发送。只有苏军参与的驻防检定、后续掷骰、伤亡分配和轰炸目标选择都由本地程序处理。生产阶段自主混合采购陆海空部队、选择工厂和购买减压物资。生产时尽可能利用资源，允许为后续竞价和跨轮采购保留库存。有结余时必须说明用途或限制。服务端按实际单价和产能核验整份订单，失败时改用离线策略。[思考模式](https://api-docs.deepseek.com/zh-cn/guides/thinking_mode/) 默认开启。模板设置 `thinking = enabled`，默认省略 `max_tokens` 和 `reasoning_effort`，输出上限和思考强度遵循 [DeepSeek API 默认值](https://api-docs.deepseek.com/zh-cn/api/create-chat-completion/)。思考与最终指令共享输出额度。模型请求的 `timeout_seconds = 120` 限制网络空闲时间，持续收到数据的请求可以超过 120 秒。若因长度限制截断，直接由离线策略接管，避免再次计费。实际费用和等待时间可能增加。发送内容见[脱敏样例](sample/ai/README.md)，不含德国未公开的出价、命令、采购或玩家身份。其余阶段均在本地执行。

服务端在开局、读档和发起请求时读取 `server/deepseek.ini`。所有 DeepSeek 设置都以此文件为准，不读取旧环境变量。升级旧版时请对照[配置模板](server/deepseek.example.ini)补齐新字段。密钥以明文保存在本机，请勿分享填写后的文件或整个游戏目录。请只使用可信的 HTTPS 地址，密钥和战况都会发往该地址。若开局时配置缺失或无效，修正后请重新开局或读档。

| 配置区 | 设置 |
|---|---|
| `[deepseek]` | `endpoint` 完整接口地址、`model` 模型、`thinking` 思考模式（enabled 或 disabled）、`reasoning_effort` 思考强度（low、high 或 max）、`max_response_bytes` 响应体字节上限、`timeout_seconds` 超时秒数、`max_tokens` 输出上限、`budget_yuan` 单局预算（人民币，0 停用付费调用） |
| `balance_path` | 在同一 HTTPS 服务端查询 [DeepSeek 账户余额](https://api-docs.deepseek.com/zh-cn/api/get-user-balance/)，默认 /user/balance |

模型调用前后同步人民币账户余额，累计余额减少量，充值不冲销此前消费。余额查询失败时不启动新的模型请求。达到预算后切换离线策略，最后一次扣款可能超出预算。账户其他密钥、延迟扣款也会影响差值。点击战报下方的苏联 AI 可查看详情。存档仅保留累计消费和用量，读档重新建立余额基准。

本机单人 AI 默认在 `server/logs/ai/<对局 ID>.md` 中按轮次和阶段整理输入、DeepSeek 返回的思考内容（`reasoning_content`）、模型回复与采纳结果。报告先列双方兵力、库存与各地块的当前驻军、控制权和产能。展开输入可查看提示词和完整战况。接口没有提供思考内容时会注明，达到输出上限时会提示截断。思考文本只留在本地日志，不进入存档或下次请求。

服务端同步将战略规划、战斗姿态和生产决策写入 `server/logs/ai/<对局 ID>.json`，读档后继续追加。每局一个 UTF-8 JSON 文件，顶层数组按时间依次保存各条记录。用 `decision_id` 对应 DeepSeek 的 `input` 和 `output`，其中 `messages` 是实际提示词，`content` 是回复正文，`selected` 是采纳的方案。离线决策在同一条记录中保存输入、选择与降级原因。日志可能包含尚未揭示的苏联计划，请在对局结束后查看。将 `server/deepseek.ini` 中的 `log_ai_io` 改为 `false` 可停止后续记录，已有文件可手动删除。

仅本机原生客户端的单人对局可以调用。缺少密钥时自动离线。超时、服务异常、回复无效或等待期间撤销操作时，本次决策改用离线策略，不自动重试。已发送的请求即使取消也可能计费。读取 DeepSeek 存档时可以继续使用模型或改用离线 AI。等待期间保存的请求在恢复后会用离线方案完成。重新加载更早的存档重玩可能产生新费用。

开发验收在仓库根目录运行 `python -m server.tests.check_deepseek`，默认模拟一轮。`--matches N` 表示重复 N 个独立首轮（1 至 10）。加 `--live` 会发出每局最多两次真实计费请求，仅在同时加上 `--live-combat` 时，每个双方交战的战场会额外发出一次计费请求。任一模型决策未采用即停止。常规单元测试不会访问 DeepSeek。

### 一轮怎么玩

| 阶段 | 主要操作 |
| --- | --- |
| 1. 经济 | 按控制的地块结算石油、钢铁和民用物资收入。 |
| 2. 战略规划 | 秘密提交行动指令和石油出价，决定行动顺位。 |
| 3. 移动 | 按顺位执行指令。遭遇压制时，选择留下哪些部队。 |
| 4. 舰载机 | 从航母派遣战斗机，确认前可以撤回并重新派遣。 |
| 5. 战斗 | 点击带金色光环的冲突图标，处理命中、护航和维修。多国共同占领时，优先归还符合条件的盟国领土，其余由胜方从有存活陆军的参战国中选择。 |
| 6. 整补与部署 | 为出动的空军选择着陆点，部署援军，合并或拆分部队。 |
| 7. 士气 | 结算伤亡和失地带来的压力，处理士气下降的后果。 |
| 8. 生产 | 花费库存采购并分配新单位。中国步兵分配后可立即部署。 |

### 常用操作

| 操作 | 按键 |
| --- | --- |
| 缩放地图 | 鼠标滚轮或 `+` / `-` |
| 重置地图视角 | `R` 或 `Home` |
| 快速存档 | `F5` |
| 切换全屏 | `F11`，也可在主菜单或对局菜单中切换 |

## 多人联机

**局域网开房**

1. 房主进入「多人模式」，选择「创建房间（本机开服）」，将本机局域网 IP、端口和 4 位房间号发给其他玩家。默认端口为 `8765`。
2. 其他玩家输入房主的地址、端口和房间号，点击「加入房间」。请使用房主的局域网地址，`127.0.0.1` 只会连接自己的电脑。
3. 房主选择剧本，玩家点击国旗认领国家。一人可以控制多个国家。分配完成后由房主点击「开始对局」。

使用独立服务器时，所有玩家填写同一服务器地址，由一人创建房间，其余玩家凭房间号加入。建议客户端和服务端使用相同版本。

**断线重连**后可切换到自己控制的国家，或接管掉线玩家和无人认领的国家。其他在线玩家的国家不会出现在接管列表中。对局内也可以从「菜单 → 选择或接管国家」重新选择。

### 存档与续局

- 单人对局可从主菜单「读取存档」继续。多人对局由房主存档，续局时选择「从存档创建房间」，再由玩家重新认领国家。
- 支持手动存档、快速存档和每轮自动存档。每局保留最近 3 份自动存档。
- 存档保存在运行客户端的电脑上。Windows 默认目录为 `%APPDATA%\Godot\app_userdata\Warroom\saves`。更换房主或电脑时，请一并转移需要的存档。

## 版本更新

### v1.0.7-patch3

- 大厅支持旁观单人 AI 对局。观战者不能操作部队，指令随各国移动完成后公开。
- 东线 AI 改进铁路调动和多部队协同。内置决策树会为首都防守和主攻争取先手，按战场总火力分配空军。
- 真人战胜 AI 后，用浏览器打开发行包里的 `human_replay.html`，选择 `server/logs/human_wins/` 下的单局文件查看回放。续局保存在 `resumed/`，连接远程服务时文件保存在服务端。

### v1.0.2 · 2026-12-20

- **战斗自动掷骰**。系统自动分批掷骰，需要玩家分配命中或决定护航时暂停。最后一批结果保留在面板上，核对后手动推进阶段。
- **战斗面板**显示分项战斗力、港口加成、锁定与剩余骰数、兵种优势及目标血量，并高亮最新一批骰子。
- **战报**在双方总伤亡下按国家和兵种列出损失。历史明细由单场战报汇总，未写入单场战报的损失可能只计入阵营总数。
- **地图与资源**为待处理冲突增加金色呼吸光环。各国资源面板紧贴左侧和顶部状态栏，国名旁显示玩家昵称，接管后同步更新。
- **多人大厅**在超过 4 个国家时改用三列布局。国家列表可以独立滚动，避免「开始对局」被挤出窗口。悬停可查看完整玩家名单。
- **全屏模式**支持用 `F11` 切换并恢复原窗口。Godot 编辑器的嵌入窗口不支持全屏，请使用独立窗口或发行版。

## 开发与部署

### 从源码运行

以下命令均在仓库根目录执行。项目已使用 Godot 4.7.2 和 Python 3.10 验证。

从源码运行强化学习 AI 或打包前，使用服务端的 Python 执行 `python -m pip install "numpy>=1.26,<3"`。当前游戏使用 `rl/east_v33/v33_best.npz`（德国第 20 步、苏联第 6 步），读档仍支持 V3.2 和 V3.1（启用 `rl_v32` 时默认开启微求解器与均衡搜索）。游戏推理无需 PyTorch。

1. 将 Python 加入 `PATH`，确认终端可以执行 `python --version`。
2. 在 Godot 中导入 [warroom/project.godot](warroom/project.godot)，等待资源导入完成后按 `F5` 运行项目。
3. 单人模式和本机开房会尝试自动启动本地服务。若需单独调试服务端，可执行以下命令，再通过多人模式连接。

```sh
python -m server.warroom_server --host 127.0.0.1 --port 8765
```

### 东线模型评估与败局分析

在仓库根目录运行以下命令。每个种子双方交换阵营各打一局。默认候选权重是当前 V3.2，可通过 `--weights` 指定其他兼容的 NPZ 文件。

```sh
python -m rl.east_v3.evaluate --baseline v31 --pairs 32 --seed 97000000 --workers 4 --loss-dir dist/eval-v31
python -m rl.east_v3.evaluate --baseline tree --pairs 32 --seed 97000000 --workers 4 --loss-dir dist/eval-tree
```

`--workers` 指定并行进程数，默认 1。同一种子的两局由同一进程运行，结果按种子顺序合并。加入 `--patch1-policy` 可以用同一份 V3.2 权重复测 Patch1 的苏联策略。对比时保持种子和对手相同，分别指定新的输出目录。

`--loss-dir` 指定一个新目录。打开其中的 `summary.md` 查看各国战绩、前 5 回合内落败的局数、败局损失集中的地块和逐局关键事件。每个种子链接对应的败局 JSON，`key_events[].index` 是 `replay.events` 的零基下标。`summary.json` 另含权重校验值和统计明细。省略 `--loss-dir` 只打印战绩。使用相同权重、代码、对手、苏联策略和败局种子，设 `--pairs 1` 可重跑该对局及其换边局。

伤亡按损失单位数量统计，包含轰炸摧毁的在建单位。关键失地依次按首都、胜利点、生产能力和伤亡排序。复盘时还应检查此前的调兵、竞价和生产，避免把最后丢失的首都直接当作败因。

### Docker 部署

如果服务器无法访问 PyPI，请使用 [v1.0.7 内含 NumPy 的 Docker 包](https://github.com/Elentscarlet/WarRoom/releases/download/v1.0.7/warroom-server-v1.0.7-offline-numpy-docker.tar.gz)，支持 Linux x86-64 和 ARM64。首次拉取基础镜像仍需联网。已有部署的升级方法见 [VPS 部署说明](DEPLOY_VPS.md)。

在仓库根目录或解压后的 Docker 服务端部署包目录中执行以下命令。

```sh
docker compose up -d --build
curl http://127.0.0.1:8765/health
```

健康检查应返回 `status` 为 `ok` 的 JSON 和服务端版本。可通过 `WARROOM_PORT` 修改 [Compose 配置](docker-compose.yml)中的默认端口。容器只运行结算服务，玩家仍需在自己的电脑上启动客户端。

### 项目结构

Godot 客户端通过 WebSocket 发送 JSON 指令。Python 服务端校验操作并结算，再向每位玩家发送对应视角的状态快照。规划阶段尚未公开的出价和指令会按玩家控制的国家过滤。

| 目录或文件 | 职责 |
| --- | --- |
| [warroom/scenes](warroom/scenes) 和 [warroom/scripts](warroom/scripts) | 主菜单、地图、战斗面板、联机客户端与存档管理 |
| [warroom/data](warroom/data) | 客户端与服务端共用的剧本、地块、兵种、港口和铁路等 JSON 数据 |
| [server/warroom_server/transport.py](server/warroom_server/transport.py) | 房间、重连、权限校验与消息广播 |
| [server/warroom_server/game](server/warroom_server/game) | 回合推进、移动、战斗、生产及存档校验 |
| [server/tests](server/tests) | Python 回归测试 |
| [packaging](packaging) | 版本同步、Windows 发行包和 Docker 部署包构建脚本 |
| [warroom/assets/SOURCES.md](warroom/assets/SOURCES.md) | 素材来源说明 |

### 测试与打包

```sh
python -m unittest discover -s server/tests
```

构建 Windows 发行包需要 PyInstaller 和与 Godot 版本匹配的 Windows 导出模板。将示例路径替换为本机的 Godot 可执行文件路径，在 PowerShell 中执行。

```powershell
python -m pip install pyinstaller "numpy>=1.26,<3"
.\packaging\build_release.ps1 -GodotExe "C:\Tools\Godot_v4.7.2-stable_win64.exe"
```

单独生成 Docker 服务端部署包可运行以下脚本。

```powershell
.\packaging\build_server_docker.ps1
```

两个脚本默认读取 [VERSION](VERSION)，也可用 `-Version X.Y.Z` 同步更新版本。构建产物位于 `dist/`。
