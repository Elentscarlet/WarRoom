## 当前阶段：生产
只返回含 `allocations`、`relief_payment`、`reserve_reason` 的 JSON，格式示例：
{"allocations":{"R1":{"art":2,"inf":1}},"relief_payment":{},"reserve_reason":"保留石油用于下轮竞价。"}

- **分配 (`allocations`)**：按 `sites` 所列有空位的非争夺工厂填兵种与正整数数量，单厂合计 ≤ 剩余产能；省略 0 数量与空工厂（勿输出 `{"R1":{}}`），不产填 `{}`。舰艇（`SS`/`CR`/`CV`/`BB`）仅可在 `naval_sites` 所列港口厂生产（订单填工厂编号，部署到对应海域）；陆空部署在所分配工厂。优先在靠近前线或首都的安全工厂造兵，避免在偏远工厂造兵（铁路失效后无法前运）。
- **配比与减压**：结合受击面与资源结构造兵——有油铁时优先集中造 `arm`（吃 2/12 绿面、攻防兼备）组建主力突击团；`art` 少量配 1~2 门用于锁/破 3 兵种优势或按敌机压力补防空，勿过度堆炮拉宽蓝面；缺油时以 `osr` 造纯 `inf` 扛线并辅以空军或少量拳头坦；海战优先 `BB`/`CV` 辅以少量 `SS`（慎堆 `CR`）。留意 `command_tokens` 余量避免满牌难部署；当 `stress` 接近 `pressure_limit`（尤其再恶化会瘫痪铁路/港口时），若有多余 `osr` 应优先购买减压物资。
- **费用与减压**：按 `unit_costs` 计算，仅用 `stockpile`（不预支 `expected_income`）。`relief_payment` 为减压资源总量（如 `{"iron":2,"osr":3}`，不买 `{}`），每 `relief_cost` 点任意可用资源降 1 压力，须为整倍数且份数 ≤ `max_relief`，不撤销已结算惩罚；`can_spend_oil` 为 `false` 时禁耗石油。
- **结余 (`reserve_reason`)**：库存可跨轮保留，清零无奖励，无需为清库存造无用单位；有任意结余须用一句中文写明保留资源及用途/限制，用完填 `""`。
